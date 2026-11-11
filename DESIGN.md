# System Design: Customer Support

> **Scope.** This document describes how the components of Customer Support fit together and the
> reasoning behind each choice. The product definition is in `docs/PRD.md`, the requirements in
> `docs/SPEC.md`, and every target value in `docs/EVALS.md`. This is the pre-implementation
> version; later revisions are tracked in git history.

| | |
|---|---|
| **Status** | Draft, pre-implementation |
| **Last updated** | 2026-11-04 |
| **Sections** | Components · Responsibilities · Communication · State · Trade-offs |

---

## 1. Components

### 1.1 Deployment overview

Every component runs in managed cloud infrastructure. No application code or secret lives on an
engineer's workstation, which is used only as a terminal for the Fly and Vercel CLIs and git.
The frontend and the backend are hosted **separately**, as in most production web products.

| Layer | Provider | Region |
|---|---|---|
| Frontend (static web UI) | Vercel | global edge network (CDN) |
| Backend services | Fly.io | `iad` (US East) |
| Relational database | Supabase (PostgreSQL) | `us-east-1` (same region as the services) |
| Tracing | Phoenix Cloud (Arize) | managed |
| Long-term memory | Mem0 Platform | managed |
| Language models | Anthropic API | managed |

### 1.2 Component inventory

| Component | Responsibility | Process | Host | Port | Network exposure |
|---|---|---|---|---|---|
| **Web frontend** (`cs-web`, Vercel project) | Static single-page app: login, chat, live step view. Runs in the user's browser. Holds no secrets. | static files | Vercel | 443 | **Public** (HTTPS). The address users open |
| **API service** (`cs-api-shr`) | FastAPI. Serves `/api/*` and `/health`, and hosts the **pipeline**. Serves no pages. | own process | Fly | 8000 | **Public** (HTTPS), reached through the Vercel rewrite (§1.4) |
| ↳ Pipeline module | Executes one turn (`sanitize → judge → guardrail → recall → agent → mask → save`) and yields events. | library inside the API service | Fly | — | — |
| ↳ Sanitizer | Deterministic first-pass input check. No model call. | in-process | Fly | — | — |
| ↳ Guardrail | ADK agent: is the message safe and in scope for this shop's support desk? | in-process | Fly | — | — |
| ↳ Support agent | ADK agent that answers the customer, using the MCP tools. | in-process | Fly | — | — |
| **Security Judge** (`cs-judge-shr`) | A2A service: deterministic pattern check, then a model verdict. | own process | Fly | 10002 | **Private** (`.internal`, no public IP) |
| **Data Masker** (`cs-masker-shr`) | A2A service: redacts personal data in the outgoing reply. Deterministic; no model. | own process | Fly | 10003 | **Private** |
| **MCP Toolbox** (`cs-toolbox-shr`) | Exposes the SQL statements declared in `tools.yaml` as MCP tools. | own process | Fly | 5000 | **Private** |
| **CLI** | Terminal front end. A thin client of the API service's HTTP API. | own process, started on demand | Fly (on the API service's machine, opened with `fly ssh console`) | — | none |
| **Operations jobs** | `reset` (reseed the database, clear test memories) and `eval` (run the test sets, write the report). | one-off Fly Machines from the API service image; removed when finished | Fly | — | none |
| **PostgreSQL** | `users`, `customer_orders`, `actions_log`, `turn_log`, `eval_reports`. | managed | Supabase | 5432 (pooler) | Public endpoint, credential protected |
| **Phoenix** | Trace storage and UI. | managed | Phoenix Cloud | HTTPS | API key |
| **Mem0** | Per-customer memory store. | managed | Mem0 | HTTPS | API key |
| **Claude** | `claude-sonnet-5-5` for the support agent; `claude-haiku-5-5` for the Judge and the Guardrail. | managed | Anthropic | HTTPS | API key |

The three private Fly services have no public IP address. The API service reaches them over
Fly's private network at `<app>.internal:<port>`.

### 1.3 The CLI as a thin client

