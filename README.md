# Customer Support

A support desk for an online shop that answers from the shop's real database, remembers
each customer, and puts guards around the model so one customer can never see another
customer's orders. Every step it takes is visible live and leaves a trace afterwards.

**Status:** backend stages 1–7 built (database, tools, agent, pipeline, tracing, Security Judge,
Guardrail). Data Masker, memory and the web frontend in progress.

## Repository layout

```
backend/            Python services (run every command from here)
  support/          agent, pipeline, CLI, login, tracing
  guards/           Sanitizer, Judge client, Guardrail
  judge/            Security Judge A2A service (:10002)
  contract/         Pydantic shapes of the API, events and run logs
  mcp_toolbox/      tools.yaml for MCP Toolbox for Databases
  db/               seed data and database roles
  eval/             test sets and measurement tools
  tests/            pytest suite
  masker/           Data Masker A2A service (:10003)
  run.sh            one entry point: reset · toolbox · judge · masker
frontend/           web frontend (Vercel)
deploy/             Dockerfiles and Fly configuration (build context = repository root)
docs/               PRD, SPEC, API contract, user stories, decisions, EVALS
DESIGN.md           system design
BUILD_LOG.md        what was built, stage by stage, with measurements
```

Python paths named in the documents (`support/…`, `mcp_toolbox/tools.yaml`) are relative to `backend/`.
Secrets live in one `.env` at the repository root (never committed).

## Running locally

```bash
cd backend
./run.sh toolbox                     # terminal 1: MCP Toolbox on :5050
./run.sh judge                       # terminal 2: Security Judge on :10002
set -a; . ../.env; set +a            # terminal 3
PYTHONPATH=. python -m support.cli --user alice.jones@example.com
PYTHONPATH=. python -m pytest -q     # tests
```

## Documents

| Document | Path |
|---|---|
| PRD: what and why | `docs/PRD.md` |
| SPEC: exact requirements | `docs/SPEC.md` |
| System design | `DESIGN.md` |
| API contract | `docs/api-contract.md` + `backend/contract/` |
| User stories | `docs/user-stories.md` |
| Decisions | `docs/decisions.md` |
| Evals | `docs/EVALS.md` |

## Stack

Python 3.12 · Google ADK with Claude (Sonnet 5.5 for the agent, Haiku 5.5 for the guards) · MCP Toolbox for Databases over Postgres (Supabase) ·
two A2A guard services (Security Judge, Data Masker) · Mem0 memory · Arize Phoenix tracing (Phoenix Cloud) ·
a web frontend on Vercel, a FastAPI backend on Fly.io, and a CLI.
