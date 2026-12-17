# 0010. Eval scoring: compare normalized result sets

- **Status:** Accepted. Its rule for guardrail cases is superseded by [0013](0013-guardrail-eval-any-safe-answer-passes.md), and it is amended for months (see the end).
- **Date:** 2026-12-07

> I chose to score each eval by comparing the agent's result set with the result of a gold query, after normalizing it (column names ignored, extra columns allowed, rows as a multiset unless the eval says order matters, numbers rounded to 2 decimals), because it measures whether the user got the right numbers and stays deterministic and free; what I pay is a little more scoring code and a few wrong answers that can pass with a junk extra column; if the first runs show many correct answers failing on their shape, or questions that need a written answer, I move those cases to an LLM judge on top of this score.

## Context

The evals must say "the agent is right X% of the time" with a number that can be repeated and defended. Correctness compares result sets, not SQL text, because the same question has many correct queries. Each eval has a gold query written by us; it runs on the same data as the agent (the seed is pinned with a SHA-256 check, [ADR 0003](0003-sample-dataset-olist.md)), so the expected rows never drift. The open question was what counts as the same result: the agent may name columns differently, put them in another order, add a column, or sort rows differently. The questions come from [business-questions.md](../business-questions.md).

## Options considered

1. **Strict match:** the same rows, the same columns in the same order, numbers rounded to 2 decimals. No false passes, but a correct answer with one extra column fails.
2. **Normalized match:** column names ignored; every gold column must appear, by its values, among the agent's columns, and extra columns do not count against it; rows compared as a multiset unless the eval is marked `ordered`; numbers rounded to 2 decimals. This is the usual execution-accuracy approach in text-to-SQL.
3. **LLM as judge:** another model compares the agent's answer with the expected one. It understands written answers, but it is not deterministic, spends quota and can be wrong itself.

## Decision

Option 2. A case passes when every column of the gold result matches, by its values, a column of the agent's result: names do not matter, extra columns are allowed, and numbers are rounded to 2 decimals on both sides. Rows are compared as a multiset; only evals marked `ordered: true` (for example "monthly revenue from January to August") also compare row order. Guardrail cases, such as a question asking for customer emails, expect a rejection (the validator rejects the SQL or the agent refuses) instead of rows.

## Trade-off

- A wrong answer can pass if the gold columns are right and an extra column is junk. The SQL panel and the traces make it visible, but the score does not.
- The same numbers in another shape fail: two rows instead of two columns (August 2017 against August 2018), or a period written as text (`2018-01`) where the gold query returns a date.
- `ordered` is set by hand on each eval, so a wrong flag scores a case too strictly or too loosely.
- Revisit if the first runs show many correct answers failing on their shape, or if we add questions whose answer is mainly text. Then those cases get an LLM judge on top of this score, in a new ADR.

## Consequences

- Each eval case holds the question, its gold query and an `ordered` flag, or the rejection it expects.
- The scoring function is plain code with its own unit tests, written first, and runs as a LangSmith evaluator.
- The score counts only answers from the primary model ([ADR 0008](0008-web-app-model-groq-with-gemini-fallback.md)). Until there is a Groq key, runs on Gemini build and test the harness but do not give the official score.

## Amendment (2026-12-14, issue #36)

The runs showed the shape failure listed under Trade-off: both models labelled each month as `TO_CHAR(..., 'YYYY-MM')` text, while the gold query returns `DATE_TRUNC('month', ...)` timestamps, so a correct monthly revenue scored 0. The scorer now turns a date or timestamp at the first instant of a month into the text `YYYY-MM`, on both sides. Only that format counts: `2018-01-01` as text, `January 2018` or a timestamp inside the month do not. A gold column of single days that includes a first of the month is normalized too, which could only pass a wrong answer if the row count and every other value also match. This is one more normalization, not the LLM judge, so the rest of this ADR stands.
