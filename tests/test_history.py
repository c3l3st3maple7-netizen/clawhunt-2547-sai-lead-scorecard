"""AC3: after a scorecard revision, stored scores keep their score and scorecard_version."""

from __future__ import annotations

import uuid

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.scoring import DEFAULT_WEIGHTS, DIMENSION_KEYS
from app.service import save_scorecard, score_lead, seed_default_scorecard

ORG = uuid.UUID("00000000-0000-0000-0000-0000000f0001")
LEVELS = {"industry_fit": 5, "need_clarity": 3, "scale_fit": 2, "urgency": 4, "decision_access": 2, "source_quality": 1}


def test_ac3_stored_output_is_untouched_by_a_new_version(session: Session) -> None:
    assert seed_default_scorecard(session, ORG) == 1
    lead = uuid.uuid4()
    first = score_lead(session, ORG, lead, LEVELS)
    assert first["scorecard_version"] == 1

    revision = {"industry_fit": 40, "need_clarity": 20, "scale_fit": 10, "urgency": 10, "decision_access": 10, "source_quality": 10}
    assert save_scorecard(session, ORG, revision) == 2
    session.commit()

    row = session.execute(
        text("SELECT score, grade, scorecard_version, computed FROM sai_output WHERE lead_id = :lead"), {"lead": lead}
    ).one()
    assert row.scorecard_version == 1
    assert row.score == first["score"]
    assert row.grade == first["grade"]
    assert row.computed["scorecard_version"] == 1
    assert row.computed["score"] == first["score"]

    second = score_lead(session, ORG, lead, LEVELS)
    assert second["scorecard_version"] == 2
    assert second["score"] != first["score"]
    session.commit()

    history = session.execute(
        text("SELECT scorecard_version FROM sai_output WHERE lead_id = :lead ORDER BY scorecard_version"), {"lead": lead}
    ).scalars().all()
    assert history == [1, 2]


def test_ac3_history_endpoint_shows_both_versions(client: TestClient) -> None:
    org = "00000000-0000-0000-0000-0000000f0001"
    client.post("/api/sai/scorecards", json={"org_id": org, "weights": DEFAULT_WEIGHTS})
    lead = str(uuid.uuid4())
    client.post(f"/api/sai/leads/{lead}/score", json={"org_id": org, "dimensions": LEVELS})
    revision = {"industry_fit": 40, "need_clarity": 20, "scale_fit": 10, "urgency": 10, "decision_access": 10, "source_quality": 10}
    client.post("/api/sai/scorecards", json={"org_id": org, "weights": revision})
    client.post(f"/api/sai/leads/{lead}/score", json={"org_id": org, "dimensions": LEVELS})

    history = client.get(f"/api/sai/leads/{lead}/history", params={"org_id": org}).json()["history"]
    assert [item["computed"]["scorecard_version"] for item in history] == [2, 1]
    newest, oldest = history
    assert newest["computed"]["score"] != oldest["computed"]["score"]


def test_ac3_revision_creates_a_new_version_not_an_update(client: TestClient) -> None:
    org = "00000000-0000-0000-0000-0000000f0001"
    client.post("/api/sai/scorecards", json={"org_id": org, "weights": DEFAULT_WEIGHTS})
    revision = dict(DEFAULT_WEIGHTS)
    revision["industry_fit"] = 30
    revision["source_quality"] = 5
    created = client.post("/api/sai/scorecards", json={"org_id": org, "weights": revision}).json()
    assert created["version"] == 2
    v1 = client.get("/api/sai/scorecards/1", params={"org_id": org}).json()
    v2 = client.get("/api/sai/scorecards/2", params={"org_id": org}).json()
    assert v1["weights"] == DEFAULT_WEIGHTS
    assert v2["weights"] == revision
    versions = client.get("/api/sai/scorecards", params={"org_id": org}).json()
    assert [item["version"] for item in versions["versions"]] == [2, 1]


def test_levels_from_raw_never_guesses(session: Session) -> None:
    from app.service import levels_from_raw

    parsed = levels_from_raw(
        {
            "dimensions": [
                {"dimension_key": "industry_fit", "level": 4},
                {"dimension_key": "need_clarity", "level": "high"},
                {"dimension_key": "scale_fit", "level": True},
            ],
            "urgency": 2,
        }
    )
    assert parsed["industry_fit"] == 4
    assert parsed["urgency"] == 2
    assert parsed["need_clarity"] is None
    assert parsed["scale_fit"] is None
    assert set(parsed) == set(DIMENSION_KEYS)
