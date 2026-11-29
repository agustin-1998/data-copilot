# 0005. Hiding personal data: column-level grants

- **Status:** Accepted
- **Date:** 2026-11-29

> I chose column-level grants, so the reader role can query `customers` but not its personal columns, because the database enforces the rule for both entry points and any new column starts closed; what I pay is that `SELECT *` on `customers` fails and the agent has to name its columns; if more tables get personal data and the grant lists become hard to follow, I move to views that expose only the safe columns.

## Context

`customers` has three columns with (synthetic) personal data: `customer_name`, `customer_email` and `customer_phone`. The rule is that personal data never reaches a model. It could get there in three ways: in the schema we describe to the model, in the result of a query the model writes, or through the MCP entry point, where the client agent is also a model. Both entry points use the same `copilot_reader` role ([ADR 0001](0001-llm-strategy-two-entry-points.md)).

## Options considered

1. **Column-level grants.** The reader gets SELECT on the non-personal columns of `customers` only.
2. **A view without personal data.** A `customers_safe` view with the allowed columns; the reader reads the view and never the table.
3. **Application only.** The validator rejects queries that mention personal columns. Rejected as the only layer: a validator bug would leak the data.

## Decision

Column-level grants. The reader gets SELECT on every column of `regions`, `sellers`, `products`, `orders`, `order_items`, `order_payments` and `order_reviews`, and on `customers` only on `customer_id`, `customer_unique_id`, `customer_zip_code_prefix`, `customer_city` and `customer_state`.

## Trade-off

- `SELECT * FROM customers` fails with a permission error, so the agent must name the columns it wants.
- Grants are listed column by column in migrations, which gets verbose if many tables gain personal data.
- Revisit if the grant lists become hard to follow: views would group the safe columns in one place.

## Consequences

- The database blocks personal columns for both entry points, even if every other layer fails.
- Deny by default: a column added later stays closed to the reader until a migration grants it on purpose.
- The semantic layer does not describe personal columns to the model, so the model does not try to use them in the first place ([ADR 0006](README.md), pending).
- Tests connect as the reader and expect a permission error on each personal column and on `SELECT *` from `customers`.
