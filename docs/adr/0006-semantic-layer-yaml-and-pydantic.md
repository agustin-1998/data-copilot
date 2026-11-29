# 0006. Semantic layer format: YAML validated with Pydantic

- **Status:** Accepted
- **Date:** 2026-11-29

> I chose a YAML file validated by Pydantic models at startup, because the business definitions stay readable and reviewable in pull requests, separate from code, and a broken file stops the app before any question reaches the model; what I pay is writing and maintaining the Pydantic models that check it; if the project needs metrics shared with other tools, I move to an industry format such as the dbt Semantic Layer.

## Context

The agent must build SQL from business definitions (what a "sale" or an "active customer" is), not by guessing from the raw schema. Olist has traps a model cannot know: a new `customer_id` per order, several order statuses, three different amounts for "sales". The definitions are decisions of the owner, they change over time, and the model reads them on every question, so a mistake in them must be caught before the agent runs.

## Options considered

1. **A YAML file validated with Pydantic.** Readable data, separate from code; Pydantic checks it when it loads.
2. **Pure Python:** Pydantic objects declared in a module. Editor autocompletion and no parsing, but data and code are mixed and it is harder to read for someone who does not program.
3. **An industry tool** (dbt Semantic Layer, Cube). The standard in data teams, but a whole new tool to learn in a three-week project.

## Decision

A YAML file, `backend/src/data_copilot/core/semantic_layer.yaml`, read with `yaml.safe_load` and validated by Pydantic models in `backend/src/data_copilot/core/semantic.py` when the app starts. The file has:

- `reference_date`: the dataset's "today" (the data ends in 2018).
- `tables`: each with a description and its columns; each column has a name, a description and a `personal` flag. Personal columns are marked, not removed, so the file documents the whole schema.
- `relationships`: each a `column` and the column it `references`, both written as `table.column`.
- `metrics`: name, description, SQL `expression`, `filters`, `time_column` and allowed `dimensions`. Columns are always written as `table.column`.

Loading fails when a reference points to a table or column that does not exist, when a metric uses a personal column, or when names repeat.

## Trade-off

- The Pydantic models are code to write and maintain, and they must evolve with the file's format.
- `expression` and `filters` are free SQL. The loader only checks them by looking for `table.column` names, so it does not catch every mistake inside them; the SQL validator and the evals catch the rest.
- Revisit if the metrics need to be shared with BI tools or other teams: an industry format would then be worth the learning cost.

## Consequences

- The app cannot start with a broken semantic layer: it fails fast.
- Business definitions change through pull requests, like code, so every change is reviewed and versioned.
- The text given to the model is built from this file without the personal columns ([ADR 0005](0005-hide-personal-data-with-column-grants.md)).
- How the model uses the metrics (writing SQL from them, or only choosing a metric that code turns into SQL) is decided with the LangGraph graph.
