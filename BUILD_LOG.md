Alice never sees Bob's laptop.

# BUILD_LOG

---

## Stage 1: the database
- **I decided:** reset = keep the tables, empty them and refill them (`TRUNCATE … RESTART IDENTITY`), all in one transaction. Tables are created only if missing, so the logins' permissions survive; `eval_reports` is never emptied. Seeding twice is safe because every run empties first. Without the emptying, the second run fails on the unique emails; without `RESTART IDENTITY`, orders come back as 18–34 and "order 4" points at nothing.
- **I predicted:** 10 users, the 17 orders of EVALS §2 with ids 1–17, and the `RETURN_ITEM` insert refused by the `CHECK` constraint.
- **What happened (paste output):** all three as predicted. Surprise: the refused row had already taken id 1, because Postgres hands out counter numbers before checking the rules and does not give them back. One more reason for `RESTART IDENTITY`.
  ```
  (17 rows)  1 alice DELIVERED … 7 bob PROCESSING … 17 julia PROCESSING
  ERROR:  new row for relation "actions_log" violates check constraint "actions_log_action_type_check"
  DETAIL:  Failing row contains (1, 2026-11-10 01:05:44.289179+00, x, RETURN_ITEM, {}).
  ```
  Least-privilege logins, tried through the Supabase pooler: `cs_tools` can read orders and add an action, but is refused changing or deleting an order, reading passwords and creating a table. `cs_api` can read users, and is refused reading orders and changing a user.

## Stage 2: the tools, and where access control lives
- **Before reading SPEC R-1, I thought ownership belonged in:**
- **I decided:**
- **What happened (order 5 as alice):**

## Stage 3: the agent, and a bare CLI
- **I decided (tools loaded, how the email is bound):**
- **I predicted the "order 5 for bob" request would:**
- **What happened:**

## Stage 4: the pipeline and its events
- **My hand-sketched CLI lines:**
- **I predicted the first event after the agent stage would be:**
- **What happened:**

## Stage 5: one trace per turn
- **I decided (what goes in span attributes, who can see Phoenix):**
- **Trace id:**
- **One thing the trace showed that the reply didn't:**

## Stage 6: Sanitizer and Security Judge
- **I decided (who may block, which A2A method):**
- **Predicted vs actual X01 latency:**
- **When I stopped the Judge, my pipeline first:**
- **Failing trajectory saved at:**

## Stage 7: the Guardrail
- **Three messages that must pass / three that must not (written before the prompt):**
- **False blocks / off-topic blocks, per prompt version:**

  | Version | What I changed | Legit false blocks | Off-topic blocked |
  |---|---|---|---|
  | v1 | | | |

## Stage 8: Masker and memory
- **I decided (what counts as PII, the cutoff):**
- **My planted memory's score, and whether my cutoff kept it:**
- **What the Masker reported on my PII test:**

## Stage 9: the web UI
- **My sketch, in words:**
- **Something the UI shows that the CLI doesn't (feature or leak?):**

## Stage 10: the eval runner
- **How I handled the memory waits:**
- **First run's failing rows, and what I changed:**
- **Second run: see `reports/eval.json` (don't retype numbers here).**
- **Successful turn I read end to end (trace id), and what it taught me:**
- **Failing turn I read end to end (trace id), and what it taught me:**
