# Decisions: Customer Support

> **What this document is.** Every significant choice made for this product, dated, with the
> options considered and what each choice costs. One short entry per decision, in the
> Architecture Decision Record (ADR) style. The detail lives in `DESIGN.md`, `docs/SPEC.md` and
> `docs/api-contract.md`; each entry points to it, so nothing is stated twice.
>
> **Rules.** Entries are never deleted. A changed decision is marked *Superseded by D-xx* and a
> new entry is added. A decision not yet made is listed under §3 *Open*.

| | |
|---|---|
| **Status values** | **Accepted** · **Superseded** · **Open** |
| **Confidence** | Stated only where it is low or medium; otherwise high |
| **Status** | Living document, started 2026-11-03 |

---

## 1. Index

| Id | Date | Decision | Area | Status |
|---|---|---|---|---|
| D-01 | 11-03 | Every model is Claude | Models | Accepted |
| D-02 | 11-03 | Guards on Haiku 5.5, agent on Sonnet 5.5 | Models | Superseded by D-03 |
| D-03 | 11-04 | Guards on Sonnet 5.5 | Models | Superseded by D-04 |
| D-04 | 11-05 | Guards back on Haiku 5.5; Sonnet as measured fallback | Models | Accepted |
| D-05 | 11-04 | Database on Supabase Postgres | Hosting | Accepted |
| D-06 | 11-04 | Traces on Phoenix Cloud | Hosting | Accepted |
| D-07 | 11-04 | Backend services on Fly.io, region `iad` | Hosting | Accepted |
| D-08 | 11-05 | Frontend on Vercel, one origin via rewrite | Hosting | Accepted |
| D-09 | 11-04 | CLI is a thin client of `POST /api/chat`, run on Fly | Front ends | Accepted |
| D-10 | 11-04 | Secrets only in Fly secrets | Security | Accepted |
| D-11 | 11-04 | Ownership in SQL with a bound email, plus a result check | Security | Superseded by D-27 |
| D-12 | 11-04 | Two least-privilege database roles | Security | Accepted |
| D-13 | 11-04 | Public-site gate: access key, rate limit, spend cap | Security | Accepted |
| D-14 | 11-05 | Identity only from a signed cookie; no `user_id` in bodies | Security | Accepted |
| D-15 | 11-04 | Masker is regex code, no model | Guards | Accepted |
| D-16 | 11-04 | Patterns block alone only for unambiguous attacks | Guards | Accepted (low confidence) |
| D-17 | 11-04 | Guards fail closed | Guards | Accepted |
| D-18 | 11-04 | Guards run in sequence | Guards | Accepted |
| D-19 | 11-04 | A2A `message/send`, verdict as one data part | Communication | Accepted |
| D-20 | 11-04 | A2A calls: 3 s timeout, one retry | Communication | Accepted |
| D-21 | 11-04 | Turn budgets enforced in ADK callbacks | Pipeline | Accepted |
| D-22 | 11-04 | Conversation sessions in memory, one API machine | State | Accepted |
| D-23 | 11-04 | Run logs are `turn_log` rows, exported to `runs/` by the eval job | State | Accepted |
| D-24 | 11-04 | Personal data masked in spans before export | State | Accepted |
| D-25 | 11-04 | Memory holds preferences, not order facts | State | Accepted |
| D-26 | 11-05 | `/health` is readiness; the platform check is liveness | Operations | Accepted |
| D-27 | 11-10 | Ownership in SQL with the email from a signed login token, plus a result check | Security | Accepted |
| D-28 | 11-14 | A failed memory save does not withhold a masked reply | State | Accepted |

---

## 2. Entries

### Models

#### D-01 · Every model is Claude · 2026-11-03 · Accepted
- **Context.** The original specification used Gemini. Using one provider means one key, one SDK, one bill.
- **Options.** (a) Gemini, as in the original specification · (b) Claude for every part · (c) a mix.
- **Decision.** (b). Called through Google ADK's Anthropic model class; traced with
  `openinference-instrumentation-anthropic`.
- **Consequences.** + one key and one price sheet; no Google key needed. − ADK's examples are
  Gemini-first, so structured output on Claude must be verified (SPEC LLM-6).
- **Detail.** SPEC §2a.

#### D-02 · Guards on Haiku 5.5, agent on Sonnet 5.5 · 2026-11-03 · Superseded by D-03
- **Decision.** Judge and Guardrail on `claude-haiku-5-5`; support agent on `claude-sonnet-5-5`.

#### D-03 · Guards on Sonnet 5.5 · 2026-11-04 · Superseded by D-04
- **Context.** Concern that a small model misses disguised attacks.
- **Decision.** All guards on `claude-sonnet-5-5`.
- **Why superseded.** Each passing turn makes two guard calls before the agent. At Sonnet's price
  and latency, that cost falls on every turn, before any evidence that Haiku is too weak.

