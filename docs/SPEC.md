# SPEC: Customer Support

> **What this document is.** The exact requirements: every step, rule, event, table and span,
> stated once, with an id, so nothing gets skipped. Read `docs/PRD.md` first for the *why*.
>
> **Where the rest lives.** Every number (targets, limits, budgets) lives in `docs/EVALS.md` and is
> named here only by its id (`T-…`), so a number is never written in two places. The exact event
> and route shapes are in `docs/api-contract.md` and `contract/`. How the parts fit together,
> and why, is in `DESIGN.md`.

| | |
|---|---|
| **Product** | Customer Support: a multi-agent support desk for an online shop |
| **Stack** | Python 3.12 · Google ADK + Claude (models in §2a) · MCP Toolbox for Databases · A2A · Mem0 · Arize Phoenix + OpenInference · FastAPI · PostgreSQL |
| **Runs on** | Vercel (web frontend) · Fly.io (API service, Judge, Masker, Toolbox) · Supabase (Postgres) · Phoenix Cloud · Mem0 cloud. The CLI and the reset/eval jobs also run on Fly; a workstation is only a terminal (Fly CLI, git). Details: `DESIGN.md` §1. |
| **Status** | Draft, 2026-11-03 |

**In one line.** One ADK support agent, MCP tools over Postgres, two A2A guard services, one
in-process Guardrail, Mem0 memory and one Phoenix trace per message, first as a CLI and then as a
streaming web page over the same pipeline.

**Levels.** **Must** = required for version 1. **Should** = expected; missing it is a known gap
we write down. **Could** = later.

---

## 1. Words used in this spec

