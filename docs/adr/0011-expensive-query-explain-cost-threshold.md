# 0011. Expensive queries: ask for approval when the EXPLAIN cost is above 100,000

- **Status:** Accepted
- **Date:** 2026-12-08

> I chose to call a query expensive when PostgreSQL's `EXPLAIN` estimates a total cost above 100,000, and to pause it for human approval, because the estimate comes before anything runs, takes milliseconds and separates our real questions from runaway queries by more than ten times; what I pay is an estimate that can be wrong when table statistics are stale and a threshold tuned by hand to this dataset; if the data grows or correct questions start to pause, I measure again and move the threshold, and if the cost stops tracking real work, I add rules on the syntax tree on top of it.

## Context

Generated SQL can pass the validator ([ADR 0007](0007-sql-validation-with-sqlglot.md)) and still be very expensive: a cross join or a self-join on a big table is a valid read-only `SELECT`. The 5-second statement timeout stops it, but only after it has used 5 seconds of database time, and the user gets an error instead of a choice. The rules say expensive queries pause for human approval; this record decides what "expensive" means. We measured with `EXPLAIN`, which returns the plan without running the query, as the agent's read-only role, on the SQL the validator returns:

| Query | EXPLAIN total cost | Real run |
| --- | --- | --- |
| `SELECT order_id, price FROM order_items` (`LIMIT 1000`) | 31 | instant |
| The 14 gold queries of the evals | 7,068 to 30,424 | 10 to 200 ms |
| `order_items` self-join on the seller | 335,012 | 1.1 s |
| `order_reviews` joined to `order_items` on 5-star reviews | 56,995,587 | cancelled by the 5 s timeout |
| `orders` cross join `order_items` | 98,848,869 | cancelled by the 5 s timeout |

## Options considered

1. **EXPLAIN total cost above a threshold:** read the estimated total cost of the top plan node and pause when it is above about 100,000.
2. **EXPLAIN estimated rows above a threshold:** easy to show to the user ("about 2 million rows"), but the top node counts the rows it returns, so a cross join with `LIMIT 1000` reports 1,000 rows.
3. **Static rules on the syntax tree:** pause on cross joins or more than N joins. Deterministic and needs no database, but it cannot see table sizes, so the self-join above looks harmless.
4. **Approve every query:** the simplest and the safest on paper, but the human ends up approving everything without reading it.

## Decision

Option 1. Before a query runs, the agent asks PostgreSQL for its plan with `EXPLAIN` (never `EXPLAIN ANALYZE`, which runs the query), as the same read-only role that will run it, on the SQL the validator approved. If the total cost of the top plan node is above 100,000, the query waits for a human to approve it; at 100,000 or below, it runs at once.

## Trade-off

- The cost is PostgreSQL's estimate in its own units, not time. It depends on table statistics: if they are stale, a heavy query can look cheap. With a `LIMIT`, the planner may also expect to stop early and price the query low, while the real run scans much further. The 5-second statement timeout stays behind the estimate for those cases.
- 100,000 is tuned to this dataset. It sits in the middle of the gap we measured: about three times the most expensive gold query and about three times below the cheapest heavy query.
- Revisit if the data grows (measure again and move the threshold), if correct questions pause often in the evals or the demo, or if a heavy query slips under the threshold. If the cost stops tracking real work, add static rules on top of it in a new ADR.

## Consequences

- The agent graph gets a step between `validate` and `run` that reads the `EXPLAIN` cost and pauses the graph for approval when it is above the threshold. The threshold is one named constant, next to the statement timeout.
- A paused question is a new outcome for the web app and the evals. Approval is never automatic, not in tests and not in demos.
