"""SQLAlchemy 2 models for the lead scorecard (S5-SAI-013).

Two tables, both on the platform's common business-table contract:
id(UUID) / org_id / site_id / created_at / created_by / updated_at / deleted_at (soft delete).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    String,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """Declarative base shared by the models and Alembic."""


class CommonColumns:
    """Columns every business table in this platform carries."""

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    site_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ScorecardRow(CommonColumns, Base):
    """One dimension rule of one scorecard version.

    A scorecard version is append-only: editing a scorecard inserts a new version,
    and rows of an older version are never updated by the application.
    """

    __tablename__ = "sai_scorecard"
    __table_args__ = (
        Index(
            "uq_sai_scorecard_version_dimension",
            "org_id",
            "version",
            "dimension_key",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        CheckConstraint("weight >= 0 AND weight <= 100", name="ck_sai_scorecard_weight"),
        CheckConstraint("null_policy IN ('zero', 'skip')", name="ck_sai_scorecard_null_policy"),
        CheckConstraint("version >= 1", name="ck_sai_scorecard_version"),
        CheckConstraint("length(dimension_key) > 0", name="ck_sai_scorecard_dimension_key"),
    )

    version: Mapped[int] = mapped_column(Integer, nullable=False)
    dimension_key: Mapped[str] = mapped_column(String(32), nullable=False)
    weight: Mapped[int] = mapped_column(Integer, nullable=False)
    enabled: Mapped[bool] = mapped_column(default=True, nullable=False)
    null_policy: Mapped[str] = mapped_column(String(8), nullable=False, default="zero")


class SaiOutputRow(CommonColumns, Base):
    """A computed lead score, with the AI's raw output kept beside it, never merged into it."""

    __tablename__ = "sai_output"
    __table_args__ = (
        Index("ix_sai_output_org_lead_created", "org_id", "lead_id", "created_at"),
        Index("ix_sai_output_org_created", "org_id", "created_at"),
        CheckConstraint("score >= 0 AND score <= 100", name="ck_sai_output_score"),
        CheckConstraint("grade IN ('A', 'B', 'C', 'D')", name="ck_sai_output_grade"),
        CheckConstraint("scorecard_version >= 1", name="ck_sai_output_version"),
    )

    lead_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    raw: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    computed: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    scorecard_version: Mapped[int] = mapped_column(Integer, nullable=False)
    score: Mapped[int] = mapped_column(Integer, nullable=False)
    grade: Mapped[str] = mapped_column(String(1), nullable=False)