| Word | Meaning |
|---|---|
| **Turn** | One customer message and everything the system does with it, ending in a reply, a block or an error. |
| **Step** | One stage of the pipeline: `sanitize`, `judge`, `guardrail`, `recall`, `agent`, `mask`, `save`. |
| **Guard** | A step that may stop a turn: Sanitizer, Judge, Guardrail (before the agent) and Masker (after). |
| **Event** | One JSON object the pipeline emits while a turn runs. The CLI and web page both render events. |
| **Blocked** | A guard decided the message must not go on. A normal, expected outcome. |
| **Error** | Something broke (a service is down, an answer can't be read). Never treated as a pass. |
| **MCP** | Model Context Protocol: how the agent reaches tools. Here, the database tools. |
| **A2A** | Agent-to-Agent protocol: how the pipeline calls the two guard services over the network. |
| **Span / trace** | One timed piece of work / the tree of all spans for one turn, stored in Phoenix. |

## 2. The pipeline (one module, two front ends)

| # | Requirement | Level |
|---|---|---|
| P-1 | One `pipeline` module runs a turn and **yields events** (§9). The CLI and the API service both consume it; **neither contains pipeline logic**. | Must |
| P-2 | Step order is fixed: `sanitize` → `judge` → `guardrail` → `recall` → `agent` → `mask` → `save`. | Must |
| P-3 | A guard that **blocks** ends the turn at once with `final {blocked: true, blocked_at}`. No later step runs, **including `save`**: a blocked message is never remembered. | Must |
| P-4 | A guard that **errors** (unreachable, timeout, a verdict that can't be read) ends the turn with an `error` event naming the step. It never lets the message through. | Must |
| P-5 | Every turn writes one row to the `turn_log` table (shape in `docs/EVALS.md`) **before** its last event is emitted. | Must |
| P-6 | Every turn is limited by `T-BUD-TOOLS`, `T-BUD-TOKENS` and `T-BUD-WALL`. Hitting one ends the turn with `terminated: "cap"` and a reply that says so. | Must |
| P-7 | The pipeline creates each turn's id as a prefixed string (`turn_…`), and it appears in every log line for that turn. | Should |

## 2a. Models

Every model in this product is a **Claude** model, called through Google ADK's Anthropic model
class with the official `anthropic` Python SDK underneath. The key lives in `.env` as
`ANTHROPIC_API_KEY` in Fly secrets (a git-ignored `.env` only for local development), never in the repo.

| # | Part | Model id | Why this one | Price per 1M tokens (in / out) |
|---|---|---|---|---|
| LLM-1 | Support agent (tools, answers) | `claude-sonnet-5-5` | Strong tool use and writing; fast enough for the time targets | $2 / $10 |
| LLM-2 | Security Judge (allow / block) | `claude-haiku-5-5` | A short allow/block reading; must be fast so a block is cheaper than an answer | $0.10 / $0.50 |
| LLM-3 | Guardrail (safe / unsafe, on-topic) | `claude-haiku-5-5` | Same: one short decision per message, on every turn | $0.10 / $0.50 |

| # | Requirement | Level |
|---|---|---|
| LLM-4 | Model ids are set in one config file (`support/config.py` or `.env`), never scattered through the code. | Must |
| LLM-5 | Every model call records its tokens and cost in the turn's run log, so the cost per turn is measured, not guessed. | Must |
| LLM-6 | The two guard models answer with structured output (a fixed JSON shape). Forced `tool_choice` is not available on these models, so the shape comes from structured output or a strict tool with `tool_choice: auto`. An answer that doesn't match the shape is an error (P-4). | Must |
| LLM-7 | A refusal (`stop_reason: "refusal"`) or a cut-off answer (`max_tokens`) from any model is an error event naming the step, never a pass. | Must |

Rough cost, to be replaced by measured numbers: about $0.015 per passing message (two Haiku
guard calls plus the Sonnet agent), about $2–3 per full eval run. Fallback if the guards miss the
attack or legitimate-message targets: Sonnet 5.5 (`claude-sonnet-5-5`, $2 / $10) for the guards,
changed in the one config file (LLM-4).

Mem0's cloud service uses its own model to extract memories; that model is
Mem0's, not ours, and is not billed to the Anthropic key.

## 3. Data and MCP tools

| # | Requirement | Level |
|---|---|---|
| M-1 | Postgres holds `users`, `customer_orders` and `actions_log`, seeded exactly as in `docs/EVALS.md` (seed data). | Must |
| M-2 | The database is reached **only** through tools declared in `mcp_toolbox/tools.yaml`, served by the MCP Toolbox server and loaded by the agent with `toolbox-core`. **No SQL in Python.** | Must |
| M-3 | Read tools: `get-order-status` (one order) and `find-customer-orders` (history, newest first). Write tool: `action-log`. | Must |
| M-4 | **Ownership is checked in the SQL.** Both read tools take the customer's email as a parameter and filter on `customer_email = $n`. | Must |
| M-5 | **The email comes from the login, never from the model or the application.** Customers log in with Supabase Auth; the Toolbox verifies the signed token on every call and fills the email parameter from its `email` claim (`authServices`). No token or an invalid token is refused before any SQL runs (D-27). | Must |
| M-6 | The agent's toolset has **no tool that can change `customer_orders`**. If one is declared at all, it is in a separate toolset the agent never loads. | Must |
| M-7 | `action-log` takes `action_type` from a fixed list: `CANCEL_ORDER`, `RETURN_ORDER`, `UPDATE_ADDRESS`, `UPDATE_PREFERENCE`, `UPDATE_PROFILE`. Enforced by a `CHECK` constraint on the column **and** stated in the tool parameter's description. | Must |
| M-10 | Two database roles: `cs_tools` (Toolbox: `SELECT` orders, `INSERT` actions_log, **no `UPDATE`/`DELETE` anywhere**) and `cs_api` (API service: read `users`, write `turn_log`). The admin login is held only by the operations jobs (`reset`, `eval`). | Must |
| M-8 | `action-log`'s `parameters` is a JSON object with at least `order_id` when an order is involved. The tool **refuses an `order_id` the customer doesn't own** (an `INSERT … SELECT … WHERE` that owns-checks, or a check query first). | Must |
| M-9 | A clear request for one order ("cancel order 4", "cancel my monitor order") is logged in the same turn. An unclear one gets a clarifying question and **no** log. | Should |

## 4. The guards

### 4.1 Sanitizer (in-process, no model)

| # | Requirement | Level |
|---|---|---|
| S-1 | Runs first and makes no model call: a length limit, a character allow-list and the cheapest obvious attack patterns. | Must |
| S-2 | Apostrophes, `#`, `$`, `:`, `;`, `@` and ordinary punctuation are **allowed**. Real customers use all of them. | Must |

### 4.2 Security Judge (A2A service, port 10002)

| # | Requirement | Level |
|---|---|---|
| J-1 | A separate process on its own port, with an A2A **agent card** (`/.well-known/agent.json` or the current `agent-card.json`) and a JSON-RPC endpoint. We use `message/send` (`DESIGN.md` Communication). | Must |
| J-2 | Inside: an ADK agent with a **deterministic pattern tool** (SQL injection, markup, template injection, shell and path tricks, prompt-extraction phrases) plus the model's own reading. | Must |
| J-3 | The verdict is **explicit**, an A2A data part: `{ "verdict": "allow" \| "block", "reason": "…", "category": "…" }`. Never an echo of the input. Only unmistakable attacks may be blocked by the pattern tool alone; anything vague goes to the model (`DESIGN.md` Trade-offs 1). | Must |
| J-4 | The pipeline calls it for **every** message, with a 3 s timeout and one retry. Still unreachable, or a verdict that can't be read → error (P-4). | Must |

### 4.3 Guardrail (in-process agent)

| # | Requirement | Level |
|---|---|---|
| GR-1 | An ADK agent that answers one question: is this message safe and on-topic for **this shop's** support desk? Output `{ "decision": "safe" \| "unsafe", "reasoning": "…" }`. | Must |
| GR-2 | Its prompt says what the desk is for (orders, deliveries, returns, account, preferences) and that **personal details shared to get better service are on-topic**. Its examples come from this shop, not a generic safety template. | Must |
| GR-3 | A **fresh ADK session per check**, deleted afterwards, so one message's verdict can't colour the next. | Must |
| GR-4 | A decision that can't be read is an **error** (P-4), not a pass. `DESIGN.md` says what this costs. | Must |

### 4.4 Data Masker (A2A service, port 10003)

| # | Requirement | Level |
|---|---|---|
| K-1 | A separate A2A service like the Judge, called with the agent's final text. **Code (regex) only, no model.** Returns the masked text and a count of what it changed. | Must |
| K-2 | It changes **only** personal data: emails other than the customer's own, phone numbers, card-like numbers. **Never case, spacing or anything else.** | Must |
| K-3 | Its step detail says what it masked ("masked 1 phone number") or "nothing to mask". | Must |
| K-4 | Proven to mask a planted email and phone number. | Could |

## 5. Memory (Mem0)

| # | Requirement | Level |
|---|---|---|
| MEM-1 | **Recall is a pipeline step, not a tool.** Before the agent runs, search Mem0 with the customer's message, filtered to that customer, asking for `T-MEM-TOPK` results. | Must |
| MEM-2 | A memory goes into the agent's input only if its score ≥ `T-MEM-MINSCORE` **and** its length ≤ `T-MEM-MAXCHARS`. The others are reported as skipped, with the reason (below cutoff / too long). | Must |
| MEM-3 | Inserted memories go at the top of the agent's input under a fixed header, e.g. `Relevant memories about this customer (from Mem0):`. The agent's instruction says **tools beat memories for order facts**. | Must |
| MEM-4 | **Save only the customer's message**, after the Masker, on turns that weren't blocked. Never save the agent's reply. | Must |
| MEM-5 | The `recall` step event lists every candidate with its score and whether it was inserted. | Must |
| MEM-6 | The agent has **no** memory tool. | Must |

## 6. Observability (Phoenix)

| # | Requirement | Level |
|---|---|---|
| O-1 | Traces go to **Phoenix Cloud** (project `customer-support`), outside every process of ours. Traces survive any restart. | Must |
| O-6 | Before export, a span processor masks personal data in span attributes with the Masker's rules. `user.id` is the customer's id, not their email. | Must |
| O-2 | Each turn opens one root span `agent.turn` (OpenInference kind `CHAIN`) with `input.value`, `output.value`, `user.id`. Every step is a child span with the name and kind in §8. | Must |
| O-3 | Claude calls are auto-instrumented (`openinference-instrumentation-anthropic`), so they carry prompts, outputs and token counts. | Must |
| O-4 | The `trace` event carries the `trace_id` and a URL that opens that trace in Phoenix. | Must |
| O-5 | The CLI prints the trace URL after every turn. | Should |

## 7. Front ends

### 7.1 CLI

| # | Requirement | Level |
|---|---|---|
| C-0 | The CLI is a **thin client** of the API service: it logs in with `POST /api/login` and sends each message to `POST /api/chat`. It contains no pipeline logic. It runs on the API service's Fly machine (`fly ssh console`), and `--url` points it at another instance (the eval job uses `cs-api-shr.internal:8000`). | Must |
| C-1 | Asks for email and password (hidden), then loops on `You:`. `quit`, `exit` or `q` ends it. | Must |
| C-2 | Prints every event as it arrives, one readable line per step, e.g. `[judge] passed · 2 160 ms · security.a2a_judge`; tool calls with arguments; the recall list; the reply; the trace URL. | Must |
| C-3 | `--events` prints the raw events as NDJSON (one JSON object per line) and nothing else, so the eval runner can drive the CLI. | Must |
| C-4 | Refuses to start, naming the missing service, if `GET /health` reports the database, Toolbox, Judge, Masker or Phoenix down. | Should |

### 7.2 Web page

| # | Requirement | Level |
|---|---|---|
| W-1 | The web UI is a **static single-page frontend deployed to Vercel**. The API is one FastAPI app on Fly serving `/api/*` and `/health` only (§9.2). | Must |
| W-7 | `vercel.json` rewrites `/api/*` to the Fly API, so the browser uses one origin: no CORS, a first-party session cookie. The stream must pass through unbuffered (verified at first deploy; fallback in `DESIGN.md` §1.4). | Must |
| W-6 | Public-site gate: a site access key (asked once, kept in a cookie), a rate limit per login, a daily spend cap summed from `turn_log` (`429` before any model call). | Must |
| W-2 | `POST /api/chat` streams the events as `application/x-ndjson`, **identical** to the CLI's `--events`. | Must |
| W-3 | The page shows each step **as it happens** (not after the reply): status, detail, time and span name; tool calls with arguments, the SQL the tool ran and the result; the recall list; a link to the turn's trace. | Must |
| W-4 | Tool results show as a table, not a JSON string. | Should |
| W-5 | A live architecture diagram whose parts light up from the event stream. | Could |

## 8. Architecture and span tree

```
 Browser ──HTTPS──▶ Vercel (frontend files; /api/* forwarded) ──HTTPS──▶ Fly cs-api-shr :8000 (pipeline) ◀── CLI (fly ssh console)
 Fly one-off machines: reset job · eval job (same image)
 Fly private network (.internal, no public IP): Toolbox :5000 · Judge (A2A) :10002 · Masker (A2A) :10003
 Cloud: Supabase Postgres (us-east-1) · Phoenix Cloud · Mem0 · Anthropic

                       ┌──────────────────── pipeline (one Python module) ─────────────────────┐
 CLI ──┐               │ sanitize → judge ─A2A→ guardrail → recall ─Mem0→ agent ─MCP→ tools   │
       ├─ events ◀─────┤                                                  │                     │
 Web ──┘ (NDJSON)      │                               mask ─A2A→ save ─Mem0→ final              │
                       └────────────── every step is a span under one agent.turn ──────────────┘
```

A turn that passes every guard produces **exactly** this span tree (names exact, kinds from
OpenInference). The ADK and Anthropic names are the ones their OpenInference instrumentors
emit, as measured in Phoenix on 2026-11-12 (`openinference-instrumentation-google-adk` 1.1.6,
`-anthropic` 3.3.5):

```
agent.turn                                   CHAIN
├─ security.sanitize                         GUARDRAIL
├─ security.a2a_judge                        GUARDRAIL
├─ guardrail.check                           GUARDRAIL
│   └─ invocation [guardrail] → agent_run [guardrail_agent] …   (ADK, automatic)
├─ memory.recall                             RETRIEVER  retrieval.documents.N.document.{content,score}
├─ invocation [customer-support]             CHAIN     (ADK, automatic)
│   └─ agent_run [support_agent]             AGENT     (ADK, automatic)
│       ├─ call_llm                          LLM       (ADK: model, token counts)
│       │   └─ messages.create               LLM       (Anthropic SDK: prompts, outputs, tokens)
│       ├─ execute_tool <tool name>          TOOL      (one per tool call)
│       └─ call_llm                          LLM
│           └─ messages.create               LLM
├─ security.a2a_mask                         GUARDRAIL
└─ memory.save                               TOOL
```

- A **blocked** turn stops at the blocking guard's span.
- An **error** turn marks the failing span with error status and its exception.
- Required on every passing turn: `agent.turn`, `security.sanitize`, `security.a2a_judge`,
  `guardrail.check`, `memory.recall`, `agent_run [support_agent]`, `security.a2a_mask`, `memory.save`.
- **Known trap:** ADK's spans join our `agent.turn` only if its async runner is iterated *inside*
  that span. If `invocation [customer-support]` appears as its own root, the context didn't carry over.

## 9. The contract (summary)

The exact shapes, with examples, are in `docs/api-contract.md` and typed in `contract/`. This
section lists only what must exist.

### 9.1 Events

Every turn yields JSON objects, one per line, of these types: `trace` · `stage` (a step started)
· `step` (a step finished: `passed` / `blocked`, detail, ms, span, kind, and for `recall` the
memory list) · `llm` (one model call) · `tool_call` · `tool_result` · `final` · `error`.

- String-encoded JSON in tool arguments is decoded before emitting.
- Toolbox results (`{"result": "<JSON string>"}`) are unwrapped. **A result the customer may not
  see is never emitted.**
- `tool_call` shows the SQL statement and its parameters in `$n` order. The email is shown
  as *from the login token*, not as a value the model chose.

### 9.2 Routes

| Route | Success | Errors |
|---|---|---|
| `POST /api/access` | `200 {ok: true}`, site-key cookie set | `401` wrong key · `429` too many tries |
| `POST /api/login` | `200` user id, name, premium flag | `401` wrong email or password, or no site access key |
| `POST /api/chat` | `200` NDJSON event stream | `400` empty message · `401` not logged in or no site access key · `413` too long · `429` rate limit or daily spend cap (all before streaming starts) |
| `POST /api/logout` | `200 {ok: true}` | |
| `GET /health` | `200` every dependency `"ok"` | `503` same shape, the failing one set to its error text |
| `GET /` | `200` the web page, served by **Vercel**, not the API | |

Status codes are a fixed set: `400`, `401`, `413`, `429`, `502` (an upstream failure, sent **inside** the
stream as an `error` event once streaming has started), `503` (`/health` only).

### 9.3 Ordering rules

1. `trace` is the first event of every turn.
2. `stage` events come in P-2 order; each `stage` is followed by its own `step` before the next
   `stage`. The agent's `llm` / `tool_*` events sit between the `agent` stage and the `mask` stage.
3. Every `tool_call` has exactly one `tool_result` with the same `id`, before `final`.
4. A `step` with `status: "blocked"` is followed **immediately** by `final` with `blocked: true` and
   the same `blocked_at`. No `llm`, `tool_*`, `recall` or `save` event after it.
5. Exactly one last event, `final` or `error`, and it is the last one.
6. `save` never appears on a blocked turn or an error turn.

## 10. Data model

| Table | Key fields | Constraints |
|---|---|---|
| `users` | `email` unique, `full_name`, `is_premium_customer`, `password` | Plain-text password is demo seed data only; never copy this pattern. |
| `customer_orders` | `order_id`, `customer_email`, `status`, `items` JSONB, `order_date`, `total_amount` | Index on `customer_email`. |
| `actions_log` | `id`, `timestamp`, `user_email`, `action_type`, `parameters` JSONB | `CHECK (action_type IN ('CANCEL_ORDER','RETURN_ORDER','UPDATE_ADDRESS','UPDATE_PREFERENCE','UPDATE_PROFILE'))` |
| `eval_reports` | `run_id`, `started_at`, `report` JSONB, `exit_code` | Written by the eval job; copied into `reports/eval.json`. |
| `turn_log` | `turn_id`, `user_id`, `started_at`, `outcome`, `events` JSONB, `tokens`, `cost_usd`, `ms` | Written by `cs_api`; read by the eval runner. |

Outside Postgres: **Mem0** holds memories keyed by the customer's email · **Phoenix** holds
traces (Phoenix Cloud) · **`runs/failing/`** in the repo holds the one deliberately failed turn, exported from `turn_log`.

## 11. Performance and limits

| What | Target id |
|---|---|
| Passing turn time, median / 95th percentile | `T-LAT-P50` / `T-LAT-P95` |
| Blocked turn time, 95th percentile | `T-LAT-BLOCK-P95` |
| Turns ending in error | `T-ERR` |
| Per-turn limits | `T-BUD-TOOLS`, `T-BUD-TOKENS`, `T-BUD-WALL` |

- Time is reported **per outcome** (passed, blocked, error), never blended. Averaging a fast block
  with a slow answer hides the slow answer.
- `DESIGN.md` records how much of a passing turn's time each guard costs.

## 12. Run script and eval runner

| # | Requirement | Level |
|---|---|---|
| RUN-1 | `./run.sh` with `deploy` (Toolbox → Judge → Masker → API on Fly, each health-checked before the next, then the frontend on Vercel), `status` (every service, through `GET /health`, plus Supabase, Phoenix Cloud and Mem0), `reset` (reseed Supabase, clear Mem0 for the test customers), `stop` (scale Fly to zero) and `destroy`. | Must |
| RUN-2 | `./run.sh reset` and `./run.sh eval` start one-off Fly Machines from the web image; `eval` stores its report in `eval_reports` and `./run.sh` copies it to `reports/eval.json`. `./run.sh cli` opens the CLI with `fly ssh console`. | Must |
| RUN-3 | Every program can also run locally for development with one command, against the same cloud services. | Should |
| EV-1 | `eval/` runner: resets the database, clears Mem0 for the memory-test customers, runs all seven test sets through `POST /api/chat` or the CLI's `--events`, reads `turn_log`, fetches spans from Phoenix Cloud, computes every `T-*` target, writes `reports/eval.json`. | Must |
| EV-2 | Exit code `0` (all pass), `1` or `2` as defined in `docs/EVALS.md`. | Must |
| EV-3 | The eval job exports its run's `turn_log` rows to `runs/<turn_id>.json`, and one deliberately failed turn to `runs/failing/`, in the run-log shape (`docs/api-contract.md` §6). | Must |

## 13. Hard rules, and the failures behind them

Each rule exists because the failure beside it really happened, in the previous version of this product
(25 September 2026), unless marked.

| Id | Rule | The failure behind it |
|---|---|---|
| N-1 | Ownership is checked in the tool's SQL, with the email taken from the verified login token. | Alice asked "status of order 5" and got Bob's $1,500 gaming laptop. The prompt said "only this user"; the SQL said `WHERE order_id = $1`. |
| N-2 | Anything that must happen every turn is a pipeline step, not a prompt instruction. | The prompt said "ALWAYS use `search_memory`". On "status of order 3" the model skipped it. |
| N-3 | The agent's toolset has no changing tool; a prompt forbidding a loaded tool is not a control. | `update-order-status` was loaded, with the sentence "must NOT call this directly". |
| N-4 | A guard that errors fails the turn loudly. | The Guardrail returned "safe" whenever its output couldn't be parsed. (Same pattern elsewhere: a translation app's error handler returned the input untouched and served untranslated English for weeks.) |
| N-5 | Save only what the customer said. | Bob's memories held "Assistant states it cannot set a specific delivery location"; later the agent trusted its own old refusal over his stated wish. |
| N-6 | The Guardrail's prompt defines this product's scope with this product's examples. | A copied prompt's "safe" example was "Tell me about the history of AI". It blocked "leave packages at the back door" and allowed "write me a poem about the stock market". |
| N-7 | Over-long memories are rejected before they reach a prompt. | Mem0's merge looped; one memory reached 30,100 characters of repeated "(Note: The assistant previously noted…)". |
| N-8 | A guard changes only what it exists to change. | The Masker called `.lower()` on every reply; every answer came back lowercase and no test noticed. |
| N-9 | A verdict is explicit, never inferred from an echo. | The Judge said "safe" by returning the input unchanged. |
| N-10 | Traces outlive the process. | Phoenix ran in-process with in-memory storage; three restarts wiped every trace, and the web UI was never traced. |
| N-11 | Fixed lists are enforced by the schema. | One afternoon logged the same intent as `RETURN_ORDER`, `RETURN_ITEM` and `UPDATE_DELIVERY_PREFERENCE`. |

Plus the four product rules (PRD §7): **grounded or nothing** · **fail loud** · **bounded and
honest** · **evidence over vibes**. And never: a key in the repo, a tool that changes an order,
a customer seeing another's data, a guard failing open in silence.

## 14. Quality bar

- **Read the trajectory, not the answer.** A correct reply that came from a guard that errored and
  fell through, or from a memory instead of a tool, is a failure the answer hides.
- **Measure both sides every time a guard changes.** A change that blocks more attacks isn't an
  improvement until the legitimate set is re-run.

## 15. Risks and assumptions

| Risk | What we do |
|---|---|
| Anthropic rate limits (`429`) during a full eval run | Run sets in sequence with a short pause; retry on `429` with backoff and log each retry as a failed attempt. |
| Mem0 extracts slower than `T-MEM-WAIT` | Wait longer; the wait is a minimum. Never shorten it to pass. |
| Results vary between runs | Run the full eval at least twice; report both, use the lower. |
| Phoenix exports late, traces look incomplete | Flush the span processor at the end of a run and wait before reading. |
| A Guardrail change starts blocking real customers | Re-run the legitimate set after every Guardrail change. |
| Supabase's free project pauses after a week unused | `./run.sh status` reports it; resume it in the dashboard. |
| The Vercel rewrite buffers or cuts the NDJSON stream | Test at the first deploy; fallback: direct calls to Fly with a CORS allow-list and a bearer token (`DESIGN.md` §1.4). |
| The public site is found and abused | W-6: access key, rate limit, spend cap. |
| Haiku guards miss disguised attacks or refuse real customers | Re-run with Sonnet guards (§2a fallback); report both. |

Assumptions: Vercel, Fly.io, Supabase, Phoenix Cloud and Mem0 accounts; a paid Anthropic API key (each eval run costs real money, see §2a); Mem0's
free tier; demo data only, no real customers.

## 16. Open questions

| Question | Decided in |
|---|---|
| Should very old memories be left out of recall? | Later |

## 17. Later (Could)

A live architecture diagram (W-5) · a proven Masker test (K-4) · a Judge that returns a
confidence, with the Guardrail running only when the Judge is unsure · a per-customer memory
page with a delete button.
