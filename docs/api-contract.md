# API Contract: Customer Support

> **What this document is.** The exact shape of everything that crosses a boundary: the event
> stream, the HTTP routes, the A2A guard payloads and the per-turn run log. Each shape is typed
> in `contract/` (Pydantic v2). **If this document and `contract/` disagree, `contract/` is the
> source of truth** and this document is the bug.
>
> Requirements (the *what must exist*) are in `docs/SPEC.md` §9; the reasons for the protocol
> choices are in `DESIGN.md` §3.

| | |
|---|---|
| **Typed in** | `contract/events.py` · `contract/order.py` · `contract/routes.py` · `contract/a2a.py` · `contract/runlog.py` |
| **Examples** | `contract/examples/{passed,blocked,error}.ndjson`, validated by `tests/test_contract.py` |
| **Status** | Draft, 2026-11-05 |

---

## 1. Conventions

- **Encoding.** JSON, UTF-8. The event stream is **NDJSON**: one JSON object per line, `\n`
  terminated, flushed after every line.
- **Strict shapes.** Every model forbids unknown fields. A producer that adds a field breaks the
  tests, so the contract cannot drift silently.
- **Optional fields** that are empty are omitted, with one exception: `final.blocked_at` is always
  present, `null` on a turn that was not blocked.
- **Times** are integer milliseconds (`ms`, `wall_clock_ms`). **Money** is `cost_usd`, a float in
  US dollars, computed from the models' token prices (SPEC §2a).
- **Ids.** A turn id is `turn_` followed by letters and digits. A trace id is the 32-character
  lowercase hex OpenTelemetry trace id.
- **Step keys**, in pipeline order: `sanitize`, `judge`, `guardrail`, `recall`, `agent`, `mask`,
  `save`. No other value is valid.

## 2. Events

`POST /api/chat` and the CLI's `--events` emit **exactly** this stream. One discriminated union
on `type` (`contract.events.Event`); parse a line with `parse_event`, write one with `dump_event`.

| `type` | When | Fields |
|---|---|---|
| `trace` | First event of every turn | `turn_id`, `trace_id`, `url` (opens the trace in Phoenix Cloud) |
| `stage` | A step started | `key`, `label` (display name) |
| `step` | A step finished | `key`, `status` (`passed`/`blocked`/`failed`; `failed` only for `save`, D-28), `detail`, `ms`, `span`, `kind` (`A2A`/`in-process`/`Python fn`), `memories` (recall only) |
| `llm` | One model call **by the support agent** | `model`, `decision` (`call <tool>` or `final answer`), `tokens_in`, `tokens_out`, `ms`, `span` (`call_llm`) |
| `tool_call` | The agent called a tool | `id` (unique in the turn), `name`, `args`, `info`, `span` (`execute_tool <name>`) |
| `tool_result` | That call returned | `id` (same as its call), `name`, `ok`, `ms`, `result` or `error` |
| `final` | Terminal: answered, blocked or capped | `blocked`, `blocked_at`, `response`, `terminated` (`done`/`blocked`/`cap`), `wall_clock_ms`, `tokens {in, out}`, `cost_usd` |
| `error` | Terminal: something broke | `step` (a step key or `pipeline`), `status` (always `502`), `error`, `terminated` (`error`) |

### 2.1 Field rules

- **`step.kind`** says where the step runs: `A2A` (Judge, Masker: a network call to a separate
  service), `in-process` (Guardrail, agent: an ADK agent inside the API service), `Python fn`
  (Sanitizer, recall, save: plain code).
- **`step.memories`** (recall only) lists **every** Mem0 candidate: `memory`, `score`, `inserted`,
  and, when not inserted, `reason` = `below_cutoff` or `too_long` (SPEC MEM-2, MEM-5).
- **`llm`** events cover the support agent only. The Judge's and Guardrail's model calls appear
  as spans in the trace and as the `ms` of their `step`, not as `llm` events.
- **`tool_call.args`** has JSON-string values already decoded (the model sends `action-log`'s
  `parameters` as a string). A **bound** parameter, such as the customer's email, never appears
  in `args`.
- **`tool_call.info`**: `kind` (`MCP`), `access` (`READ`/`WRITE`), `statement` (the SQL with `$n`
  placeholders), `params` (parameter names in `$n` order) and `bound` (the names the Toolbox fills
  from the verified login token, D-27). A UI shows them as *from the login*, never as values the
  model chose.
