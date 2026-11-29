# Progress

## Current state

- Foundation is on `main`: PostgreSQL with owner and reader roles, backend skeleton with Alembic, CI on every pull request (with `main` protected), and the Olist dataset loaded by a reproducible seed.
- Next (week 1, from Nov 30): ADR on hiding personal data from the model plus the reader grants issue, then the semantic layer format (first core issue) and SQL validation (core, tests first).

## Log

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
