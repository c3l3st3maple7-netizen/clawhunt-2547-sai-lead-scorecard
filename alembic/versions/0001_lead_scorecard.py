"""lead scorecard: sai_scorecard + sai_output

Revision ID: 0001_lead_scorecard
Revises:
Create Date: 2026-12-11

Both tables follow the platform's common business-table contract:
id(UUID) / org_id / site_id / created_at / created_by / updated_at / deleted_at (soft delete).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_lead_scorecard"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _common_columns() -> list[sa.Column]:
    return [
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("site_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    ]


def upgrade() -> None:
    op.create_table(
        "sai_scorecard",
        *_common_columns(),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("dimension_key", sa.String(length=32), nullable=False),
        sa.Column("weight", sa.Integer(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("null_policy", sa.String(length=8), nullable=False, server_default=sa.text("'zero'")),
        sa.CheckConstraint("weight >= 0 AND weight <= 100", name="ck_sai_scorecard_weight"),
        sa.CheckConstraint("null_policy IN ('zero', 'skip')", name="ck_sai_scorecard_null_policy"),
        sa.CheckConstraint("version >= 1", name="ck_sai_scorecard_version"),
        sa.CheckConstraint("length(dimension_key) > 0", name="ck_sai_scorecard_dimension_key"),
    )
    op.create_index(
        "uq_sai_scorecard_version_dimension",
        "sai_scorecard",
        ["org_id", "version", "dimension_key"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )

    op.create_table(
        "sai_output",
        *_common_columns(),
        sa.Column("lead_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("raw", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("computed", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("scorecard_version", sa.Integer(), nullable=False),
        sa.Column("score", sa.Integer(), nullable=False),
        sa.Column("grade", sa.String(length=1), nullable=False),
        sa.CheckConstraint("score >= 0 AND score <= 100", name="ck_sai_output_score"),
        sa.CheckConstraint("grade IN ('A', 'B', 'C', 'D')", name="ck_sai_output_grade"),
        sa.CheckConstraint("scorecard_version >= 1", name="ck_sai_output_version"),
    )
    op.create_index("ix_sai_output_org_lead_created", "sai_output", ["org_id", "lead_id", "created_at"])
    op.create_index("ix_sai_output_org_created", "sai_output", ["org_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_sai_output_org_created", table_name="sai_output")
    op.drop_index("ix_sai_output_org_lead_created", table_name="sai_output")
    op.drop_table("sai_output")
    op.drop_index("uq_sai_scorecard_version_dimension", table_name="sai_scorecard")
    op.drop_table("sai_scorecard")
