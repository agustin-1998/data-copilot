# 0007. SQL validation: parse the query with sqlglot and check the tree

- **Status:** Accepted
- **Date:** 2026-11-29

> I chose to parse the generated SQL with sqlglot and check its syntax tree against an allow-list, because a tree check sees every statement, table and column however the text is written, with the database permissions still behind it as the last guarantee; what I pay is a new dependency and a parser that may reject valid PostgreSQL syntax it does not understand; if it rejects too many valid queries or disagrees with PostgreSQL, I move to PostgreSQL's own parser through pglast.

## Context

The model writes SQL, and generated SQL is untrusted input: it must be validated before it runs, on both entry points ([ADR 0001](0001-llm-strategy-two-entry-points.md)). The rules are SELECT only, only the tables of the semantic layer, and always a LIMIT. The database already blocks writes and personal columns ([ADR 0005](0005-hide-personal-data-with-column-grants.md)), but its errors arrive late, in the middle of a user's question. The semantic layer loader showed the limit of checking text: a personal column written without its table prefix slipped through ([ADR 0006](0006-semantic-layer-yaml-and-pydantic.md)).

## Options considered

1. **Text rules (regex):** the query must start with `SELECT`, words like `DROP` are forbidden, table names are searched in the text and a `LIMIT` is appended. No dependency, but it is a deny-list: `SELECT 1; DROP TABLE orders` starts with SELECT, and comments or strings fool the search.
2. **A SQL parser (sqlglot):** the query becomes a syntax tree (AST), and the checks run on the tree. An allow-list over what the query really contains.
3. **The database only:** no validator in the app; the read-only role, the column grants and a wrapping `SELECT * FROM (...) LIMIT n`. Almost free, but no clear rejection for the agent to correct itself, and no data for the "% of rejected SQL" metric.

## Decision

Before a query runs, sqlglot parses it with the PostgreSQL dialect, and the validator checks the tree:

- Exactly one statement, and it reads: no node that writes or changes the schema anywhere in the tree.
- Every table is in the semantic layer.
- Every column is resolved to its table, and personal columns are rejected, even without the table prefix. `SELECT *` is rejected, because a star can bring personal columns without naming them.
- Every function is on an allow-list (aggregates, date, math, text and conditionals); any other, such as `pg_sleep`, is rejected.
- A LIMIT is always there: added when missing, lowered to 1000 rows when higher, by rewriting the tree.
- SQL that sqlglot cannot parse is rejected: the validator fails closed.

The database layers stay as they are: the read-only role and the column grants are the last guarantee.

## Trade-off

- A new dependency, and a new concept to own: the syntax tree.
- sqlglot is not PostgreSQL. It may reject valid syntax it does not know (a false positive the agent has to retry), and in rare cases it may read a query differently from PostgreSQL. That is why the database permissions stay behind it.
- Revisit if the evals show many valid queries rejected, or if sqlglot and PostgreSQL disagree on a query: pglast uses PostgreSQL's own parser.

## Consequences

- The validator lives in `backend/src/data_copilot/core/`, so the MCP server and the web app run the same checks.
- A rejected query comes back with a reason the agent can use to rewrite it, and every rejection can be counted for the "% of rejected SQL" metric.
- The validator reads the allowed tables and the personal columns from the semantic layer, so there is one list to maintain.
- Tests are written first: each rule gets queries that must pass and queries that must be rejected.