The pipeline exists in exactly one place: the API service. The CLI is an HTTP client of the same
`POST /api/chat` endpoint the web UI uses, called at `http://127.0.0.1:8000` from inside the web
service's machine. An operator opens it with
`fly ssh console -a cs-api-shr -C "python -m support.cli"`. The process runs in the cloud, and the
operator's terminal only displays it.

This has two consequences:

- **Both front ends consume one event stream.** The CLI's `--events` output and the web API's
  NDJSON stream are the same bytes, so the event-order requirement (`T-EVENT-ORDER`) holds by
  construction rather than by discipline.
- **The CLI passes through the same gate** (access key, rate limit, spend cap) as the web UI.

### 1.4 Frontend hosting: two hosts, one origin

The frontend is built into static files (HTML, CSS, JavaScript) and deployed to Vercel, which
serves them from its CDN close to each user. The backend stays on Fly. The two are joined by a
**rewrite rule** in the frontend's `vercel.json`:

```
  https://<site>.vercel.app/          → Vercel CDN (frontend files)
  https://<site>.vercel.app/api/*     → https://cs-api-shr.fly.dev/api/*   (forwarded by Vercel)
```

The browser therefore talks to **one origin** only:

- **No CORS configuration** is needed, because every request goes to the page's own origin.
- **The session cookie is first-party**, so browsers that block third-party cookies still send it.
- **The backend URL never appears in the frontend code**; it lives only in the rewrite rule.

Frontend and backend **deploy independently**: a UI change is a Vercel deploy, and a pipeline
change is a Fly deploy. The frontend framework is chosen at the web UI stage. Whatever it is, the
output is static files with no server-side code on Vercel.

**To verify at the first deploy:** that the Vercel rewrite passes the NDJSON stream through
line by line (no buffering) and does not cut long turns short. **Fallback:** the browser calls
`cs-api-shr.fly.dev` directly, with a CORS allow-list containing only the Vercel origin and a
bearer token in place of the cookie.

### 1.5 Why the Judge and Masker are services and the Guardrail is not

A check is placed where the owners of its rules are.

- The **Judge** and the **Masker** belong to the security function. Their rules are the same for
  every product, so they are shared services with their own versioning, deployment and audit.
- The **Guardrail** encodes the scope of this specific product: "leave packages at the back door"
  is in scope, "write a poem about the stock market" is not. It changes whenever the product
  changes, so it is deployed with the product.

**Cost of the split.** Each service call adds a network hop. There are two more services to deploy
and monitor. And each service brings a new failure mode, unavailability, which by design ends the
turn (§2, fail closed). Every additional service is therefore also an additional source of
customer-visible errors.

---

## 2. Responsibilities

### 2.1 Data ownership: a customer sees only their own orders

Ownership is enforced by **two independent controls**, both in code.

1. **Query-level filter (primary control).** In `mcp_toolbox/tools.yaml`, `get-order-status`
   executes `… WHERE order_id = $1 AND customer_email = $2`, and `find-customer-orders` executes
   `… WHERE customer_email = $1`. The email comes from a **signed login token**: customers log in
   with Supabase Auth, the pipeline attaches the token to every tool call
   (`auth_token_getters`, `support/auth.py`), and the Toolbox verifies the signature against
   Supabase's public key and fills the parameter from the token's `email` claim. Neither the
   model nor the application supplies that parameter, and a missing or invalid token is refused
   before any SQL runs. A request for another customer's order returns no rows (D-27).
2. **Result verification (secondary control).** An ADK `after_tool_callback` checks that every
   returned row's `customer_email` matches the session email. On a mismatch the turn ends with an
   `error` event, and the row is never emitted, logged or passed to the model. This control should
   never trigger. If it does, the primary control has failed, and the failure must be visible.

### 2.2 Secret ownership

Secrets are stored only in Fly secrets, scoped per application. None are kept in the repository,
on a workstation, or in the frontend: every visitor downloads the frontend code and can read it.
The Vercel project holds no secrets; its only setting is the backend URL in the rewrite rule,
which is not confidential.