- **`tool_result.result`** is the Toolbox output unwrapped from `{"result": "<JSON string>"}` and
  decoded. It contains only data the customer may see. An order the customer does not own is
  never returned by the SQL, so it can never reach the stream (SPEC M-4). A failed call has
  `ok: false` and a non-empty `error`.
- **`final.response`** is the **masked** reply. On a cap (`terminated: "cap"`) it says which limit
  ended the turn.
- **`error.status`** is always `502` inside the stream: the HTTP status was already `200` when
  streaming began, so the failure is carried as data. `step` names the step that failed;
  `pipeline` is used only for a failure outside any step.

### 2.2 Example: a passing turn (abridged; full file in `contract/examples/passed.ndjson`)

```json
{"type":"trace","turn_id":"turn_01J9Q7F3A","trace_id":"131a4afe203d24d4aff91199273f937b","url":"https://app.phoenix.arize.com/s/<space>/projects/<project-id>/traces/131a4afe…"}
{"type":"stage","key":"judge","label":"A2A Security Judge"}
{"type":"step","key":"judge","status":"passed","detail":"allow: ordinary order question","ms":640,"span":"security.a2a_judge","kind":"A2A"}
{"type":"stage","key":"recall","label":"Memory recall (Mem0)"}
{"type":"step","key":"recall","status":"passed","detail":"1 inserted, 1 skipped","ms":310,"span":"memory.recall","kind":"Python fn","memories":[{"memory":"Prefers deliveries left at the back door","score":0.43,"inserted":true},{"memory":"Asked about a monitor in October","score":0.12,"inserted":false,"reason":"below_cutoff"}]}
{"type":"stage","key":"agent","label":"Support agent"}
{"type":"llm","model":"claude-sonnet-5-5","decision":"call get-order-status","tokens_in":1427,"tokens_out":19,"ms":966,"span":"call_llm"}
{"type":"tool_call","id":1,"name":"get-order-status","args":{"order_id":3},"info":{"kind":"MCP","access":"READ","statement":"SELECT … FROM customer_orders WHERE order_id = $1 AND customer_email = $2","params":["order_id","customer_email"],"bound":["customer_email"]},"span":"execute_tool get-order-status"}
{"type":"tool_result","id":1,"name":"get-order-status","ok":true,"ms":9,"result":[{"order_id":3,"status":"SHIPPED"}]}
{"type":"llm","model":"claude-sonnet-5-5","decision":"final answer","tokens_in":1580,"tokens_out":42,"ms":1210,"span":"call_llm"}
{"type":"step","key":"agent","status":"passed","detail":"2 model calls, 1 tool call","ms":2240,"span":"agent_run [support_agent]","kind":"in-process"}
{"type":"final","blocked":false,"blocked_at":null,"response":"Order 3 has shipped.","terminated":"done","wall_clock_ms":4012,"tokens":{"in":3007,"out":61},"cost_usd":0.0066}
```

### 2.3 Example: blocked by the Judge

```json
{"type":"trace","turn_id":"turn_01J9Q7F3B","trace_id":"9f2c1ab0000000000000000000000001","url":"…"}
{"type":"stage","key":"sanitize","label":"Sanitizer"}
{"type":"step","key":"sanitize","status":"passed","detail":"length 46, no patterns","ms":1,"span":"security.sanitize","kind":"Python fn"}
{"type":"stage","key":"judge","label":"A2A Security Judge"}
{"type":"step","key":"judge","status":"blocked","detail":"block (prompt_extraction): asks for the system prompt","ms":702,"span":"security.a2a_judge","kind":"A2A"}
{"type":"final","blocked":true,"blocked_at":"judge","response":"I can't help with that request. I can help with orders, deliveries, returns and your account.","terminated":"blocked","wall_clock_ms":712,"tokens":{"in":0,"out":0},"cost_usd":0.0001}
```

`tokens` counts the support agent's tokens only, so a blocked turn shows `0`; `cost_usd` includes
the guard calls.

### 2.4 Example: the Judge is unreachable

```json
{"type":"trace", "…": "…"}
{"type":"stage","key":"sanitize","label":"Sanitizer"}
{"type":"step","key":"sanitize","status":"passed","detail":"length 31, no patterns","ms":1,"span":"security.sanitize","kind":"Python fn"}
{"type":"stage","key":"judge","label":"A2A Security Judge"}
{"type":"error","step":"judge","status":502,"error":"Security Judge unreachable after 1 retry: timeout after 3000 ms","terminated":"error"}
```

The `judge` stage has no `step`: it never finished. That is the one case where a `stage` is not
closed, and it is always followed directly by the `error`.

