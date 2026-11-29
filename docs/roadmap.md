# Roadmap

An approximate day-by-day plan. Dates move when a piece takes longer; the order of priorities does not. If something slips, the cache or the feature flag moves first, never the agent, SQL validation or the evals.

## Key dates

- **Friday, December 11:** working demo, published online.
- **Friday, December 18:** project finished: README with real numbers, demo video and LinkedIn post.

## Week 0 (November 27 to 29): foundation

Done ahead of plan: repository and working agreement, PostgreSQL with owner and reader roles, backend skeleton with Alembic, CI with a protected `main`, and the Olist dataset with a reproducible seed. ADRs 0001 to 0004.

## Week 1 (November 30 to December 4): the agent

| Day | Work |
|---|---|
| Mon 30 | ADR 0005: hiding personal data (column grants) and the reader grants issue |
| Tue 1 | ADR 0006: semantic layer format. **Core:** the semantic layer ("sale", "active customer", "region") |
| Wed 2 | ADR 0007: SQL validation. **Core:** the validator (SELECT only, allow-list, LIMIT), tests written first |
| Thu 3 | ADR 0008: free-tier model provider and fallback. **Core:** the LangGraph graph (generate, validate, execute, answer) with timeout, retry and fallback model |
| Fri 4 | **Core:** first evals in LangSmith. Weekly mini challenge and first LinkedIn draft |

## Week 2 (December 7 to 11): the product

| Day | Work |
|---|---|
| Mon 7 | **Core:** the FastAPI endpoint under `/v1`, with streaming |
| Tue 8 | Human approval for expensive queries; indexes and `EXPLAIN` |
| Wed 9 | Next.js frontend: chat, results table, chart and SQL panel |
| Thu 10 | Approval in the UI, cache for repeated questions, Vitest and Playwright tests |
| Fri 11 | Deployment (ADR; AWS is part of the practice stack): **demo online**. Mini challenge and LinkedIn draft |

## Week 3 (December 14 to 18): production and launch

| Day | Work |
|---|---|
| Mon 14 | MCP server, tested from Claude Code |
| Tue 15 | Feature flag to turn the agent off, and rollback |
| Wed 16 | Metrics dashboard: p95 latency, errors, tokens, cost per question, % of rejected SQL |
| Thu 17 | A real expand-and-contract migration; README with real numbers |
| Fri 18 | Demo video and the final LinkedIn post |