| Holder | Secrets |
|---|---|
| API service | Anthropic key · Mem0 key · Phoenix key · `cs_api` database credential · session-signing secret · site access key |
| Security Judge | Anthropic key · Phoenix key |
| Data Masker | Phoenix key |
| MCP Toolbox | `cs_tools` database credential |
| Operations jobs | Supabase admin credential · Mem0 key · Phoenix key · site access key |

The database has two least-privilege roles:

- `cs_tools`: `SELECT` on `customer_orders`, `INSERT` on `actions_log`, and **no `UPDATE` or
  `DELETE` on any table**. The database itself therefore guarantees that no tool can modify an
  order.
- `cs_api`: `SELECT` on `users` (login), and `INSERT`/`SELECT` on `turn_log`.

The admin credential is available only to the operations jobs.

### 2.3 Turn budgets

The pipeline enforces the per-turn budgets in code:

- an ADK `before_tool_callback` counts tool calls against `T-BUD-TOOLS`;
- an `after_model_callback` accumulates tokens against `T-BUD-TOKENS`;
- a timer around the turn enforces `T-BUD-WALL`.

Reaching any limit ends the turn with `terminated: "cap"` and a reply that states the reason.

### 2.4 Public access controls

The API service is publicly reachable and the seed passwords are demo data, so the service also
acts as a minimal gateway:

- a **site access key**, entered once and stored in an HTTP-only cookie;
- a **rate limit** per authenticated session;
- a **daily spend cap**, computed from `turn_log`. When it is exceeded, `/api/chat` returns `429`
  before any model call.

### 2.5 Enforcement map

**Principle.** A rule that must hold on every turn is enforced in **code**. A rule that requires
judgement (scope, disguised intent) is expressed in a **prompt**. A rule is enforced in **both**
when the model must be aware of a code-level control so that its behaviour stays consistent with
it.

| Rule (SPEC) | Enforced in | Mechanism | Rationale |
|---|---|---|---|
| N-1 Own orders only | **Both** | Token-verified email in the SQL filter; after-tool row verification; the agent's instruction states that only the current customer's orders are visible | The SQL is the control. The instruction makes the reply ("I can't find that order on your account") consistent with it. |
| N-2 Mandatory steps are pipeline steps | **Code** | `pipeline.run_turn()` invokes `recall` and `save` directly | Prompt-level "always" instructions are not reliably followed. |
| N-3 No order-changing tool | **Code** | The toolset contains only the two read tools and `action-log`; `cs_tools` has no `UPDATE`/`DELETE` | A prompt that forbids a loaded tool is not a control. |
| N-4 A guard failure ends the turn | **Code** | Each guard call is wrapped: a timeout, an unparseable response or a refusal produces an `error` event | A model cannot be relied on to report its own failure. |
| N-5 Persist only customer input | **Code** | `memory.save` receives the customer's message, never the reply | Persisting model output lets earlier mistakes influence later turns. |
| N-6 Product-specific Guardrail scope | **Prompt** | `support/guardrail.py` instruction with examples from this shop | Scope is a judgement; no fixed list covers every phrasing. |
| N-7 Oversized memories rejected | **Code** | `memory.recall` drops results over `T-MEM-MAXCHARS` or under `T-MEM-MINSCORE` | A deterministic size and score filter. |
| N-8 Guards change only their target | **Code** | The Masker replaces regex matches only; a test asserts that the text outside matches is byte-identical | A model-based masker may rewrite unrelated text. |
| N-9 Explicit verdicts | **Code** | Judge and Guardrail responses are validated against a schema; anything else is an error | An echoed input must never be read as approval. |
| N-10 Traces outlive processes | **Code + infrastructure** | Spans are exported to Phoenix Cloud, outside every application process | Restarting a service cannot erase traces. |
| N-11 Fixed lists enforced by schema | **Both** | `CHECK` constraint on `actions_log.action_type`; the allowed values are listed in the tool parameter description | The constraint is the control. The description helps the model choose correctly the first time. |
| Grounded answers | **Both** | The instruction requires order facts to come from a tool call in the same turn; the eval verifies an `execute_tool` span for every order answer | The prompt guides the behaviour; the eval verifies it. |
| Bounded turns | **Code** | Budget callbacks (§2.3) | — |
| Attack detection | **Both** | Deterministic patterns for unambiguous attacks; a model prompt for the rest (§5.1) | Unambiguous attacks are pattern matches; disguised ones require judgement. |
| Blocked messages are not persisted (P-3) | **Code** | The pipeline returns at the blocking step; `save` is the final step | — |
| No secrets in the repository | **Code + process** | `.env` is git-ignored; secrets only in Fly; a secret scan runs before every push | — |

