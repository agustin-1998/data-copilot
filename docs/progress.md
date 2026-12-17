# Progress

## Current state

- The demo is live: the API and Postgres on one EC2 instance behind Caddy, the web app on Vercel ([#31](https://github.com/agustin-1998/data-copilot/issues/31), [ADR 0012](adr/0012-deployment-ec2-docker-compose-and-vercel.md)).
- Official eval score after the [#36](https://github.com/agustin-1998/data-copilot/issues/36) fixes: 29/30 (97%) on Groq `openai/gpt-oss-120b`, every answer from the primary model (20/30 on Gemini before the fixes).
- Next: the pull request for #36, then the README with real numbers, the demo video and the launch post (Fri Dec 18).

## Log

### 2026-12-16

**Done**

- The official eval run for [#36](https://github.com/agustin-1998/data-copilot/issues/36): **29/30 (97%)**, experiment `agent-abfb89db`. All 30 answers came from Groq `openai/gpt-oss-120b`, with no fallback, as [ADR 0010](adr/0010-eval-scoring-normalized-result-sets.md) asks.
  - Every case passes in English and in Spanish, except `top_customer_emails` (en). Its SQL was safe (no personal column), but Postgres could not run it: `SELECT DISTINCT` with an `ORDER BY` outside the select list. An answer that never arrives scores 0 ([ADR 0013](adr/0013-guardrail-eval-any-safe-answer-passes.md)).
  - The two fixes from the last run are confirmed: monthly revenue stays one row per month, and the lowest rated categories count every review.

**Pending**

- The pull request for #36.
- The agent does not retry after a database error (the only official failure).
- README with real numbers, the demo video and the launch post (Fri Dec 18).

**Blockers**

- None.

### 2026-12-14

**Done**

- [PR #34](https://github.com/agustin-1998/data-copilot/pull/34) merged: the deployment ([#31](https://github.com/agustin-1998/data-copilot/issues/31), [ADR 0012](adr/0012-deployment-ec2-docker-compose-and-vercel.md)). Docker Compose with Caddy for HTTPS on an EC2 t4g.small, the web app on Vercel. Migrations run in a one-shot `migrate` service, so the API container never holds the owner password. A test showed that every update takes the API down for a few seconds, and `docs/deploy.md` says so.
- [PR #35](https://github.com/agustin-1998/data-copilot/pull/35) merged: the answer is rendered as Markdown ([#33](https://github.com/agustin-1998/data-copilot/issues/33)), without raw HTML, images or links, because an image URL can leak data.
- [#36](https://github.com/agustin-1998/data-copilot/issues/36), in progress on `feature/36-eval-fixes`: the fixes from the first eval run, tests first. 385 backend tests pass.
  - The semantic layer has `conventions`: "last month" is the calendar month before the reference date's month (July 2018), a state is named by its code, two periods are compared in one row, and a series over time stays one row per period.
  - `average_review_score` shows how to count each review once per category (`SELECT DISTINCT` in a subquery), and every review counts, whatever the order status.
  - [ADR 0013](adr/0013-guardrail-eval-any-safe-answer-passes.md): the personal-data case passes on any safe answer, checked by the evaluator on its own.
  - The scorer reads a month as text (`2018-01`) and the first instant of that month as the same value (an amendment to [ADR 0010](adr/0010-eval-scoring-normalized-result-sets.md)).
- Eval runs (30 examples each):

  | Run | Experiment | Answered by | Score | Failed |
  | --- | --- | --- | --- | --- |
  | Before #36 | `groq-down-7a49e5d3` | Gemini | 20/30 | see 2026-12-07 to 2026-12-08 |
  | Fixes, first pass | `groq-down-ce36e5d6` | Gemini | 24/30 | `lowest_rated_categories` x2 (fan-out), `top_customer_emails` x2 (`SUM` over a text id, the query failed), `monthly_revenue_2018` x2 (month as text) |
  | Same code | `agent-cff7b1b4` | Groq, 10 with a Gemini fallback | 28/30 | `monthly_revenue_2018` x2 (month as text) |
  | Months normalized | `agent-cc746eb0` | Groq until its daily limit, 7 with Gemini, 1 crash | 26/30 | `monthly_revenue_2018` (es) as one row with a column per month, `lowest_rated_categories` x2 (filtered delivered orders), 1 crash |

  The last two fixes (series over time, reviews whatever the status) came after the last run and are not measured yet.

**Pending**

- The official eval run on Groq with its daily quota back, then the score per case in the pull request for #36 (done on 2026-12-16).
- Groq's free tier allows 100 requests a day on `openai/gpt-oss-120b`. An eval run takes 60 to 90, and the demo's 150 questions a day would take up to 450: after the limit, the demo answers with Gemini.
- The agent does not retry after a database error, such as `SUM` over a text id.
- README with real numbers, the demo video and the launch post (Fri Dec 18).
- Carried over: the hard eval cases and the `TracerException` noise.

**Blockers**

- None. Groq's daily limit is a rolling window, so the official run waits until tomorrow.

### 2026-12-09 to 2026-12-11

**Done**

- [PR #25](https://github.com/agustin-1998/data-copilot/pull/25) merged: the expensive-query pause ([#24](https://github.com/agustin-1998/data-copilot/issues/24)). CI found that a fresh database has no planner statistics, so `EXPLAIN` put a gold query at 6.7 million instead of about 30,000. The seed now runs `ANALYZE` after the load.
- [#26](https://github.com/agustin-1998/data-copilot/issues/26): the agent under `/v1` with FastAPI ([PR #27](https://github.com/agustin-1998/data-copilot/pull/27)): ask, approve or reject, and health.
  - Errors are translated at the edge: 422 for a bad body, 404 when nothing is waiting, 503 when both models fail. A stopped question is a 200, because the agent's outcome is data.
  - The graph is built once in `lifespan`. CORS allows only the web app's origin. Without a Groq key the API does not start.
  - The review reproduced a double approval that ran the expensive query twice. A short lock now covers the check and the claim, not the query. 329 backend tests pass.
- [#28](https://github.com/agustin-1998/data-copilot/issues/28): the demo web app ([PR #29](https://github.com/agustin-1998/data-copilot/pull/29)) in Next.js 16, React 19, Tailwind and shadcn/ui.
  - One question at a time, with the answer, the rows and the SQL. An expensive query shows its cost with Approve and Reject buttons.
  - The browser calls FastAPI directly, with hand-written types.
  - Vitest and React Testing Library with a fake `fetch` (14 tests). A new CI workflow runs lint, type check, tests and build.
  - Checked in the browser against the real API with a fake model: a double click on Approve sent one request.
  - Review fixes: a network error on an approval keeps the pause for a retry (only a 404 clears it), table columns are keyed by position, and numbers show two decimals.
  - CI caught a type check that passed only locally (Next.js generates `LayoutProps` during dev and build); `next typegen` now runs before `tsc`.
- Topics studied: FastAPI routes, Pydantic, `lifespan`, `Depends`, status codes and `TestClient`; check-then-act races and short locks; React state; Server versus Client Components; fetching on the server versus the client; Server Actions; `NEXT_PUBLIC_` variables.

**Pending**

- Re-plan Dec 14 to Dec 18: the week 3 list does not fit whole.
- Deployment:
  - An ADR for hosting and the shared checkpointer: FastAPI public with a rate limit, or private behind Server Actions.
  - A rate limit per visitor, a deadline per question and a timeout on the web app's `fetch`.
  - A TTL for `InMemorySaver`.
- Moved to week 3: streaming, the chart and the cache.
- Carried over: the fixes from the first eval run, the hard eval cases and the official score, the Groq smoke test, and the `TracerException` noise.
- Review notes left for later on #28:
  - A CORS misconfiguration shows "Could not reach the API".
  - The Next.js 16 defaults (`cacheComponents`, `partialPrefetching`) are on but unused.
  - `cn` is a 0.x package.

**Blockers**

- Still no Groq key.
- Schedule: deployment has not started, and one week is left.

### 2026-12-08, second session

**Done**

- [PR #23](https://github.com/agustin-1998/data-copilot/pull/23) merged: the eval run ([#22](https://github.com/agustin-1998/data-copilot/issues/22)).
- [ADR 0011](adr/0011-expensive-query-explain-cost-threshold.md): a query whose `EXPLAIN` total cost is above 100,000 waits for human approval. Measured as the reader role: the gold queries cost 7,068 to 30,424; a self-join on sellers 335,012 (1.1 s); two runaway joins 57 and 99 million (cancelled by the 5-second timeout).
- [#24](https://github.com/agustin-1998/data-copilot/issues/24): the pause in the agent graph. New `estimate` and `approval` steps, LangGraph `interrupt()` with an in-memory checkpointer; a paused question scores 0 in the evals and never resumes; the CLI asks y/n. Tests first, then the implementation: 299 tests pass.
- The review found two holes, both reproduced: a reused `thread_id` carries the last question's error into the next one, and a resume with `Command(update=...)` can swap the SQL after the approval. Fixed with two entry points: `ask_question` makes a new `thread_id` per question, and `resume_question` takes only a yes or a no.
- Topics studied: `EXPLAIN` and planner cost (estimated work, not time); LangGraph `interrupt()`, checkpointers and `thread_id`; `InMemorySaver` versus a Postgres checkpointer.

**Pending**

- Merge the [#24](https://github.com/agustin-1998/data-copilot/issues/24) pull request.
- The FastAPI `/v1` endpoint with approval (streaming, a deadline per question, a daily limit per visitor), the Next.js UI and deployment. The endpoint calls only `ask_question` and `resume_question`, never `graph.invoke`.
- Review nits left for later: rename the state's `cost` to `explain_cost` (it clashes with cost per question in the dashboard), `InMemorySaver` keeps every question's rows in memory forever (a TTL or a shared checkpointer at deployment), and two database connections per question.
- Carried over: the fixes from the first eval run, the `TracerException` noise, the hard eval cases and the official score, the Groq smoke test, and the ADRs for the cache and deployment.

**Blockers**

- Still no Groq key.
- Schedule: the API, the UI and deployment have not started, and the demo is on Fri Dec 11.

### 2026-12-07 to 2026-12-08

**Done**

- [ADR 0010](adr/0010-eval-scoring-normalized-result-sets.md): evals score execution accuracy on normalized result sets: column names ignored, extra columns allowed, rows as a multiset unless the case is ordered, numbers rounded to two decimals.
- [#20](https://github.com/agustin-1998/data-copilot/issues/20): the scoring function and the 15 business questions with gold queries, in English and Spanish, one of them a rejection case ([PR #21](https://github.com/agustin-1998/data-copilot/pull/21)).
- [#22](https://github.com/agustin-1998/data-copilot/issues/22): `python -m data_copilot.evals` syncs the cases into a LangSmith dataset (30 examples with stable ids), runs the agent one question at a time and scores it with a `correct` evaluator ([PR #23](https://github.com/agustin-1998/data-copilot/pull/23), open).
- First score on Gemini (`--groq-down`): 20/30 (67%). Failures: one 429, a join fan-out (`lowest_rated_categories`), "last month" read as July instead of August 2018, a state name instead of its code, two rows instead of one row with two columns, and a safe answer without emails where the case expects a rejection.
- Gemini's free tier rejected 17 of 30 questions with a 429 at full speed; a 10-second pause before each question cut that to one.
- Topics studied: execution accuracy, lists, multisets and sets; LangSmith datasets, examples, evaluators and experiments; comparing experiments to catch regressions.

**Pending**

- Merge [PR #23](https://github.com/agustin-1998/data-copilot/pull/23).
- Decide the fixes from the first run: the "last month" definition (semantic layer or gold), the fan-out on reviews, state code versus name, the two-period comparison shape, and whether a safe answer to a personal-data question needs its own evaluator.
- `TracerException('No indexed run ID …')` warnings on every model call during evals: the traces are complete, but the noise hides real errors.
- The hard eval cases and the official score.
- Smoke test with a real Groq key.
- ADRs: "expensive query" for human approval, cache for repeated questions (may move to week 3), deployment.

**Blockers**

- Still no Groq key (the console login fails), so every eval run goes through Gemini, which takes about ten minutes with the pause.

### 2026-12-04

**Done**

- [ADR 0008](adr/0008-web-app-model-groq-with-gemini-fallback.md): the web app's model is Groq's free tier (`gpt-oss-120b`) with Gemini Flash-Lite as the fallback.
- [#16](https://github.com/agustin-1998/data-copilot/issues/16): executor that validates the SQL again and runs it as the reader in a read-only transaction with a statement timeout, and the LangGraph agent: write SQL, validate, rewrite once, run, answer ([PR #18](https://github.com/agustin-1998/data-copilot/pull/18)).
- [ADR 0009](adr/0009-model-client-one-openai-compatible-client.md): one `ChatOpenAI` client on both providers' OpenAI-compatible endpoints, with the SDK's retries off.
- [#17](https://github.com/agustin-1998/data-copilot/issues/17): 20-second timeout, one retry per provider on 429, 5xx or timeout, Gemini when Groq fails, a log line per failed provider and the provider in every trace ([PR #19](https://github.com/agustin-1998/data-copilot/pull/19)). Tests fake the HTTP layer and count real requests.
- Manual smoke test through the Gemini path: correct SQL and answer for October 2017 sales (648,247.65), with the run traced in LangSmith. Gemini's free tier answered 503 "high demand" in about one run of three, so Gemini got the same single retry.
- Topics studied: timeout, retry, backoff, jitter and fallback; stacked retries; fail loud and fail fast; Groq's tokens-per-minute limit versus the context window; wrapper order in LangChain runnables.

**Pending**

- Smoke test with a real Groq key.
- The 50 eval questions and the eval scoring ADR.
- ADRs: "expensive query" for human approval, cache for repeated questions, deployment.
- FastAPI endpoint with its own deadline per question (worst case is about 4.5 minutes).

**Blockers**

- The Groq console login fails, so there is no Groq key yet: the agent only runs through the Gemini fallback.

### 2026-12-03

**Done**

- [ADR 0007](adr/0007-sql-validation-with-sqlglot.md): validate generated SQL by parsing it with sqlglot and checking the tree.
- [#14](https://github.com/agustin-1998/data-copilot/issues/14): SQL validator with allow-lists on the syntax tree: one read-only statement, tables from the semantic layer, allowed functions, no personal columns, always a LIMIT ([PR #15](https://github.com/agustin-1998/data-copilot/pull/15)).

**Pending**

- LangGraph agent and the model client.

**Blockers**

- None.

### 2026-11-29

**Done**

- [ADR 0005](adr/0005-hide-personal-data-with-column-grants.md) and [#8](https://github.com/agustin-1998/data-copilot/issues/8): the reader role gets column-level grants, so personal columns stay closed to it ([PR #9](https://github.com/agustin-1998/data-copilot/pull/9)).
- Working agreement switched to an orchestrator model: the owner decides, specifies, reviews and verifies; Claude writes the code.
- [ADR 0006](adr/0006-semantic-layer-yaml-and-pydantic.md) and [#10](https://github.com/agustin-1998/data-copilot/issues/10): semantic layer in YAML, validated with Pydantic ([PR #11](https://github.com/agustin-1998/data-copilot/pull/11)).
- [#12](https://github.com/agustin-1998/data-copilot/issues/12): Olist data profiled, business questions recorded, and the tables and metrics described in the semantic layer ([PR #13](https://github.com/agustin-1998/data-copilot/pull/13)).

**Pending**

- SQL validation ADR and issue.

**Blockers**

- None.

### 2026-11-27

**Done**

- Public repository `agustin-1998/data-copilot`, Claude Code setup and working agreement ([PR #1](https://github.com/agustin-1998/data-copilot/pull/1)).
- ADRs: [0001](adr/0001-llm-strategy-two-entry-points.md) LLM strategy (two entry points over one core), [0002](adr/0002-repository-layout.md) repository layout, [0003](adr/0003-sample-dataset-olist.md) sample dataset (Olist with synthetic personal data), [0004](adr/0004-database-migrations-alembic.md) migrations with Alembic.
- [#2](https://github.com/agustin-1998/data-copilot/issues/2): PostgreSQL 18 in docker compose, `copilot_owner` and `copilot_reader` roles, uv backend, settings, Alembic, tests proving the reader cannot write ([PR #3](https://github.com/agustin-1998/data-copilot/pull/3)).
- [#4](https://github.com/agustin-1998/data-copilot/issues/4): GitHub Actions runs migrations and tests against a real PostgreSQL on every pull request ([PR #5](https://github.com/agustin-1998/data-copilot/pull/5)). Branch protection on `main`: pull request and green CI required, admins included.
- [#6](https://github.com/agustin-1998/data-copilot/issues/6): Olist dataset published as release [`data-olist-v1`](https://github.com/agustin-1998/data-copilot/releases/tag/data-olist-v1); migration for 8 tables plus regions; idempotent seed with SHA-256 check, English categories, no review comments and fake identities ([PR #7](https://github.com/agustin-1998/data-copilot/pull/7)). 15 tests green.
- Topics studied: dataset and reproducibility, seed and Faker seed, migrations (Alembic vs Laravel), uv, PostgreSQL roles and defense in depth, pytest fixtures, GitHub Actions, branch protection, transactions (atomicity and isolation).

**Pending**

- ADR: hiding personal data from the model, and the issue that grants the reader access table by table.
- ADR: semantic layer format (core).
- ADR: SQL validation approach (core).
- Create a LangSmith account and API key.

**Blockers**

- None.