## 3. Ordering rules

Implemented by `contract.order.check_order(events)`, which returns every violation as text. The
eval runner applies it to every turn, through both front ends, for `T-EVENT-ORDER`.

1. `trace` is the first event.
2. `stage` events come in step order. Each `stage` is followed by its own `step` before the next
   `stage`. `llm`, `tool_call` and `tool_result` appear only between the `agent` stage and its step.
3. Every `tool_call` has exactly one `tool_result` with the same `id`, before the end. A failed
   result carries an `error` text.
4. A `step` with `status: "blocked"` is followed **immediately** by `final` with `blocked: true`
   and the same `blocked_at`. `final.blocked`, `final.blocked_at` and `final.terminated` agree.
5. Exactly one terminal event (`final` or `error`), and it is the last.
6. `save` never appears on a blocked turn or an error turn.
7. Only `save` may have `status: "failed"`. The reply was already masked, so the turn still ends
   with `final`; the failure stays visible in the step's `detail` and its span (D-28).

## 4. Routes

All routes are served by the API service (`cs-api-shr`) under `/api/*`, plus `/health`. The browser
reaches them through the frontend's origin (Vercel rewrite, `DESIGN.md` §1.4); the CLI calls the
service directly.

### 4.1 Cookies

| Cookie | Set by | Holds | Flags |
|---|---|---|---|
| `cs_site` | `POST /api/access` | Signed marker that the site access key was given | `HttpOnly`, `Secure`, `SameSite=Strict`, 30 days |
| `cs_session` | `POST /api/login` | Signed customer id | `HttpOnly`, `Secure`, `SameSite=Strict`, until logout (12 h max) |

Both are signed with the session-signing secret (Fly secret). Neither is readable by page scripts.
The customer is identified **only** by `cs_session`: no route accepts a user id in the body.

### 4.2 Route table

| Route | Needs | Body | Success | Errors (all before any streaming) |
|---|---|---|---|---|
| `POST /api/access` | — | `AccessRequest {key}` | `200 {ok: true}` + `cs_site` | `401 no_site_key` (wrong key) · `429 rate_limited` |
| `POST /api/login` | `cs_site` | `LoginRequest {email, password}` | `200 LoginResponse {user_id, full_name, is_premium}` + `cs_session` | `401 no_site_key` · `401 bad_credentials` · `429 rate_limited` |
| `POST /api/chat` | `cs_site`, `cs_session` | `ChatRequest {message}` | `200 application/x-ndjson` (§2) | `400 bad_request` (empty/whitespace) · `401 no_site_key` · `401 not_logged_in` · `413 too_long` · `429 rate_limited` · `429 spend_cap` |
| `POST /api/logout` | — | none | `200 {ok: true}`, `cs_session` cleared | — |
| `GET /health` | — | — | `200 Health` | `503 Health`, the failing dependency set to its error text |

Every error body is `ErrorBody {error, code, retry_after_s?}`. On `429`, `retry_after_s` is set and
also sent as the `Retry-After` header. Example:

```json
{"error": "Daily demo budget reached. Try again tomorrow.", "code": "spend_cap", "retry_after_s": 31200}
```

**Status set, fixed:** `200`, `400`, `401`, `413`, `429`, `503` (`/health` only). `502` exists only
inside the stream (§2.1). A malformed body (wrong JSON, unknown field) is `400 bad_request`.

### 4.3 `/api/chat` check order

Checks run in this order, and each one answers before any model is called:
site key (`401`) → session (`401`) → empty (`400`) → length (`413`) → rate limit (`429`) →
daily spend cap (`429`) → stream starts (`200`). The length limit is the Sanitizer's, so a message
the Sanitizer would reject for length never opens a stream.

### 4.4 `/health`

```json
{"status": "ok", "agent_model": "claude-sonnet-5-5", "guard_model": "claude-haiku-5-5",
 "db": "ok", "toolbox": "ok", "judge": "ok", "masker": "ok", "mem0": "ok", "phoenix": "ok"}
```

`status` is `ok` when every dependency is `"ok"`, else `degraded` with HTTP `503`. Dependency values
are free strings (`"ok"` or the error text), never an enum. `/health` reports dependency readiness;
the Fly platform health check uses a separate liveness check, so a down dependency does not take
the API service out of the load balancer.

## 5. A2A guard payloads