#### D-04 · Guards on Haiku 5.5, Sonnet as measured fallback · 2026-11-05 · Accepted
- **Decision.** Guards on `claude-haiku-5-5`, agent on `claude-sonnet-5-5`. If the eval misses the
  attack, legitimate or off-topic targets, re-run with Sonnet guards and keep the configuration that
  meets both the quality and the latency targets. Report both.
- **Consequences.** + guard calls ≈ 1/20 of the Sonnet price; blocked turns stay fast. − guard
  quality leans on the prompt, its examples and the pattern layer (D-16).
- **Detail.** DESIGN §5.6 · SPEC LLM-1…LLM-4.

### Hosting

#### D-05 · Database on Supabase Postgres · 2026-11-04 · Accepted
- **Options.** (a) Postgres on a workstation · (b) Supabase (managed, free tier, connection pooler).
- **Decision.** (b), region `us-east-1`.
- **Consequences.** + nothing to install, reachable from Fly. − the free project pauses after a
  week unused (`./run.sh status` reports it); synthetic customer data held by a third party.
- **Detail.** DESIGN §5.4 · SPEC §10.

#### D-06 · Traces on Phoenix Cloud · 2026-11-04 · Accepted
- **Options.** (a) Phoenix as a local process · (b) Phoenix Cloud.
- **Decision.** (b), project `customer-support`.
- **Consequences.** + traces outlive every process and restart (SPEC N-10). − traces leave our
  boundary, which requires D-24.
- **Detail.** SPEC §6 · DESIGN §3.1 hop 10.

#### D-07 · Backend services on Fly.io, region `iad` · 2026-11-04 · Accepted
- **Context.** The original specification runs every component on one local machine. The product is
  assessed through its report, documents, traces and a demonstration, so a shareable URL is worth more.
- **Options.** (a) everything local · (b) Fly.io machines.
- **Decision.** (b): `cs-api-shr` public; `cs-judge-shr`, `cs-masker-shr` and `cs-toolbox-shr`
  private, reached over Fly's `.internal` network. Same region as the database.
- **Consequences.** + shareable demo, no local installs, no app secrets on a workstation. − about
  $10–15 a month while running; deployment problems on top of application problems.
- **Detail.** DESIGN §1.1, §5.4.

#### D-08 · Frontend on Vercel, one origin via rewrite · 2026-11-05 · Accepted
- **Options.** (a) FastAPI serves the page · (b) static frontend on Vercel, `/api/*` rewritten to Fly.
- **Decision.** (b), the standard production layout.
- **Consequences.** + CDN, independent deploys, no CORS, first-party cookie. − two hosts, one extra
  hop, and the rewrite must pass the NDJSON stream unbuffered. **To verify at first deploy**;
  fallback: direct calls to Fly with a CORS allow-list and a bearer token.
- **Detail.** DESIGN §1.4, §5.5 · SPEC W-1, W-7.

### Front ends

#### D-09 · CLI is a thin client of `POST /api/chat`, run on Fly · 2026-11-04 · Accepted
- **Options.** (a) CLI imports the pipeline and runs it in-process · (b) CLI calls the same HTTP
  route as the web page.
- **Decision.** (b). Opened with `fly ssh console` on the API machine, calling `127.0.0.1:8000`.
- **Consequences.** + the CLI and web streams are the same bytes, so `T-EVENT-ORDER` holds by
  construction; the CLI passes the same gate (D-13). − the CLI needs the API service running.
- **Detail.** DESIGN §1.3 · SPEC C-0.

### Security

#### D-10 · Secrets only in Fly secrets · 2026-11-04 · Accepted
- **Decision.** Every key and credential lives in Fly secrets, scoped per service. None in the
  repository, on a workstation or in the frontend. Reset and eval run as one-off Fly Machines.
- **Consequences.** + a stolen laptop or a read of the frontend code leaks nothing. − local
  development needs its own git-ignored `.env`.
- **Detail.** DESIGN §2.2.

#### D-11 · Ownership in SQL with a bound email, plus a result check · 2026-11-04 · Superseded by D-27
- **Options.** (a) prompt instruction only · (b) SQL filter with the email bound from the login ·
  (c) (b) plus an after-tool check of every returned row.
- **Decision.** (c).
- **Consequences.** + two independent controls; the model can neither see nor set the email.
  − the second check should never fire; if it does, the turn errors visibly.
- **Detail.** DESIGN §2.1 · SPEC M-4, M-5, N-1.

#### D-12 · Two least-privilege database roles · 2026-11-04 · Accepted
- **Decision.** `cs_tools` (Toolbox): `SELECT` orders, `INSERT` actions, no `UPDATE`/`DELETE`
  anywhere. `cs_api` (API service): read `users`, write and read `turn_log`. Admin only for the
  operations jobs.
