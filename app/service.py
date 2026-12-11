"""Persistence and use cases for scorecards and lead scores."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import SaiOutputRow, ScorecardRow
from .scoring import (
    DEFAULT_WEIGHTS,
    DIMENSION_KEYS,
    WEIGHT_SUM,
    InvalidNullPolicyError,
    MissingDimensionError,
    NoScorecardError,
    ScorecardError,
    UnknownDimensionError,
    WeightSumError,
    compute_lead_score,
    parse_level,
)

SAMPLE_LIMIT_DEFAULT = 200
SAMPLE_LIMIT_MAX = 2000


def validate_weights(
    weights: Mapping[str, Any],
    *,
    require_all: bool = True,
) -> dict[str, int]:
    """Validate a weight map and return it as plain ints (totals must be exactly 100)."""
    unknown = sorted(set(weights) - set(DIMENSION_KEYS))
    if unknown:
        raise UnknownDimensionError(f"unknown dimensions: {unknown}")
    if require_all:
        missing = [key for key in DIMENSION_KEYS if key not in weights]
        if missing:
            raise MissingDimensionError(f"missing dimensions: {missing}")
    cleaned: dict[str, int] = {}
    for key, raw in weights.items():
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise WeightSumError(f"{key}: weight {raw!r} must be an integer 0-100")
        if not 0 <= raw <= 100:
            raise WeightSumError(f"{key}: weight {raw} is outside 0-100")
        cleaned[key] = raw
    total = sum(cleaned.values())
    if total != WEIGHT_SUM:
        raise WeightSumError(f"weights must total 100, got {total}")
    return cleaned


def validate_policies(policies: Mapping[str, str] | None) -> dict[str, str]:
    cleaned: dict[str, str] = {}
    for key, policy in (policies or {}).items():
        if key not in DIMENSION_KEYS:
            raise UnknownDimensionError(f"unknown dimensions: [{key!r}]")
        if policy not in ("zero", "skip"):
            raise InvalidNullPolicyError(f"{key}: null_policy {policy!r} must be 'zero' or 'skip'")
        cleaned[key] = policy
    return cleaned


def latest_version(session: Session, org_id: uuid.UUID) -> int:
    value = session.execute(
        select(func.max(ScorecardRow.version)).where(
            ScorecardRow.org_id == org_id, ScorecardRow.deleted_at.is_(None)
        )
    ).scalar_one_or_none()
    return int(value or 0)


def allocate_version(session: Session, org_id: uuid.UUID) -> int:
    """Next version for an org, serialised with a transaction-scoped advisory lock.

    Two supervisors saving at the same moment would otherwise both compute N+1 and the
    unique index would turn the loser into a 500; the lock turns it into N+2.
    """
    session.execute(select(func.pg_advisory_xact_lock(func.hashtext(f"sai_scorecard:{org_id}"))))
    return latest_version(session, org_id) + 1


def save_scorecard(
    session: Session,
    org_id: uuid.UUID,
    weights: Mapping[str, Any],
    *,
    null_policies: Mapping[str, str] | None = None,
    enabled: Mapping[str, bool] | None = None,
    created_by: uuid.UUID | None = None,
    site_id: uuid.UUID | None = None,
) -> int:
    """Insert one new, immutable scorecard version; returns its version number."""
    cleaned = validate_weights(weights)
    policies = validate_policies(null_policies)
    enabled_flags = {key: bool(value) for key, value in (enabled or {}).items()}
    unknown_enabled = sorted(set(enabled_flags) - set(DIMENSION_KEYS))
    if unknown_enabled:
        raise UnknownDimensionError(f"unknown dimensions: {unknown_enabled}")

    version = allocate_version(session, org_id)
    rows = [
        ScorecardRow(
            org_id=org_id,
            site_id=site_id,
            version=version,
            dimension_key=key,
            weight=cleaned[key],
            enabled=enabled_flags.get(key, True),
            null_policy=policies.get(key, "zero"),
            created_by=created_by,
        )
        for key in DIMENSION_KEYS
    ]
    session.add_all(rows)
    session.flush()
    return version


def load_scorecard(session: Session, org_id: uuid.UUID, version: int) -> dict[str, dict[str, Any]]:
    """The six rules of one version, or {} when the version does not exist for this org."""
    rows = session.execute(
        select(ScorecardRow).where(
            ScorecardRow.org_id == org_id,
            ScorecardRow.version == version,
            ScorecardRow.deleted_at.is_(None),
        )
    ).scalars()
    return {
        row.dimension_key: {
            "weight": row.weight,
            "enabled": row.enabled,
            "null_policy": row.null_policy,
        }
        for row in rows
    }


def require_scorecard(session: Session, org_id: uuid.UUID, version: int | None) -> tuple[int, dict[str, dict[str, Any]]]:
    if version is None:
        version = latest_version(session, org_id)
        if version == 0:
            raise NoScorecardError("no scorecard has been saved for this org")
    card = load_scorecard(session, org_id, version)
    if not card:
        raise NoScorecardError(f"scorecard version {version} does not exist for this org")
    return version, card


def list_versions(session: Session, org_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = session.execute(
        select(
            ScorecardRow.version,
            func.max(ScorecardRow.created_at).label("created_at"),
            func.count(ScorecardRow.id).label("dimensions"),
        )
        .where(ScorecardRow.org_id == org_id, ScorecardRow.deleted_at.is_(None))
        .group_by(ScorecardRow.version)
        .order_by(ScorecardRow.version.desc())
    ).all()
    return [
        {"version": row.version, "created_at": row.created_at.isoformat(), "dimensions": row.dimensions}
        for row in rows
    ]


def store_output(
    session: Session,
    org_id: uuid.UUID,
    lead_id: uuid.UUID,
    raw: Mapping[str, Any],
    computed: Mapping[str, Any],
    version: int,
    *,
    created_by: uuid.UUID | None = None,
    site_id: uuid.UUID | None = None,
) -> SaiOutputRow:
    """Persist a computed score in sai_output; the raw AI output stays in its own column."""
    stored = {
        "score": int(computed["score"]),
        "grade": str(computed["grade"]),
        "breakdown": list(computed["breakdown"]),
        "scorecard_version": version,
        "incomplete": bool(computed.get("incomplete", False)),
        "null_dimensions": list(computed.get("null_dimensions", [])),
    }
    row = SaiOutputRow(
        org_id=org_id,
        site_id=site_id,
        lead_id=lead_id,
        raw=dict(raw),
        computed=stored,
        scorecard_version=version,
        score=stored["score"],
        grade=stored["grade"],
        created_by=created_by,
    )
    session.add(row)
    session.flush()
    return row


def score_lead(
    session: Session,
    org_id: uuid.UUID,
    lead_id: uuid.UUID,
    dimensions: Mapping[str, Any],
    *,
    version: int | None = None,
    raw: Mapping[str, Any] | None = None,
    created_by: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Compute and store one lead's score against a scorecard version (latest by default)."""
    for key in dimensions:
        if key not in DIMENSION_KEYS:
            raise UnknownDimensionError(f"unknown dimensions: [{key!r}]")
    resolved_version, card = require_scorecard(session, org_id, version)
    levels = {key: parse_level(dimensions.get(key), key) for key in DIMENSION_KEYS}
    computed = compute_lead_score(levels, card)
    stored_raw = dict(raw) if raw is not None else {
        "dimensions": [{"dimension_key": key, "level": levels[key]} for key in DIMENSION_KEYS]
    }
    row = store_output(session, org_id, lead_id, stored_raw, computed, resolved_version, created_by=created_by)
    return {
        "output_id": str(row.id),
        "lead_id": str(lead_id),
        **row.computed,
    }