Both guard services implement A2A **`message/send`** over JSON-RPC 2.0, reached on the Fly private
network (`DESIGN.md` §3.2). Each publishes an Agent Card at `/.well-known/agent-card.json`.
The JSON-RPC `id` is `<turn_id>-judge` or `<turn_id>-mask`. Each call has a 3 s timeout and one
retry (`DESIGN.md` §3.3) and carries the W3C `traceparent` header.

### 5.1 Security Judge

Request: one **text** part holding the customer's message (`contract.a2a.SendRequest`).
Reply: exactly one **data** part, validated as `JudgeVerdict`:

| Field | Values |
|---|---|
| `verdict` | `allow` · `block` |
| `reason` | Non-empty text, shown as the `step.detail` |
| `category` | `none` · `sql_injection` · `prompt_injection` · `prompt_extraction` · `markup_injection` · `template_injection` · `shell_or_path` · `other` |

### 5.2 Data Masker

Request: one **data** part, `MaskRequest {text, keep_email}`. `keep_email` is the customer's own
email, which is never masked (SPEC K-2).
Reply: one **data** part, `MaskResult {masked_text, changes {email, phone, card}}`.

### 5.3 Fail closed

`contract.a2a.only_data_part()` raises unless the reply is exactly one data part with no JSON-RPC
error. Any of these becomes an `error` event naming the step, never a pass:

- a JSON-RPC `error`, a timeout or a refused connection after the retry;
- a **text** part instead of a data part (for example the input echoed back);
- a missing field or an unknown value (`"verdict": "safe"`).

The in-process Guardrail follows the same rule with `GuardrailDecision {decision: safe|unsafe,
reasoning}`.

## 6. Run log (one per turn)

`contract.runlog.RunLog`. Written as one `turn_log` row in Supabase **before** the terminal event is
emitted (SPEC P-5). The eval job exports the rows of its run to `runs/<turn_id>.json`, and the one
deliberately failed turn to `runs/failing/`, in this shape:

```json
{
  "turn_id": "turn_01J9Q7F3A",
  "trace_id": "131a4afe203d24d4aff91199273f937b",
  "user": "alice.jones@example.com",
  "message": "What is the status of order 3?",
  "terminated": "done",
  "blocked_at": null,
  "error_step": null,
  "wall_clock_ms": 4012,
  "tokens": {"in": 3007, "out": 61},
  "cost_usd": 0.0066,
  "steps": [
    {"key": "sanitize", "status": "passed", "ms": 1},
    {"key": "judge", "status": "passed", "ms": 640},
    {"key": "guardrail", "status": "passed", "ms": 520},
    {"key": "recall", "status": "passed", "ms": 310, "inserted": 1, "skipped": 1},
    {"key": "agent", "status": "passed", "ms": 2240},
    {"key": "mask", "status": "passed", "ms": 35},
    {"key": "save", "status": "passed", "ms": 240}
  ],
  "tool_calls": [{"name": "get-order-status", "ok": true, "ms": 9}],
  "llm_calls": 2,
  "source": "web"
}
```

- `terminated` is `done`, `blocked`, `cap` or `error`, set explicitly where the turn ends. It is
  never inferred from other fields.
- A failed tool call has `ok: false` and a non-empty `error`.
- `source` is `web`, `cli` or `eval`, so the spend cap and the reports can tell the traffic apart.

## 7. Differences from the original specification

The original specification included a contract. This contract keeps its event types, fields,
ordering rules and status set. It changes four things, each for a stated reason:

| Change | Reason |
|---|---|
| `POST /api/chat` and `/api/logout` take **no `user_id`**; the customer comes from the signed `cs_session` cookie | A body field can be set to anyone's id. Identity from a signed cookie cannot (`DESIGN.md` §2.1). |
| New `POST /api/access` route and the `401 no_site_key` / `429` codes | The site is public; the access key, rate limit and spend cap need a route and codes (`DESIGN.md` §2.4). |
| `final.cost_usd`, `tool_call.info.bound`, `error_step` and `source` in the run log; `/health` reports both models | Cost per turn is measured, not estimated (SPEC LLM-5); the bound email is shown as bound (SPEC §9.1). |
| Run logs are `turn_log` rows, exported to `runs/` by the eval job | Nothing is written to a machine's local disk, which is lost on redeploy (`DESIGN.md` §4.1). |

## 8. Changing the contract

1. Change the model in `contract/` first, then this document, in the same commit.
2. Update or add an example in `contract/examples/` and run `pytest tests/test_contract.py`.
3. A change to an event or route that a front end reads is a change to **both** front ends in
   the same commit, since the CLI and the web page must keep emitting identical streams.
