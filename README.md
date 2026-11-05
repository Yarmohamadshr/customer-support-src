# Customer Support

A support desk for an online shop that answers from the shop's real database, remembers
each customer, and puts guards around the model so one customer can never see another
customer's orders. Every step it takes is visible live and leaves a trace afterwards.

**Status:** design documents in progress. No code yet.

## Documents

| # | Document | Path | Status |
|---|---|---|---|
| 1 | PRD: what and why | `docs/PRD.md` | draft, in review |
| 2 | SPEC: exact requirements | `docs/SPEC.md` | draft, in review |
| 3 | System design | `DESIGN.md` | to write |
| 4 | API contract | `docs/api-contract.md` + `contract/` | to write |
| 5 | User stories | `docs/user-stories.md` | to write |
| 6 | Decisions | `docs/decisions.md` | to write |
| 7 | Evals | `docs/EVALS.md` | to write |

## Planned stack

Python 3.12 · Google ADK with Claude (Sonnet 5.5 for the agent, Haiku 5.5 for the guards) · MCP Toolbox for Databases over Postgres (Supabase) ·
two A2A guard services (Security Judge, Data Masker) · Mem0 memory · Arize Phoenix tracing (Phoenix Cloud) ·
a web frontend on Vercel, a FastAPI backend on Fly.io, and a CLI.
