"""The API's request and response bodies (issue #26).

Like Laravel's Form Requests and API Resources: FastAPI checks each request body
against its model and answers 422 before the handler runs, and every response
leaves in AgentReply's shape, whatever the agent's outcome.
"""

from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, StrictBool, StringConstraints, field_serializer

MAX_QUESTION_LENGTH = 500


class QuestionIn(BaseModel):
    # Stripped first, so a question of only spaces counts as empty.
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_QUESTION_LENGTH)]


class ApprovalIn(BaseModel):
    # Only a JSON true or false. A plain bool would read "yes", "on" or 1 as True:
    # the approval fails closed here too, not only in the graph (ADR 0011).
    approved: StrictBool


class AgentReply(BaseModel):
    """One shape for every outcome; the fields an outcome does not have stay empty.

    - answered: the SQL that ran, its cost, the result and the model's answer.
    - needs_approval: the SQL and its EXPLAIN cost, for the human to approve.
    - stopped: the error; the request was fine, so it is still a 200.
    """

    thread_id: str
    status: Literal["answered", "needs_approval", "stopped"]
    sql: str | None = None
    cost: float | None = None
    columns: list[str] = []
    rows: list[list[Any]] = []
    answer: str | None = None
    error: str | None = None

    @classmethod
    def from_state(cls, thread_id: str, state: dict[str, Any]) -> "AgentReply":
        """Build the reply from what ask_question or resume_question returned."""
        if "__interrupt__" in state:
            # What the approval node showed: the SQL that would run and its cost.
            pending = state["__interrupt__"][0].value
            return cls(thread_id=thread_id, status="needs_approval", sql=pending["sql"], cost=pending["cost"])
        if state.get("error"):
            return cls(
                thread_id=thread_id,
                status="stopped",
                sql=state.get("sql"),
                cost=state.get("cost"),
                error=state["error"],
            )
        return cls(
            thread_id=thread_id,
            status="answered",
            sql=state["sql"],
            cost=state["cost"],
            columns=state["columns"],
            rows=state["rows"],
            answer=state["answer"],
        )

    @field_serializer("rows")
    def _numbers_as_numbers(self, rows: list[list[Any]]) -> list[list[Any]]:
        # Postgres sums and averages come back as Decimal, which Pydantic writes as a
        # JSON string. The table and the chart need numbers; a float only loses digits
        # past about 15 significant figures. Dates already leave as ISO 8601 strings.
        return [[float(value) if isinstance(value, Decimal) else value for value in row] for row in rows]
