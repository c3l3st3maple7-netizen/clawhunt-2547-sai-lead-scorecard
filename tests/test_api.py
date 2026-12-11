"""AC1 and AC4 over HTTP."""

from __future__ import annotations

import uuid

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.scoring import DEFAULT_WEIGHTS, DIMENSION_KEYS, compute_lead_score

ORG = "00000000-0000-0000-0000-0000000f0001"
SUPERVISOR = {"X-Role": "supervisor"}


def weights(**overrides: int) -> dict[str, int]:
    data = dict(DEFAULT_WEIGHTS)
    data.update(overrides)
    return data


def seed_outputs(engine, count: int, *, org: str = ORG) -> list[int]:
    """Insert `count` rows whose only interesting part is the AI's raw levels."""
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    card = {key: {"weight": DEFAULT_WEIGHTS[key], "enabled": True, "null_policy": "zero"} for key in DIMENSION_KEYS}
    grades: list[int] = []
    with factory() as session:
        for index in range(count):
            levels = dict.fromkeys(DIMENSION_KEYS, index % 5 + 1)
            result = compute_lead_score(levels, card)
            grades.append(result["score"])
            session.execute(
                text(
                    "INSERT INTO sai_output (id, org_id, lead_id, raw, computed, scorecard_version, score, grade)"
                    " VALUES (:id, :org, :lead, CAST(:raw AS jsonb), CAST(:computed AS jsonb), 1, :score, :grade)"
                ),
                {
                    "id": uuid.uuid4(),
                    "org": org,
                    "lead": uuid.uuid4(),
                    "raw": _json({"dimensions": [{"dimension_key": key, "level": levels[key]} for key in DIMENSION_KEYS]}),
                    "computed": _json(result),
                    "score": result["score"],
                    "grade": result["grade"],
                },
            )
        session.commit()
    return grades


def _json(value: object) -> str:
    import json

    return json.dumps(value, ensure_ascii=False)


# --- AC1: a scorecard whose weights do not total 100 is rejected with 422 ----------------


def test_ac1_weight_sum_99_is_422(client: TestClient) -> None:
    response = client.post("/api/sai/scorecards", json={"org_id": ORG, "weights": weights(industry_fit=24)})
    assert response.status_code == 422
    assert response.json()["detail"]["error"] == "WEIGHT_SUM_INVALID"


def test_ac1_weight_sum_101_is_422(client: TestClient) -> None:
    response = client.post("/api/sai/scorecards", json={"org_id": ORG, "weights": weights(industry_fit=26)})
    assert response.status_code == 422
    assert response.json()["detail"]["error"] == "WEIGHT_SUM_INVALID"


def test_ac1_weight_sum_100_is_created(client: TestClient) -> None:
    response = client.post("/api/sai/scorecards", json={"org_id": ORG, "weights": weights()})
    assert response.status_code == 201
    body = response.json()
    assert body["version"] == 1
    assert body["total_weight"] == 100
    assert body["weights"] == DEFAULT_WEIGHTS


def test_ac1_missing_unknown_and_out_of_range_are_422(client: TestClient, engine) -> None:
    missing = weights()
    missing.pop("urgency")
    cases = [
        ({"org_id": ORG, "weights": missing}, "MISSING_DIMENSION"),
        ({"org_id": ORG, "weights": {**weights(), "team_vibe": 0}}, "UNKNOWN_DIMENSION"),
        ({"org_id": ORG, "weights": weights(industry_fit=120, source_quality=-10)}, "WEIGHT_SUM_INVALID"),
        ({"org_id": ORG, "weights": weights(), "null_policies": {"urgency": "half"}}, "INVALID_NULL_POLICY"),
    ]
    for payload, code in cases:
        result = client.post("/api/sai/scorecards", json=payload)
        assert result.status_code == 422, payload
        assert result.json()["detail"]["error"] == code, payload
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM sai_scorecard")).scalar_one() == 0


def test_rejected_save_does_not_burn_a_version(client: TestClient) -> None:
    assert client.post("/api/sai/scorecards", json={"org_id": ORG, "weights": weights(industry_fit=24)}).status_code == 422
    created = client.post("/api/sai/scorecards", json={"org_id": ORG, "weights": weights()})
    assert created.status_code == 201 and created.json()["version"] == 1


