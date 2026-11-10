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
- **Before reading SPEC R-1, I thought ownership belonged in:** the SQL. I chose it while writing the design (decision D-11), before any code: a prompt telling the model "only show the customer's own orders" is a request, not a control.
- **I decided:** ownership in the SQL (`WHERE order_id = $1 AND customer_email = $2`), with the email bound from the login so the model never fills it (M-4, M-5), plus a check of every returned row in stage 3. `action-log` writes only when the order is on the caller's account (M-8). The Toolbox logs in as `cs_tools`, which cannot update or delete anything, so even a wrong tool can't change an order.
- **What happened (order 5 as alice):** an empty result, exactly like an order that doesn't exist. The answer is JSON written as a string inside JSON, to unwrap in stage 4.
  ```
  --- order 3 as alice
  {"result":"[{\"order_id\":3,\"status\":\"SHIPPED\",\"items\":[{\"product\":\"Mechanical Keyboard\",\"quantity\":1}],\"order_date\":\"2026-11-05T20:20:00.216328-05:00\",\"total_amount\":120.00}]"}
  --- order 5 as alice
  {"result":"[]"}
  ```
  Surprises: on macOS port 5000 belongs to AirPlay Receiver, so the Toolbox runs on 5050 locally (5000 on Fly). Errors don't come back as HTTP errors but inside `result` (`{"error": …}`), so stage 4 must look for them. Alice cancelling Bob's order 7 through `action-log` was refused and wrote no row.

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
