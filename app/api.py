"""HTTP surface for the lead scorecard (S5-SAI-013).

Routes
------
GET  /healthz
POST /api/sai/scorecards                       create a new scorecard version (weights must total 100)
POST /api/sai/scorecards/seed                  install the default scorecard as version 1 (idempotent)
GET  /api/sai/scorecards                       list versions of an org
GET  /api/sai/scorecards/{version}             read one version
POST /api/sai/scorecards/{version}/simulate    re-grade the latest N leads under a version (supervisor+)
POST /api/sai/leads/{lead_id}/score            compute and store a lead score
GET  /api/sai/leads/{lead_id}/history          every stored score of a lead, newest first
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from . import service
from .models import ScorecardRow
from .scoring import (
    DEFAULT_WEIGHTS,
    DIMENSION_KEYS,
    DIMENSION_LABELS,
    NoScorecardError,
    ScorecardError,
)

SUPERVISOR_ROLES = frozenset({"supervisor", "group_admin", "admin"})
SessionFactory = Callable[[], Iterator[Session]]


class ScorecardIn(BaseModel):
    org_id: uuid.UUID
    weights: dict[str, int] = Field(default_factory=dict)
    null_policies: dict[str, str] | None = None
    enabled: dict[str, bool] | None = None


class SeedIn(BaseModel):
    org_id: uuid.UUID


class SimulateIn(BaseModel):
    org_id: uuid.UUID
    sample_size: int = Field(default=service.SAMPLE_LIMIT_DEFAULT, ge=1, le=service.SAMPLE_LIMIT_MAX)


class ScoreLeadIn(BaseModel):
    org_id: uuid.UUID
    dimensions: dict[str, int | None]
    version: int | None = Field(default=None, ge=1)
    raw: dict[str, Any] | None = None


def _card_response(version: int, rows: list[ScorecardRow]) -> dict[str, Any]:
    return {
        "version": version,
        "weights": {row.dimension_key: row.weight for row in rows},
        "enabled": {row.dimension_key: row.enabled for row in rows},
        "null_policies": {row.dimension_key: row.null_policy for row in rows},
        "total_weight": sum(row.weight for row in rows),
        "dimensions": [
            {
                "dimension_key": row.dimension_key,
                "dimension_label": DIMENSION_LABELS[row.dimension_key],
                "weight": row.weight,
                "enabled": row.enabled,
                "null_policy": row.null_policy,
            }
            for row in rows
        ],
        "created_at": max(row.created_at for row in rows).isoformat(),
    }


def create_app(get_session: SessionFactory) -> FastAPI:
    app = FastAPI(title="SAI lead scorecard", version="1.0.0")

    def _http(exc: ScorecardError) -> HTTPException:
        code = 404 if isinstance(exc, NoScorecardError) else 422
        return HTTPException(status_code=code, detail={"error": exc.code, "message": str(exc)})

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/api/sai/scorecards/seed", status_code=status.HTTP_200_OK)
    def seed(payload: SeedIn, session: Session = Depends(get_session)) -> dict[str, Any]:
        version = service.seed_default_scorecard(session, payload.org_id)
        session.commit()
        return {
            "version": version,
            "created": True,
            "weights": dict(DEFAULT_WEIGHTS),
            "total_weight": sum(DEFAULT_WEIGHTS.values()),
        }

    @app.post("/api/sai/scorecards", status_code=status.HTTP_201_CREATED)
    def create_scorecard(
        payload: ScorecardIn,
        session: Session = Depends(get_session),
        x_user_id: Annotated[str | None, Header(alias="X-User-Id")] = None,
    ) -> dict[str, Any]:
        created_by = _optional_uuid(x_user_id, "X-User-Id")
        try:
            version = service.save_scorecard(
                session,
                payload.org_id,
                payload.weights,
                null_policies=payload.null_policies,
                enabled=payload.enabled,
                created_by=created_by,
            )
        except ScorecardError as exc:
            session.rollback()
            raise _http(exc) from exc
        session.commit()
        rows = service.scorecard_rows(session, payload.org_id, version)
        return _card_response(version, rows)

    @app.get("/api/sai/scorecards")
    def list_scorecards(
        org_id: uuid.UUID = Query(...), session: Session = Depends(get_session)
    ) -> dict[str, Any]:
        versions = service.list_versions(session, org_id)
        return {"org_id": str(org_id), "versions": versions, "latest": versions[0]["version"] if versions else 0}

    @app.get("/api/sai/scorecards/{version}")
    def get_scorecard(
        version: int, org_id: uuid.UUID = Query(...), session: Session = Depends(get_session)
    ) -> dict[str, Any]:
        rows = service.scorecard_rows(session, org_id, version)
        if not rows:
            raise _http(NoScorecardError(f"scorecard version {version} does not exist for this org"))
        return _card_response(version, rows)

    @app.post("/api/sai/scorecards/{version}/simulate")
    def simulate(
        version: int,
        payload: SimulateIn,
        response: Response,
        session: Session = Depends(get_session),
        x_role: Annotated[str, Header(alias="X-Role")] = "sales",
    ) -> dict[str, Any]:
        if x_role not in SUPERVISOR_ROLES:
            raise HTTPException(
                status_code=403,
                detail={"error": "FORBIDDEN", "message": "supervisor or above required", "required_role": "supervisor"},
            )
        try:
            result = service.simulate(session, payload.org_id, version, sample_size=payload.sample_size)
        except ScorecardError as exc:
            raise _http(exc) from exc
        headers = {"X-Sample-Count": str(result["sample_size"])}
        response.headers.update(headers)
        return result

    @app.post("/api/sai/leads/{lead_id}/score", status_code=status.HTTP_201_CREATED)
    def score_lead(
        lead_id: uuid.UUID,
        payload: ScoreLeadIn,
        session: Session = Depends(get_session),
        x_user_id: Annotated[str | None, Header(alias="X-User-Id")] = None,
    ) -> dict[str, Any]:
        created_by = _optional_uuid(x_user_id, "X-User-Id")
        try:
            result = service.score_lead(
                session,
                payload.org_id,
                lead_id,
                payload.dimensions,
                version=payload.version,
                raw=payload.raw,
                created_by=created_by,
            )
        except ScorecardError as exc:
            session.rollback()
            raise _http(exc) from exc
        session.commit()
        return result

    @app.get("/api/sai/leads/{lead_id}/history")
    def lead_history(
        lead_id: uuid.UUID, org_id: uuid.UUID = Query(...), session: Session = Depends(get_session)
    ) -> dict[str, Any]:
        return {"lead_id": str(lead_id), "history": service.output_history(session, org_id, lead_id)}

    @app.get("/api/sai/dimensions")
    def dimensions() -> dict[str, Any]:
        return {
            "dimensions": [
                {"dimension_key": key, "dimension_label": DIMENSION_LABELS[key], "default_weight": DEFAULT_WEIGHTS[key]}
                for key in DIMENSION_KEYS
            ],
            "levels": {"1": 0, "2": 25, "3": 50, "4": 75, "5": 100},
            "grades": {"A": ">= 80", "B": "60-79", "C": "40-59", "D": "< 40"},
        }

    return app


def _optional_uuid(value: str | None, header: str) -> uuid.UUID | None:
    if value is None:
        return None
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"error": "INVALID_HEADER", "message": f"{header} must be a UUID"}) from exc