def test_seed_endpoint_installs_defaults_once(client: TestClient) -> None:
    first = client.post("/api/sai/scorecards/seed", json={"org_id": ORG})
    second = client.post("/api/sai/scorecards/seed", json={"org_id": ORG})
    assert first.status_code == 200 and second.status_code == 200
    assert first.json()["version"] == 1 and second.json()["version"] == 1
    assert client.get("/api/sai/scorecards", params={"org_id": ORG}).json()["versions"][0]["version"] == 1


# --- AC4: simulate returns A/B/C/D counts that add up to the sample size ------------------


def test_ac4_simulate_counts_add_up_to_the_sample_size(client: TestClient, engine) -> None:
    client.post("/api/sai/scorecards", json={"org_id": ORG, "weights": weights()})
    seed_outputs(engine, 37)
    response = client.post("/api/sai/scorecards/1/simulate", json={"org_id": ORG}, headers=SUPERVISOR)
    assert response.status_code == 200
    body = response.json()
    assert set(body["counts"]) == {"A", "B", "C", "D"}
    assert body["sample_size"] == 37
    assert body["total"] == 37
    assert sum(body["counts"].values()) == 37
    assert abs(sum(item["ratio"] for item in body["distribution"].values()) - 1.0) < 0.01


def test_ac4_simulate_uses_at_most_200_of_the_latest_leads(client: TestClient, engine) -> None:
    client.post("/api/sai/scorecards", json={"org_id": ORG, "weights": weights()})
    seed_outputs(engine, 230)
    body = client.post("/api/sai/scorecards/1/simulate", json={"org_id": ORG}, headers=SUPERVISOR).json()
    assert body["sample_size"] == 200
    assert sum(body["counts"].values()) == 200
    smaller = client.post(
        "/api/sai/scorecards/1/simulate", json={"org_id": ORG, "sample_size": 25}, headers=SUPERVISOR
    ).json()
    assert smaller["sample_size"] == 25
    assert sum(smaller["counts"].values()) == 25


def test_ac4_simulate_on_an_empty_org_returns_zero_counts(client: TestClient) -> None:
    client.post("/api/sai/scorecards", json={"org_id": ORG, "weights": weights()})
    body = client.post("/api/sai/scorecards/1/simulate", json={"org_id": ORG}, headers=SUPERVISOR).json()
    assert body["counts"] == {"A": 0, "B": 0, "C": 0, "D": 0}
    assert body["total"] == 0


def test_simulate_is_supervisor_only(client: TestClient, engine) -> None:
    client.post("/api/sai/scorecards", json={"org_id": ORG, "weights": weights()})
    seed_outputs(engine, 3)
    for role in ("sales", "agent", "member", ""):
        response = client.post("/api/sai/scorecards/1/simulate", json={"org_id": ORG}, headers={"X-Role": role})
        assert response.status_code == 403, role
    for role in ("supervisor", "group_admin", "admin"):
        response = client.post("/api/sai/scorecards/1/simulate", json={"org_id": ORG}, headers={"X-Role": role})
        assert response.status_code == 200, role


def test_simulate_without_header_is_denied(client: TestClient) -> None:
    client.post("/api/sai/scorecards", json={"org_id": ORG, "weights": weights()})
    assert client.post("/api/sai/scorecards/1/simulate", json={"org_id": ORG}).status_code == 403


def test_simulate_unknown_version_is_404(client: TestClient) -> None:
    assert client.post("/api/sai/scorecards/9/simulate", json={"org_id": ORG}, headers=SUPERVISOR).status_code == 404


def test_simulate_uses_the_version_in_the_path(client: TestClient, engine) -> None:
    """v1 weights industry 100; v2 spreads the weight, so one identical sample grades differently."""
    heavy = {"industry_fit": 100, "need_clarity": 0, "scale_fit": 0, "urgency": 0, "decision_access": 0, "source_quality": 0}
    assert client.post("/api/sai/scorecards", json={"org_id": ORG, "weights": heavy}).json()["version"] == 1
    assert client.post("/api/sai/scorecards", json={"org_id": ORG, "weights": weights()}).json()["version"] == 2
    # one lead: industry 5 (100 points), everything else 1 -> v1 = 100 (A), v2 = 25 (D)
    from app.service import store_output

    factory = sessionmaker(bind=engine, expire_on_commit=False)
    levels = dict.fromkeys(DIMENSION_KEYS, 1)
    levels["industry_fit"] = 5
    with factory() as session:
        card = {key: {"weight": heavy[key], "enabled": True, "null_policy": "zero"} for key in DIMENSION_KEYS}
        store_output(
            session,
            uuid.UUID(ORG),
            uuid.uuid4(),
            {"dimensions": [{"dimension_key": key, "level": levels[key]} for key in DIMENSION_KEYS]},
            compute_lead_score(levels, card),
            1,
        )
        session.commit()
    v1 = client.post("/api/sai/scorecards/1/simulate", json={"org_id": ORG}, headers=SUPERVISOR).json()
    v2 = client.post("/api/sai/scorecards/2/simulate", json={"org_id": ORG}, headers=SUPERVISOR).json()
    assert v1["counts"]["A"] == 1 and v1["counts"]["D"] == 0
    assert v2["counts"]["D"] == 1 and v2["counts"]["A"] == 0