def output_history(session: Session, org_id: uuid.UUID, lead_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = session.execute(
        select(SaiOutputRow)
        .where(
            SaiOutputRow.org_id == org_id,
            SaiOutputRow.lead_id == lead_id,
            SaiOutputRow.deleted_at.is_(None),
        )
        .order_by(SaiOutputRow.created_at.desc(), SaiOutputRow.scorecard_version.desc())
    ).scalars()
    return [
        {
            "output_id": str(row.id),
            "created_at": row.created_at.isoformat(),
            "computed": row.computed,
        }
        for row in rows
    ]


def levels_from_raw(raw: Mapping[str, Any]) -> dict[str, int | None]:
    """Read the AI's levels out of a stored raw output (list form or mapping form)."""
    found: dict[str, Any] = {}
    dimensions = raw.get("dimensions")
    if isinstance(dimensions, Sequence) and not isinstance(dimensions, (str, bytes)):
        for item in dimensions:
            if isinstance(item, Mapping) and "dimension_key" in item:
                found[str(item["dimension_key"])] = item.get("level")
    for key in DIMENSION_KEYS:
        if key in raw and key not in found:
            found[key] = raw[key]
    levels: dict[str, int | None] = {}
    for key in DIMENSION_KEYS:
        value = found.get(key)
        try:
            levels[key] = parse_level(value, key)
        except ScorecardError:
            levels[key] = None  # unreadable AI output counts as missing, never as a guess
    return levels


def simulate(
    session: Session,
    org_id: uuid.UUID,
    version: int,
    *,
    sample_size: int = SAMPLE_LIMIT_DEFAULT,
) -> dict[str, Any]:
    """Re-score the most recent N raw AI outputs under one scorecard version."""
    sample_size = max(1, min(SAMPLE_LIMIT_MAX, int(sample_size)))
    card = load_scorecard(session, org_id, version)
    if not card:
        raise NoScorecardError(f"scorecard version {version} does not exist for this org")

    rows = list(
        session.execute(
            select(SaiOutputRow)
            .where(SaiOutputRow.org_id == org_id, SaiOutputRow.deleted_at.is_(None))
            .order_by(SaiOutputRow.created_at.desc(), SaiOutputRow.lead_id.desc())
            .limit(sample_size)
        ).scalars()
    )
    counts = {"A": 0, "B": 0, "C": 0, "D": 0}
    incomplete = 0
    scores: list[int] = []
    for row in rows:
        result = compute_lead_score(levels_from_raw(row.raw), card)
        counts[str(result["grade"])] += 1
        incomplete += 1 if result["incomplete"] else 0
        scores.append(int(result["score"]))

    total = sum(counts.values())
    distribution = {
        grade: {"count": count, "ratio": round(count / total, 4) if total else 0.0}
        for grade, count in counts.items()
    }
    return {
        "version": version,
        "sample_size": total,
        "counts": counts,
        "total": total,
        "distribution": distribution,
        "incomplete": incomplete,
        "score_mean": round(sum(scores) / len(scores), 2) if scores else None,
        "weights": {key: card[key]["weight"] for key in DIMENSION_KEYS},
    }


def seed_default_scorecard(session: Session, org_id: uuid.UUID, *, created_by: uuid.UUID | None = None) -> int:
    """Idempotently install the default scorecard as version 1 (the platform default)."""
    if latest_version(session, org_id) > 0:
        return latest_version(session, org_id)
    return save_scorecard(session, org_id, DEFAULT_WEIGHTS, created_by=created_by)


def scorecard_rows(session: Session, org_id: uuid.UUID, version: int) -> list[ScorecardRow]:
    return list(
        session.execute(
            select(ScorecardRow)
            .where(
                ScorecardRow.org_id == org_id,
                ScorecardRow.version == version,
                ScorecardRow.deleted_at.is_(None),
            )
            .order_by(ScorecardRow.dimension_key)
        ).scalars()
    )
