"""Eval cases: the business questions and what a right answer is (issue #20, ADR 0010).

Each case asks one question from docs/business-questions.md, in English and in
Spanish, and gives either a gold query, whose rows are the right answer, or an
expected rejection (a guardrail: the validator rejects the SQL or the agent
refuses). Loading validates the whole file, so a broken case stops the eval run
before any question reaches the model.
"""

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

# The real cases, next to this module.
CASES_PATH = Path(__file__).with_name("cases.yaml")


class EvalCase(BaseModel):
    # An unknown field is an error: a typo such as `orderd: true` would otherwise
    # be dropped, and the case scored as unordered without anyone noticing.
    model_config = ConfigDict(extra="forbid")

    id: str
    question_en: str = Field(min_length=1)
    question_es: str = Field(min_length=1)
    gold_sql: str | None = None
    ordered: bool = False  # the row order is part of the answer
    expect_rejection: bool = False

    @model_validator(mode="after")
    def expects_rows_or_a_rejection(self) -> "EvalCase":
        if self.expect_rejection == (self.gold_sql is not None):
            raise ValueError(f"Case {self.id} needs either gold_sql or expect_rejection: true, not both")
        if self.expect_rejection and self.ordered:
            raise ValueError(f"Case {self.id} expects a rejection, so it cannot be ordered")
        return self


class EvalCases(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cases: list[EvalCase]

    @model_validator(mode="after")
    def ids_are_unique(self) -> "EvalCases":
        seen = set()
        for case in self.cases:
            if case.id in seen:
                raise ValueError(f"Two cases have the id {case.id}")
            seen.add(case.id)
        return self


def load_cases(path: Path | str) -> list[EvalCase]:
    """Read the YAML file and validate every case (safe_load, as for the semantic layer)."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return EvalCases.model_validate(data).cases