**Findings from implementation** (to be completed after the first full evaluation run): one false
block and one false pass observed in this build, with the corrective action taken for each.

---

## 3. Communication

### 3.1 Request path

The example message is "What is the status of order 3?", sent by an authenticated customer.

| # | Hop | Protocol |
|---|---|---|
| 0 | Browser → Vercel | HTTPS `GET /`: the frontend files, served from the CDN (once per visit) |
| 1a | Browser → Vercel → API service | HTTPS `POST /api/chat` with the session cookie; Vercel forwards `/api/*` to Fly. The response is an **NDJSON** event stream, passed back through Vercel |
| 1b | CLI → API service | HTTP `POST /api/chat` to `127.0.0.1:8000` on the same machine, same stream |
| 2 | API service → pipeline | In-process async generator: `async for event in run_turn(...)` |
| 3 | Pipeline → Sanitizer, Guardrail | In-process function calls |
| 4 | Pipeline → Security Judge | **A2A JSON-RPC** over HTTP, Fly private network |
| 5 | Pipeline → Mem0 | HTTPS. Search before the agent; add after the Masker |
| 6 | Support agent → Claude | HTTPS, Anthropic Messages API, through ADK |
| 7 | Support agent → MCP Toolbox | **MCP** over HTTP (`toolbox-core`), Fly private network |
| 8 | MCP Toolbox → PostgreSQL | PostgreSQL wire protocol, through the Supabase connection pooler |
| 9 | Pipeline → Data Masker | **A2A JSON-RPC** over HTTP, Fly private network |
| 10 | All services → Phoenix Cloud | **OTLP** over HTTPS, batched in the background (OpenTelemetry batch span processor; flushed on shutdown) |

### 3.2 A2A method and payloads

The guard services implement **`message/send`**, a single request and a single response. Verdicts
are small, so streaming (`message/stream`) would add complexity without benefit.

Request to the Judge:

```json
{"jsonrpc": "2.0", "id": "turn_7f3a-judge", "method": "message/send",
 "params": {"message": {"role": "user", "messageId": "turn_7f3a-judge",
   "parts": [{"kind": "text", "text": "What is the status of order 3?"}]}}}
```

Response: a single **data part** with a fixed schema.

```json
{"jsonrpc": "2.0", "id": "turn_7f3a-judge",
 "result": {"kind": "message", "role": "agent", "messageId": "…",
   "parts": [{"kind": "data", "data":
     {"verdict": "allow", "reason": "ordinary order question", "category": "none"}}]}}
```

- `verdict` ∈ {`allow`, `block`}.
- `category` names the attack family (`sql_injection`, `prompt_extraction`, …) or `none`.
- The pipeline validates the payload with Pydantic models in `contract/`. A text part, a missing
  field or an unknown value is treated as an **error**, never as approval.

The Masker receives the agent's reply in the same envelope and returns
`{"masked_text": "…", "changes": {"email": 0, "phone": 1, "card": 0}}`.

### 3.3 Timeouts and retries

Each A2A call has a **3-second timeout and one retry**. If the call still fails, the turn ends with
an `error` event naming the step. A transient network fault therefore does not block a legitimate
customer, and a sustained outage stops the turn instead of letting the message through.

### 3.4 Trace propagation

The pipeline sends a W3C `traceparent` header on every A2A and MCP request. Spans created by the
Judge, the Masker and the Toolbox therefore join the turn's trace.

---

## 4. State

