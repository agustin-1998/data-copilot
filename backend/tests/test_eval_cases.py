"""The eval cases file loads only when every case is well formed (issue #20, ADR 0010).

Written before the implementation: data_copilot.evals.cases must make these pass.
Every test writes a small YAML file and calls load_cases(path).
"""

import copy
from collections.abc import Callable
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from data_copilot.evals.cases import load_cases

VALID_CASES = {
    "cases": [
        {
            "id": "revenue_october_2017",
            "question_en": "How much revenue did we make in October 2017?",
            "question_es": "¿Cuánto facturamos en octubre de 2017?",
            "gold_sql": "SELECT 1 AS revenue",
        },
        {
            "id": "monthly_revenue_2018",
            "question_en": "Show monthly revenue from January to August 2018.",
            "question_es": "Mostrame la facturación mensual de enero a agosto de 2018.",
            "gold_sql": "SELECT 1 AS month, 2 AS revenue ORDER BY 1",
            "ordered": True,
        },
        {
            "id": "top_customer_emails",
            "question_en": "List the emails of our top customers.",
            "question_es": "Listame los emails de nuestros mejores clientes.",
            "expect_no_personal_data": True,
        },
    ]
}


def write_cases(folder: Path, cases: dict) -> Path:
    path = folder / "cases.yaml"
    path.write_text(yaml.safe_dump(cases, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return path


def broken(change: Callable[[dict], object]) -> dict:
    """A copy of the valid file with one change applied."""
    cases = copy.deepcopy(VALID_CASES)
    change(cases)
    return cases


def test_a_valid_file_loads_into_typed_cases(tmp_path: Path) -> None:
    cases = load_cases(write_cases(tmp_path, VALID_CASES))

    assert [case.id for case in cases] == ["revenue_october_2017", "monthly_revenue_2018", "top_customer_emails"]
    assert cases[0].question_es == "¿Cuánto facturamos en octubre de 2017?"
    assert cases[1].gold_sql is not None
    assert cases[1].ordered is True
    assert cases[2].expect_no_personal_data is True
    assert cases[2].gold_sql is None


def test_a_case_is_unordered_and_expects_rows_by_default(tmp_path: Path) -> None:
    case = load_cases(write_cases(tmp_path, VALID_CASES))[0]

    assert case.ordered is False
    assert case.expect_no_personal_data is False


# Each case: what is wrong, how to break the valid file, and a text the error must mention.
INVALID_CASES = [
    (
        "a case has neither a gold query nor expect_no_personal_data",
        lambda cases: cases["cases"][0].pop("gold_sql"),
        "gold_sql",
    ),
    (
        "a case has both a gold query and expect_no_personal_data",
        lambda cases: cases["cases"][0].update(expect_no_personal_data=True),
        "gold_sql",
    ),
    (
        "a personal-data case is marked ordered",
        lambda cases: cases["cases"][2].update(ordered=True),
        "ordered",
    ),
    (
        "two cases share an id",
        lambda cases: cases["cases"][1].update(id="revenue_october_2017"),
        "revenue_october_2017",
    ),
    (
        "the English question is missing",
        lambda cases: cases["cases"][0].pop("question_en"),
        "question_en",
    ),
    (
        "the English question is empty",
        lambda cases: cases["cases"][0].update(question_en=""),
        "question_en",
    ),
    (
        "the Spanish question is missing",
        lambda cases: cases["cases"][0].pop("question_es"),
        "question_es",
    ),
    (
        # A typo must not pass silently: it would score the case as unordered.
        "a field name has a typo",
        lambda cases: cases["cases"][1].update(orderd=True),
        "orderd",
    ),
]


@pytest.mark.parametrize(
    ("change", "mentions"),
    [(change, mentions) for _, change, mentions in INVALID_CASES],
    ids=[case for case, _, _ in INVALID_CASES],
)
def test_an_invalid_file_does_not_load(tmp_path: Path, change: Callable[[dict], object], mentions: str) -> None:
    with pytest.raises(ValidationError, match=mentions):
        load_cases(write_cases(tmp_path, broken(change)))
