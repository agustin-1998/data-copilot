"""Semantic layer: the business dictionary the agent reads before writing SQL (ADR 0006).

The YAML file describes tables, relationships and metrics. Loading it validates
everything, so a broken definition stops the app before any question reaches
the model. Columns are always referred to as `table.column`.
"""

import re
from datetime import date
from pathlib import Path
from typing import Annotated

import yaml
from pydantic import BaseModel, Field, model_validator

# The Olist semantic layer, next to this module.
SEMANTIC_LAYER_PATH = Path(__file__).with_name("semantic_layer.yaml")


class Column(BaseModel):
    name: str
    description: str = ""
    # Personal data never reaches the model (ADR 0005). The column stays in the
    # file so the schema is documented, but nothing may use it.
    personal: bool = False


class Table(BaseModel):
    name: str
    description: str = ""
    columns: list[Column]

    @model_validator(mode="after")
    def column_names_are_unique(self) -> "Table":
        _reject_duplicates(f"Table {self.name} repeats the column", [column.name for column in self.columns])
        return self


class Relationship(BaseModel):
    """A join path: `column` holds values of `references`, like a foreign key."""

    column: str
    references: str


class Metric(BaseModel):
    name: str
    description: str = ""
    expression: str  # SQL, e.g. "SUM(order_items.price)"
    filters: list[str] = []  # SQL conditions, e.g. "orders.order_status = 'delivered'"
    time_column: str
    dimensions: list[str] = []


class SemanticLayer(BaseModel):
    reference_date: date  # the dataset's "today": the Olist data ends in 2018
    tables: list[Table]
    relationships: list[Relationship] = []
    metrics: list[Metric] = []
    # Rules for the answer that belong to no single metric, such as what "last month" means (issue #36).
    conventions: list[Annotated[str, Field(min_length=1)]] = []

    # The validators below run in this order, after every field has its type.

    @model_validator(mode="after")
    def names_are_unique(self) -> "SemanticLayer":
        _reject_duplicates("Two tables are named", [table.name for table in self.tables])
        _reject_duplicates("Two metrics are named", [metric.name for metric in self.metrics])
        return self

    @model_validator(mode="after")
    def references_point_to_real_columns(self) -> "SemanticLayer":
        columns = self.columns_by_reference()
        for relationship in self.relationships:
            for reference in (relationship.column, relationship.references):
                _require_known(reference, columns, "A relationship")
        for metric in self.metrics:
            for reference in [metric.time_column, *metric.dimensions]:
                _require_known(reference, columns, f"Metric {metric.name}")
        return self

    @model_validator(mode="after")
    def metrics_never_use_personal_columns(self) -> "SemanticLayer":
        personal = [reference for reference, column in self.columns_by_reference().items() if column.personal]
        for metric in self.metrics:
            texts = [metric.time_column, *metric.dimensions, metric.expression, *metric.filters]
            for reference in personal:
                # Whole-name match: customers.customer_email must not match customers.customer_email_domain.
                pattern = rf"\b{re.escape(reference)}\b"
                if any(re.search(pattern, text) for text in texts):
                    raise ValueError(f"Metric {metric.name} uses the personal column {reference}")
        return self

    def columns_by_reference(self) -> dict[str, Column]:
        """Every column, keyed as table.column."""
        return {f"{table.name}.{column.name}": column for table in self.tables for column in table.columns}


def load_semantic_layer(path: Path | str) -> SemanticLayer:
    """Read the YAML file and validate it.

    safe_load only builds dicts, lists, strings and numbers. yaml.load could
    build arbitrary Python objects from tags in the file.
    """
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return SemanticLayer.model_validate(data)


def render_for_model(layer: SemanticLayer) -> str:
    """The semantic layer as plain text for the model's prompt.

    Personal columns are left out completely, so the model does not even know
    they exist (ADR 0005). `{reference_date}` in any text becomes the real date.
    """
    today = layer.reference_date.isoformat()
    lines = [
        f"Today is {today}: the reference date of the data.",
        "Columns are written as table.column.",
        "",
        "Tables:",
    ]
    for table in layer.tables:
        lines.append(f"- {table.name}: {table.description}")
        for column in table.columns:
            if not column.personal:
                lines.append(f"  - {table.name}.{column.name}: {column.description}")

    lines += ["", "Relationships (join paths):"]
    lines += [f"- {relationship.column} = {relationship.references}" for relationship in layer.relationships]

    lines += ["", "Metrics:"]
    for metric in layer.metrics:
        lines.append(f"- {metric.name}: {metric.description}")
        lines.append(f"  expression: {metric.expression}")
        if metric.filters:
            lines.append(f"  filters: {' AND '.join(metric.filters)}")
        lines.append(f"  time column: {metric.time_column}")
        lines.append(f"  dimensions: {', '.join(metric.dimensions)}")

    if layer.conventions:
        lines += ["", "Conventions:"]
        lines += [f"- {convention}" for convention in layer.conventions]

    return "\n".join(lines).replace("{reference_date}", today)


def _reject_duplicates(message: str, names: list[str]) -> None:
    repeated = sorted({name for name in names if names.count(name) > 1})
    if repeated:
        raise ValueError(f"{message}: {', '.join(repeated)}")


def _require_known(reference: str, columns: dict[str, Column], owner: str) -> None:
    if reference not in columns:
        raise ValueError(f"{owner} refers to {reference}, which is not a column in the semantic layer")