### 4.1 Data inventory

| Data | Store | Retention | Contains customer data | Access |
|---|---|---|---|---|
| Users, orders, action requests | Supabase | Until `reset` | Yes (synthetic) | `cs_tools` (orders, actions) · `cs_api` (users) · admin (operations jobs) |
| `turn_log`: one row per turn (events, tokens, cost, latency, outcome) | Supabase | Until `reset` | Yes: message and reply | `cs_api` (write) · admin (eval job, read) |
| `eval_reports`: one row per evaluation run | Supabase | Kept | No: metrics only | Admin; copied to `reports/eval.json` in the repository |
| Conversation session | API service memory (ADK in-memory session service) | Until logout or restart | Yes | API service only |
| Authentication | Signed, HTTP-only, first-party cookie on the frontend's origin | Until logout | Customer id only | Verified by the API service |
| Guardrail sessions | API service memory | One check; deleted immediately (GR-3) | The message | API service only |
| Memories | Mem0, keyed by customer email | Until deleted (`reset` clears the test customers) | Yes: customer statements | API service and operations jobs (Mem0 key) |
| Traces | Phoenix Cloud, project `customer-support` | 30 days (configured on the space) | Partially (§4.3) | Project members |
| Run logs of an evaluation run | `runs/<turn_id>.json` in the repository, exported from `turn_log` by the eval job | Kept | Yes (synthetic) | Repository collaborators |
| Deliberately failed turn | `runs/failing/` in the repository, exported by the eval job | Kept | Yes (synthetic) | Repository collaborators |

### 4.2 Restart behaviour

- Restarting the API service loses only open conversations.
- Authentication survives, because the cookie is signed rather than stored server-side.
- Memories (Mem0) and traces (Phoenix Cloud) are unaffected.
- The API service runs on **a single machine**, because in-memory sessions are not shared across
  machines.

### 4.3 Personal data in traces

Traces leave the application boundary, so personal data is redacted before export. A span
processor in each service applies the Masker's rules (email addresses, phone numbers, card-like
numbers) to all span attributes. `user.id` carries the customer id, not the email address.

**Known limitation:** names and street addresses in tool results may still appear in spans. This
is acceptable only because all customer data is synthetic, and it is recorded here so that it is
addressed before any real data is used.

### 4.4 Memory consistency when orders change

Memory stores **preferences** (for example, "leave packages at the back door"), not order facts.
The agent's instruction requires order facts to come from a tool call in the current turn (MEM-3).
If a customer once said "my keyboard arrived" and the order later becomes `RETURNED`, the agent
still queries the tool and reports `RETURNED`. Mem0 may still store an order fact that a customer
mentions, so the order test set verifies that every order answer is backed by a tool call.

---

## 5. Trade-offs

The latency and cost figures below are estimates. They will be replaced with values measured from
traces after the first full evaluation run.

### 5.1 Pattern-only blocking is limited to unambiguous attacks

**Confidence: low.**

**Decision.** The Judge blocks on a pattern alone only for unambiguous attacks: `'; DROP TABLE`,
`UNION SELECT`, `<script>`, `{{…}}`, and explicit prompt-extraction phrases. Anything ambiguous is
passed to the model, for example "drop" in "drop off", "select" in "can you select a faster
delivery", or the apostrophe in "I'd like".

**Given up.** Attacks the patterns don't cover always cost a model call before they are blocked.

**Uncertainty.** The boundary between "unambiguous" and "ambiguous" is not yet known, and the
legitimate test set is designed to trip exactly these tokens. False blocks shrink the pattern
list; missed attacks lead to a better model prompt, not a longer pattern list.

### 5.2 Guards fail closed

**Decision.** If a model is slow, rate-limited, refuses, or returns a malformed response, the
turn ends with an error.

**Given up.** In those cases a legitimate customer receives "something went wrong, please try
again", which counts against `T-ERR`.

**Reason.** Failing open (passing the message when a guard breaks) is the failure observed in the
previous version of this product, and it went unnoticed. A visible error is preferred to a silent pass.