def test_simulate_is_tenant_scoped(client: TestClient, engine) -> None:
    other = "00000000-0000-0000-0000-0000000f0002"
    client.post("/api/sai/scorecards", json={"org_id": ORG, "weights": weights()})
    client.post("/api/sai/scorecards", json={"org_id": other, "weights": weights()})
    seed_outputs(engine, 10, org=other)
    mine = client.post("/api/sai/scorecards/1/simulate", json={"org_id": ORG}, headers=SUPERVISOR).json()
    theirs = client.post("/api/sai/scorecards/1/simulate", json={"org_id": other}, headers=SUPERVISOR).json()
    assert mine["total"] == 0
    assert theirs["total"] == 10


def test_scoring_endpoint_computes_and_stores(client: TestClient, engine) -> None:
    client.post("/api/sai/scorecards", json={"org_id": ORG, "weights": weights()})
    lead_id = str(uuid.uuid4())
    levels = {"industry_fit": 5, "need_clarity": 4, "scale_fit": 5, "urgency": 3, "decision_access": 4, "source_quality": 5}
    response = client.post(f"/api/sai/leads/{lead_id}/score", json={"org_id": ORG, "dimensions": levels})
    assert response.status_code == 201, response.text
    body = response.json()
    # 100*25 + 75*20 + 100*15 + 50*15 + 75*15 + 100*10 = 2500+1500+1500+750+1125+1000 = 8375 -> 83.75 -> 84 (A)
    assert body["score"] == 84 and body["grade"] == "A"
    assert body["scorecard_version"] == 1
    with engine.connect() as conn:
        stored = conn.execute(text("SELECT score, grade, computed FROM sai_output")).one()
    assert stored.score == 84 and stored.grade == "A"
    assert stored.computed["scorecard_version"] == 1
    assert {"score", "grade", "breakdown", "scorecard_version"} <= set(stored.computed)


def test_scoring_rejects_bad_levels_and_unknown_dimensions(client: TestClient) -> None:
    client.post("/api/sai/scorecards", json={"org_id": ORG, "weights": weights()})
    lead_id = str(uuid.uuid4())
    bad_level = client.post(
        f"/api/sai/leads/{lead_id}/score",
        json={"org_id": ORG, "dimensions": {**dict.fromkeys(DIMENSION_KEYS, 3), "urgency": 9}},
    )
    assert bad_level.status_code == 422
    assert bad_level.json()["detail"]["error"] == "INVALID_LEVEL"
    unknown = client.post(
        f"/api/sai/leads/{lead_id}/score",
        json={"org_id": ORG, "dimensions": {**dict.fromkeys(DIMENSION_KEYS, 3), "team_vibe": 4}},
    )
    assert unknown.status_code == 422
    assert unknown.json()["detail"]["error"] == "UNKNOWN_DIMENSION"


def test_scoring_without_any_scorecard_is_404(client: TestClient) -> None:
    response = client.post(
        f"/api/sai/leads/{uuid.uuid4()}/score", json={"org_id": ORG, "dimensions": dict.fromkeys(DIMENSION_KEYS, 3)}
    )
    assert response.status_code == 404


def test_scorecard_read_back(client: TestClient) -> None:
    client.post("/api/sai/scorecards", json={"org_id": ORG, "weights": weights(), "null_policies": {"urgency": "skip"}})
    card = client.get("/api/sai/scorecards/1", params={"org_id": ORG}).json()
    assert card["null_policies"]["urgency"] == "skip"
    assert len(card["dimensions"]) == 6
    assert client.get("/api/sai/scorecards/7", params={"org_id": ORG}).status_code == 404


def test_dimension_catalogue_endpoint(client: TestClient) -> None:
    body = client.get("/api/sai/dimensions").json()
    assert [item["dimension_key"] for item in body["dimensions"]] == list(DIMENSION_KEYS)
    assert sum(item["default_weight"] for item in body["dimensions"]) == 100
    assert client.get("/healthz").json() == {"status": "ok"}
