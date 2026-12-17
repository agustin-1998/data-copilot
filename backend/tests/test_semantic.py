"""The semantic layer loads only when it is valid (issue #10, ADR 0006).

Written before the implementation: data_copilot.core.semantic must make these pass.
Every test writes a small YAML file and calls load_semantic_layer(path).
"""

import copy
from collections.abc import Callable
from datetime import date
from pathlib import Path

import pytest
import yaml

from data_copilot.core.semantic import load_semantic_layer, render_for_model

VALID_LAYER = {
    "reference_date": "2018-08-31",
    "tables": [
        {
            "name": "customers",
            "description": "The buyer of each order.",
            "columns": [
                {"name": "customer_id", "description": "Changes on every order."},
                {"name": "customer_unique_id", "description": "One real person."},
                {"name": "customer_state", "description": "Two-letter state code."},
                {"name": "customer_email", "description": "Contact email.", "personal": True},
            ],
        },
        {
            "name": "orders",
            "description": "One row per order.",
            "columns": [
                {"name": "order_id", "description": "Order identifier."},
                {"name": "customer_id", "description": "Buyer of this order."},
                {"name": "order_status", "description": "delivered, canceled, shipped..."},
                {"name": "order_purchase_timestamp", "description": "When the order was placed."},
            ],
        },
    ],
    "relationships": [
        {"column": "orders.customer_id", "references": "customers.customer_id"},
    ],
    "metrics": [
        {
            "name": "order_count",
            "description": "Number of orders.",
            "expression": "COUNT(orders.order_id)",
            "time_column": "orders.order_purchase_timestamp",
            "dimensions": ["customers.customer_state"],
        },
        {
            "name": "customer_count",
            "description": "Number of real people who bought.",
            "expression": "COUNT(DISTINCT customers.customer_unique_id)",
            "filters": ["orders.order_status <> 'canceled'"],
            "time_column": "orders.order_purchase_timestamp",
            "dimensions": ["customers.customer_state"],
        },
    ],
}


def write_layer(folder: Path, layer: dict) -> Path:
    path = folder / "semantic_layer.yaml"
    path.write_text(yaml.safe_dump(layer, sort_keys=False))
    return path


def broken(change: Callable[[dict], object]) -> dict:
    """A copy of the valid layer with one change applied."""
    layer = copy.deepcopy(VALID_LAYER)
    change(layer)
    return layer


# --- A valid file -----------------------------------------------------------


def test_a_valid_file_loads_into_typed_objects(tmp_path: Path) -> None:
    layer = load_semantic_layer(write_layer(tmp_path, VALID_LAYER))

    assert layer.reference_date == date(2018, 8, 31)
    assert [table.name for table in layer.tables] == ["customers", "orders"]
    assert [column.name for column in layer.tables[0].columns if column.personal] == ["customer_email"]
    assert layer.relationships[0].references == "customers.customer_id"
    assert [metric.name for metric in layer.metrics] == ["order_count", "customer_count"]


def test_optional_fields_have_defaults(tmp_path: Path) -> None:
    layer = load_semantic_layer(write_layer(tmp_path, VALID_LAYER))

    # "personal" and "filters" were left out for some items in the file.
    assert layer.tables[0].columns[0].personal is False
    assert layer.metrics[0].filters == []


def test_conventions_are_optional_and_keep_their_order(tmp_path: Path) -> None:
    # Issue #36: rules about the answer that belong to no single metric, such as what "last month" means.
    assert load_semantic_layer(write_layer(tmp_path, VALID_LAYER)).conventions == []

    with_conventions = broken(lambda layer: layer.update(conventions=["First rule.", "Second rule."]))

    assert load_semantic_layer(write_layer(tmp_path, with_conventions)).conventions == ["First rule.", "Second rule."]


# --- Invalid files ----------------------------------------------------------
# Each case: what is wrong, how to break the valid layer, and a text the error must mention.