- **Consequences.** + the database itself guarantees no tool can change an order. − more roles to
  create and test at stage 1.
- **Detail.** DESIGN §2.2 · SPEC M-10.

#### D-13 · Public-site gate: access key, rate limit, spend cap · 2026-11-04 · Accepted
- **Context.** The site is public and every turn costs real money; demo passwords are plain seed data.
- **Decision.** A site access key (cookie), a per-login rate limit, and a daily spend cap summed
  from `turn_log`, all checked before any model call.
- **Consequences.** + a found link can't run up a bill. − one more route and three error codes.
- **Detail.** DESIGN §2.4 · SPEC W-6 · contract §4.

#### D-14 · Identity only from a signed cookie · 2026-11-05 · Accepted
- **Context.** The original specification's contract sent `user_id` in the chat and logout bodies.
- **Decision.** No route accepts a user id in its body. The customer comes only from the signed
  `cs_session` cookie.
- **Consequences.** + a body field can name anyone; a signed cookie can't be forged. − a client
  can't impersonate a user for testing; the eval logs in as each test customer.
- **Detail.** contract §4.1, §7.

#### D-27 · Ownership in SQL with the email from a signed login token, plus a result check · 2026-11-10 · Accepted
- **Context.** D-11 binds the email in the application (`toolbox-core` `bound_params`). The model
  can't set it, but the application can: a bug in session handling would send another
  customer's email, and the Toolbox would accept it.
- **Options.** (a) D-11 unchanged: the application binds the email · (b) customers log in with
  Supabase Auth, which signs a token carrying the email; the Toolbox verifies the token
  (`authServices`, type `generic`) and fills the email parameter from its `email` claim.
- **Decision.** (b). The after-tool result check from D-11 stays as the second control.
- **Evidence (spike, 2026-11-10, Toolbox 1.15.0).** No token, an email in the request body, a
  self-signed forged token and a tampered token were all refused with `401` before any SQL ran.
  A real Supabase login returned order 3 and an empty result for order 5. The tool schema
  offered to the model contains no email parameter.
- **Consequences.** + the email can't be chosen by the model or by the application; only a valid
  Supabase signature produces it. − one more dependency on the login path (Supabase Auth) ·
  tokens expire after one hour, so sessions refresh them (`support/auth.py`) · `reset` must
  also recreate the Supabase Auth accounts (`db/auth_users.sql`) · the result check needs
  `customer_email` in the rows the tools return; built with the pipeline (stage 4).
- **Detail.** DESIGN §2.1 · SPEC M-5 · `mcp_toolbox/tools.yaml`.

### Guards

#### D-15 · Masker is regex code, no model · 2026-11-04 · Accepted
- **Options.** (a) regex rules · (b) a model that finds personal data.
- **Decision.** (a).
- **Consequences.** + deterministic, fast, free; changes only what it exists to change (N-8).
  − misses names and street addresses (recorded in DESIGN §4.3).
- **Detail.** SPEC K-1, K-2.

#### D-16 · Patterns block alone only for unambiguous attacks · 2026-11-04 · Accepted · **Confidence: low**
- **Options.** (a) every check by the model · (b) a broad pattern list · (c) patterns only for
  unambiguous attacks, the rest to the model.
- **Decision.** (c).
- **Consequences.** + "drop off", "select a faster delivery" and "I'd like" are not blocked by a
  pattern. − other attacks always cost a model call. The boundary is unproven until the legitimate
  set runs.
- **Detail.** DESIGN §5.1 · SPEC J-3.

#### D-17 · Guards fail closed · 2026-11-04 · Accepted
- **Decision.** A guard that is slow, unreachable, refuses or returns an unreadable answer ends
  the turn with an `error` event.
- **Consequences.** + breaking a guard is never a way through. − a legitimate customer sometimes
  sees "try again", counted against `T-ERR`.
- **Detail.** DESIGN §5.2 · SPEC P-4, N-4 · contract §5.3.

#### D-18 · Guards run in sequence · 2026-11-04 · Accepted
- **Options.** (a) Judge and Guardrail in parallel · (b) in sequence.
- **Decision.** (b).
- **Consequences.** + the Guardrail never runs on an attack the Judge blocks (cheaper; scenario C).
  − a passing turn waits for roughly one extra model call.
- **Detail.** DESIGN §5.3.

### Communication

#### D-19 · A2A `message/send`, verdict as one data part · 2026-11-04 · Accepted
- **Options.** `message/send` or `message/stream`; verdict as text or as a data part.
- **Decision.** `message/send`, and exactly one data part validated by Pydantic.
- **Consequences.** + a verdict is small, so streaming adds nothing; a data part leaves no room to
  guess. − none significant.
