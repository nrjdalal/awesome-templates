"""ai_usage: align ai_usage_log with the model (#558)

Revision ID: 0013_ai_usage_not_null
Revises: 0012_ai_usage_parent_call_id
Create Date: 2026-12-31

A database built by ``alembic upgrade head`` drifted from one built by the
model's ``create_all``: 0002 created ``occurred_at`` / ``created_at`` nullable,
and 0008 added ``guardrail_triggered`` with no column comment. The model
(``ai_usage_model.py``) marks both timestamps ``nullable=False`` and documents
``guardrail_triggered``, so ``alembic revision --autogenerate`` kept proposing
these changes. This revision closes the gap. 0002 / 0008 are left untouched so
databases that already ran them get the fix here too.

Zero-downtime note (ADR 056): ``SET NOT NULL`` scans the table to prove no row
is NULL, so ``tools/check_migration_safety.py`` flags a ``set-not-null``
caution. For a rolling deploy on a large table the safe shape is a NOT VALID
CHECK then VALIDATE; here the backfill runs first and the advisory is accepted
for this correctness fix. The comment change is metadata-only.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0013_ai_usage_not_null"
down_revision: str | None = "0012_ai_usage_parent_call_id"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "ai_usage_log"

# Kept identical to AiUsageModel.guardrail_triggered.comment so autogenerate
# sees no difference.
_GUARDRAIL_COMMENT = (
    "True when a runtime LLM guardrail blocked this call "
    "(prompt-injection input block or PII-fabrication output block). "
    "Pairs with status='error' + error_code in "
    "{PROMPT_INJECTION_DETECTED, GUARDRAIL_BLOCKED} (#197 Phase 5)."
)


def upgrade() -> None:
    # Backfill any NULL timestamps before tightening, or SET NOT NULL fails on
    # existing rows. created_at first so occurred_at can borrow it.
    op.execute(
        "UPDATE ai_usage_log SET created_at = CURRENT_TIMESTAMP "
        "WHERE created_at IS NULL"
    )
    op.execute(
        "UPDATE ai_usage_log SET occurred_at = COALESCE(created_at, CURRENT_TIMESTAMP) "
        "WHERE occurred_at IS NULL"
    )

    # batch_alter_table so SQLite (which cannot ALTER a column in place) rebuilds
    # the table. existing_server_default keeps 0002's func.now() default through
    # the SQLite rebuild.
    with op.batch_alter_table(_TABLE) as batch_op:
        batch_op.alter_column(
            "occurred_at",
            existing_type=sa.DateTime(),
            existing_server_default=sa.func.now(),
            nullable=False,
        )
        batch_op.alter_column(
            "created_at",
            existing_type=sa.DateTime(),
            existing_server_default=sa.func.now(),
            nullable=False,
        )
        batch_op.alter_column(
            "guardrail_triggered",
            existing_type=sa.Boolean(),
            existing_server_default=sa.false(),
            existing_nullable=False,
            comment=_GUARDRAIL_COMMENT,
        )


def downgrade() -> None:
    # Reverse the shape only. Backfilled timestamps stay filled — the original
    # NULLs carried no information worth restoring.
    with op.batch_alter_table(_TABLE) as batch_op:
        batch_op.alter_column(
            "guardrail_triggered",
            existing_type=sa.Boolean(),
            existing_server_default=sa.false(),
            existing_nullable=False,
            comment=None,
        )
        batch_op.alter_column(
            "created_at",
            existing_type=sa.DateTime(),
            existing_server_default=sa.func.now(),
            nullable=True,
        )
        batch_op.alter_column(
            "occurred_at",
            existing_type=sa.DateTime(),
            existing_server_default=sa.func.now(),
            nullable=True,
        )