INVALID_CASES = [
    (
        "personal is not a boolean",
        lambda layer: layer["tables"][0]["columns"][0].update(personal="maybe"),
        "personal",
    ),
    (
        "reference_date is not a date",
        lambda layer: layer.update(reference_date="someday"),
        "reference_date",
    ),
    (
        "a column has no name",
        lambda layer: layer["tables"][0]["columns"][0].pop("name"),
        "name",
    ),
    (
        "a metric has no expression",
        lambda layer: layer["metrics"][0].pop("expression"),
        "expression",
    ),
    (
        "a relationship references a column that does not exist",
        lambda layer: layer["relationships"][0].update(references="customers.customer_code"),
        "customers.customer_code",
    ),
    (
        "a relationship starts from a table that does not exist",
        lambda layer: layer["relationships"][0].update(column="purchases.customer_id"),
        "purchases.customer_id",
    ),
    (
        "a dimension uses a column that does not exist",
        lambda layer: layer["metrics"][0]["dimensions"].append("customers.zone"),
        "customers.zone",
    ),
    (
        "a time column does not exist",
        lambda layer: layer["metrics"][0].update(time_column="orders.created_at"),
        "orders.created_at",
    ),
    (
        "a dimension uses a personal column",
        lambda layer: layer["metrics"][0]["dimensions"].append("customers.customer_email"),
        "customers.customer_email",
    ),
    (
        "an expression uses a personal column",
        lambda layer: layer["metrics"][1].update(expression="COUNT(DISTINCT customers.customer_email)"),
        "customers.customer_email",
    ),
    (
        "a filter uses a personal column",
        lambda layer: layer["metrics"][1]["filters"].append("customers.customer_email LIKE '%a%'"),
        "customers.customer_email",
    ),
    (
        "two tables share a name",
        lambda layer: layer["tables"].append(copy.deepcopy(layer["tables"][0])),
        "customers",
    ),
    (
        "two columns of one table share a name",
        lambda layer: layer["tables"][1]["columns"].append({"name": "order_id", "description": "Again."}),
        "order_id",
    ),
    (
        "two metrics share a name",
        lambda layer: layer["metrics"].append(copy.deepcopy(layer["metrics"][0])),
        "order_count",
    ),
    (
        "a convention is empty",
        lambda layer: layer.update(conventions=[""]),
        "conventions",
    ),
]


@pytest.mark.parametrize(
    ("change", "mentioned"),
    [(change, mentioned) for _, change, mentioned in INVALID_CASES],
    ids=[case for case, _, _ in INVALID_CASES],
)
def test_an_invalid_file_is_rejected_with_a_clear_error(
    tmp_path: Path, change: Callable[[dict], object], mentioned: str
) -> None:
    # pydantic.ValidationError is a ValueError, so either one passes.
    with pytest.raises(ValueError) as error:
        load_semantic_layer(write_layer(tmp_path, broken(change)))
    assert mentioned in str(error.value)


# --- The text for the model (issue #36) -------------------------------------------


def test_the_model_reads_the_conventions_under_their_own_heading(tmp_path: Path) -> None:
    conventions = ["Last month is the month before the month of {reference_date}.", "Name a state by its code."]
    layer = load_semantic_layer(write_layer(tmp_path, broken(lambda layer: layer.update(conventions=conventions))))

    text = render_for_model(layer)

    assert "Conventions:\n- Last month is the month before the month of 2018-08-31.\n- Name a state by its code." in text


def test_there_is_no_conventions_heading_without_conventions(tmp_path: Path) -> None:
    text = render_for_model(load_semantic_layer(write_layer(tmp_path, VALID_LAYER)))

    assert "Conventions" not in text


# --- Safe loading ---------------------------------------------------------------


def test_the_file_is_read_with_safe_load(tmp_path: Path) -> None:
    # yaml.load could build arbitrary Python objects from a tag like this one.
    # yaml.safe_load refuses it.
    path = tmp_path / "semantic_layer.yaml"
    path.write_text("reference_date: !!python/name:os.system ''\ntables: []\nrelationships: []\nmetrics: []\n")
    with pytest.raises(yaml.YAMLError):
        load_semantic_layer(path)
