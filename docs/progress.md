# Progress

## Current state

- Week 1's core is on `main`: personal columns closed to the reader, the semantic layer, the sqlglot validator, the read-only executor, the LangGraph agent and the Groq/Gemini client with retry and fallback. 198 tests green.
- Behind: the 50 eval questions (planned for week 1) and the smoke test with a real Groq key.
- Next (week 2, Dec 7 to Dec 11): evals, the FastAPI endpoint with human approval, the Next.js UI, deployment and the published demo on Dec 11.

## Log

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