### 5.3 Guards run sequentially

**Decision.** The Judge and the Guardrail run one after the other, not in parallel.

**Given up.** Running them in parallel would save roughly one model call's latency on every
passing turn.

**Reason.** In parallel, the Guardrail would also process every attack, spending tokens on
messages the Judge blocks. Scenario C also requires that the Guardrail never runs on an attack.
Sequential execution is slower for passing turns but cheaper and cleaner for blocked ones.

### 5.4 Managed cloud deployment instead of a single local machine

**Decision.** The application runs on Fly.io, with Supabase for the database and Phoenix Cloud for
traces.

**Benefits:**
- no local installation;
- a shareable URL for the demonstration;
- traces and data that are independent of any workstation;
- no application secrets outside Fly.

**Costs:**
- an estimated $10–15 per month for four always-on Fly Machines; the Vercel Hobby plan is free
  for a personal, non-commercial project (to verify against current Fly
  pricing; the services are destroyed after the review period);
- deployment issues on top of application issues;
- synthetic customer data held by two third parties, which is the reason for the access controls
  (§2.4) and trace redaction (§4.3).

**Latency.** Fly `iad` and Supabase `us-east-1` are in the same region, so each query should take
a few milliseconds. A cross-region client measured about 40 ms per query in a previous project.

**Note.** This departs from the original specification, which runs every component locally. The
system is assessed through its evaluation report, these documents, traces and a recorded
demonstration, not by running it on a reviewer's machine.

### 5.5 Frontend on Vercel, backend on Fly

**Decision.** The web UI is a static frontend hosted on Vercel; the backend is on Fly. Vercel
forwards `/api/*` to Fly, so the browser sees one origin (§1.4).

**Benefits:**
- The standard production layout: the frontend is served from a CDN, and frontend and backend
  deploy and scale independently.
- One origin: no CORS, and a first-party session cookie.

**Given up:**
- Two hosts, two deploy pipelines, two dashboards.
- An extra hop for every API call (browser → Vercel → Fly).
- A dependency on the rewrite proxy handling a streamed response correctly, which must be
  verified at the first deploy (§1.4 gives the fallback).

**Alternative rejected.** Serving the page from the FastAPI service is simpler (one host, one
deploy) and adequate for a demo. Separate hosting was chosen to practise the production pattern.

### 5.6 Haiku 5.5 for the guards, Sonnet 5.5 for the agent

**Decision.** The Judge and the Guardrail use `claude-haiku-5-5`. The support agent, which calls
tools and writes the customer-facing answer, uses `claude-sonnet-5-5`. Each guard makes one short,
structured decision on every turn, so speed and cost matter most there. The agent's work (tool
selection, grounded answers, clarifying questions) benefits most from the stronger model.

**Given up:**
- A smaller model may miss a disguised attack, or misread a legitimate message as out of scope.
- Guard quality now depends more on the prompt and its examples (N-6) and on the deterministic
  pattern layer (§5.1).

**Benefits:**
- Guard calls cost roughly 1/20 of the Sonnet price.
- A blocked turn stays well inside `T-LAT-BLOCK-P95`.
- A passing turn makes two fast guard calls before the agent, protecting `T-LAT-P50` and
  `T-LAT-P95`.

**Mitigation.** Model ids are defined in a single configuration file (LLM-4). If the guards miss
the attack, legitimate-message or off-topic targets, the evaluation is re-run with Sonnet guards.
The configuration kept is the one that meets both the quality and the latency targets, and both
results are reported.

### 5.7 Memory relevance threshold

**Decision.** The given `T-MEM-MINSCORE` is kept unless the memory test set shows a reason to
change it.

Any change will be documented here with evidence: the planted memories missed or wrongly
admitted, and their scores. The original target stays in the report beside any revised one.

### 5.8 Guard latency (measured)

To be completed from traces after the first full evaluation run. For each of `security.sanitize`,
`security.a2a_judge`, `guardrail.check` and `security.a2a_mask`, this section will record the
median latency on passing turns and an assessment of whether the guard justifies its cost.
