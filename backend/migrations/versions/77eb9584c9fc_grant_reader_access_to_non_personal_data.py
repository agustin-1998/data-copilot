"""grant reader access to non-personal data

Revision ID: 77eb9584c9fc
Revises: 2d909142d972
Create Date: 2026-11-29

The agent's role reads every table, but on customers only the columns
without personal data (ADR 0005). Column grants are deny by default: a
column added later stays closed until a migration grants it.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "77eb9584c9fc"
down_revision: str | Sequence[str] | None = "2d909142d972"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FULL_ACCESS_TABLES = "regions, sellers, products, orders, order_items, order_payments, order_reviews"

# customer_name, customer_email and customer_phone are left out on purpose.
CUSTOMER_COLUMNS = "customer_id, customer_unique_id, customer_zip_code_prefix, customer_city, customer_state"


def upgrade() -> None:
    op.execute(f"GRANT SELECT ON {FULL_ACCESS_TABLES} TO copilot_reader")
    op.execute(f"GRANT SELECT ({CUSTOMER_COLUMNS}) ON customers TO copilot_reader")


def downgrade() -> None:
    op.execute(f"REVOKE SELECT ({CUSTOMER_COLUMNS}) ON customers FROM copilot_reader")
    op.execute(f"REVOKE SELECT ON {FULL_ACCESS_TABLES} FROM copilot_reader")