- **Detail.** DESIGN §3.2 · contract §5.

#### D-20 · A2A calls: 3 s timeout, one retry · 2026-11-04 · Accepted
- **Decision.** Each guard call times out after 3 s and is retried once; then an `error` event.
- **Consequences.** + a brief network fault doesn't block a customer; an outage stops the turn.
  − a slow turn can wait up to about 6 s on one guard.
- **Detail.** DESIGN §3.3.

### Pipeline

#### D-21 · Turn budgets enforced in ADK callbacks · 2026-11-04 · Accepted
- **Decision.** `before_tool_callback` counts tool calls, `after_model_callback` adds up tokens, a
  timer bounds wall time. Any limit ends the turn with `terminated: "cap"`.
- **Consequences.** + limits live in code, not in the prompt. − callbacks must be tested against
  ADK's real behaviour.
- **Detail.** DESIGN §2.3 · SPEC P-6.

### State

#### D-22 · Conversation sessions in memory, one API machine · 2026-11-04 · Accepted
- **Options.** (a) ADK in-memory sessions · (b) a database-backed session store.
- **Decision.** (a), so the API service runs on exactly one machine.
- **Consequences.** + nothing extra to run. − a restart loses open conversations (login survives:
  the cookie is signed); no horizontal scaling.
- **Detail.** DESIGN §4.1, §4.2.

#### D-23 · Run logs are `turn_log` rows, exported to `runs/` · 2026-11-04 (confirmed 11-06) · Accepted
- **Context.** Trajectory checks read `runs/<turn_id>.json`, but a Fly machine's disk is wiped on
  every redeploy.
- **Decision.** Each turn writes a `turn_log` row in Supabase before its last event. The eval job
  exports its run's rows to `runs/`, and one deliberately failed turn to `runs/failing/`.
- **Consequences.** + nothing is lost on redeploy; the spend cap reads the same table. − an export
  step in the eval job.
- **Detail.** DESIGN §4.1 · SPEC P-5, EV-3 · contract §6.

#### D-24 · Personal data masked in spans before export · 2026-11-04 · Accepted
- **Decision.** A span processor in each service applies the Masker's rules to span attributes;
  `user.id` is the customer id, not the email.
- **Consequences.** + emails, phones and cards don't leave in traces. − names and street addresses
  in tool results still can (synthetic data only; recorded limitation).
- **Detail.** DESIGN §4.3 · SPEC O-6.

#### D-25 · Memory holds preferences, not order facts · 2026-11-04 · Accepted
- **Decision.** Memory is for standing preferences; order facts always come from a tool in the
  same turn. Only the customer's masked message is saved, never the reply.
- **Consequences.** + a stale memory can't contradict the database. − none significant; the order
  set checks every answer is tool-backed.
- **Detail.** DESIGN §4.4 · SPEC MEM-3, MEM-4.

#### D-28 · A failed memory save does not withhold a masked reply · 2026-11-14 · Accepted
- **Context.** `save` runs after the Masker, when the reply is final and safe to show. Every other
  step fails closed (D-17), but a lost memory write does not make the reply unsafe or wrong.
- **Decision.** If Mem0 can't store the customer's message, the `save` step reports
  `status: "failed"` with the reason, the span is marked as an error, and the turn ends with the
  normal `final`. `failed` is allowed for `save` only (contract rule 7). Recall still fails
  closed (`error` at `recall`, EVALS D05).
- **Consequences.** + the customer gets a correct, masked answer during a Mem0 outage. − the
  preference in that message is not remembered; the failure is visible in the stream, the run
  log and the trace, so it can't go unnoticed.
- **Detail.** contract §2, §3 rule 7 · SPEC MEM-4.

### Operations

#### D-26 · `/health` is readiness; the platform check is liveness · 2026-11-05 · Accepted
- **Context.** A platform health check pointed at a dependency-readiness endpoint removes the
  service from traffic whenever any dependency is down, taking the whole site offline.
- **Decision.** `/health` reports every dependency (`503 degraded` if one fails). Fly's own check
  uses a separate liveness endpoint.
- **Consequences.** + a down dependency is reported, not turned into a full outage. − two
  endpoints to keep distinct.
- **Detail.** contract §4.4.

---

## 3. Open

| Question | Decided when | Default if not revisited |
|---|---|---|
| Frontend framework | Web UI stage | Static files, the simplest that renders the stream |
| Does the Vercel rewrite pass the stream unbuffered? | First deploy | Fallback in D-08 |
| Change `T-MEM-MINSCORE`? | After the memory set runs | Keep the given value (DESIGN §5.7) |
| Haiku guards good enough? | After the first full eval | Haiku; Sonnet if targets fail (D-04) |
| Leave very old memories out of recall? | Later | Not filtered (SPEC §16) |
