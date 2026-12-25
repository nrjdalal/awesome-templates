"""ai_usage: add parent_call_id to link nested agent calls (#454, ADR 067)

Revision ID: 0012_ai_usage_parent_call_id
Revises: 0011_prompt_store
Create Date: 2026-12-26

``parent_call_id`` holds the ``call_id`` of the agent call a row ran inside;
NULL means a top-level call. Existing rows stay NULL: their nesting was never
recorded.

No foreign key: a row is written when its call ends, so a child is stored before
its parent, and a cancelled parent is never stored. No index: a call tree is read
by ``request_id``, which is already indexed.

Zero-downtime note (ADR 056): purely additive. A nullable column with no default
is a metadata-only change on PostgreSQL, and the old application version neither
reads nor writes it. Downgrade drops the column and discards the recorded links.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012_ai_usage_parent_call_id"
down_revision: str | None = "0011_prompt_store"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "ai_usage_log",
        sa.Column("parent_call_id", sa.String(64), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("ai_usage_log", "parent_call_id")
