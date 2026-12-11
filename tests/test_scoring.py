"""Deterministic score rules, checked against hand-computed values."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.orm import Session

from app.models import ScorecardRow
from app.scoring import (
    DEFAULT_WEIGHTS,
    DIMENSION_KEYS,
    LEVEL_POINTS,
    InvalidLevelError,
    compute_lead_score,
    grade_for,
)
from app.service import (
    MissingDimensionError,
    NoScorecardError,
    UnknownDimensionError,
    WeightSumError,
    load_scorecard,
    require_scorecard,
    save_scorecard,
    score_lead,
    seed_default_scorecard,
)

ORG = uuid.UUID("00000000-0000-0000-0000-0000000f0001")


def card(weights: dict[str, int] | None = None, **overrides: str) -> dict[str, dict[str, object]]:
    source = weights or DEFAULT_WEIGHTS
    rules: dict[str, dict[str, object]] = {
        key: {"weight": source[key], "enabled": True, "null_policy": "zero"} for key in DIMENSION_KEYS
    }
    for key, policy in overrides.items():
        rules[key]["null_policy"] = policy
    return rules


def test_default_weights_total_100() -> None:
    assert sum(DEFAULT_WEIGHTS.values()) == 100
    assert tuple(DEFAULT_WEIGHTS) == DIMENSION_KEYS


def test_level_points_are_the_fixed_mapping() -> None:
    assert LEVEL_POINTS == {1: 0, 2: 25, 3: 50, 4: 75, 5: 100}


@pytest.mark.parametrize(
    ("levels", "expected"),
    [
        (5, 100),
        (4, 75),
        (3, 50),
        (2, 25),
        (1, 0),
    ],
)
def test_uniform_levels(levels: int, expected: int) -> None:
    result = compute_lead_score(dict.fromkeys(DIMENSION_KEYS, levels), card())
    assert result["score"] == expected
    assert result["incomplete"] is False


def test_hand_computed_mixed_levels() -> None:
    # points: 100*25 + 50*20 + 25*15 + 75*15 + 25*15 + 0*10 = 2500+1000+375+1125+375+0 = 5375
    # 5375 / 100 = 53.75 -> 54 (C)
    levels = {
        "industry_fit": 5,
        "need_clarity": 3,
        "scale_fit": 2,
        "urgency": 4,
        "decision_access": 2,
        "source_quality": 1,
    }
    result = compute_lead_score(levels, card())
    assert result["score"] == 54
    assert result["grade"] == "C"
    contributions = {item["dimension_key"]: item["contribution"] for item in result["breakdown"]}
    assert contributions["industry_fit"] == 25.0
    assert sum(contributions.values()) == pytest.approx(53.75)


def test_rounding_is_half_up_not_bankers() -> None:
    # 12.5 must become 13; Python's round(12.5) gives 12 (banker's rounding)
    half = {"industry_fit": 50, "need_clarity": 50, "scale_fit": 0, "urgency": 0, "decision_access": 0, "source_quality": 0}
    levels = dict.fromkeys(DIMENSION_KEYS, 1)
    levels["need_clarity"] = 2  # 25 points * 50 weight = 1250 -> 12.5
    assert compute_lead_score(levels, card(half))["score"] == 13

    # 2.5 -> 3 with the default 10-weight source_quality dimension at level 2
    only_source = dict.fromkeys(DIMENSION_KEYS, 1)
    only_source["source_quality"] = 2  # 25 * 10 = 250 -> 2.5
    assert compute_lead_score(only_source, card())["score"] == 3

    # 53.75 -> 54 (plain example of the same rule)
    above = dict.fromkeys(DIMENSION_KEYS, 3)
    above["industry_fit"] = 4  # 50*100 + 25*25 = 5625 -> 56.25
    assert compute_lead_score(above, card())["score"] == 56


def test_grade_boundaries() -> None:
    assert grade_for(100) == "A"
    assert grade_for(80) == "A"
    assert grade_for(79) == "B"
    assert grade_for(60) == "B"
    assert grade_for(59) == "C"
    assert grade_for(40) == "C"
    assert grade_for(39) == "D"
    assert grade_for(0) == "D"


def test_null_level_scores_zero_and_marks_incomplete() -> None:
    levels: dict[str, int | None] = dict.fromkeys(DIMENSION_KEYS, 5)
    levels["urgency"] = None
    result = compute_lead_score(levels, card())
    assert result["score"] == 85
    assert result["incomplete"] is True
    assert result["null_dimensions"] == ["urgency"]
    urgency = next(item for item in result["breakdown"] if item["dimension_key"] == "urgency")
    assert urgency["points"] == 0 and urgency["counted"] is True


def test_null_policy_skip_renormalises_the_remaining_weights() -> None:
    levels: dict[str, int | None] = dict.fromkeys(DIMENSION_KEYS, 5)
    levels["source_quality"] = None
    result = compute_lead_score(levels, card(source_quality="skip"))
    # every counted dimension is 100 points -> 100 regardless of the dropped weight
    assert result["score"] == 100
    assert result["incomplete"] is True
    skipped = next(item for item in result["breakdown"] if item["dimension_key"] == "source_quality")
    assert skipped["counted"] is False


def test_disabled_dimension_takes_no_part() -> None:
    rules = card()
    rules["source_quality"]["enabled"] = False
    result = compute_lead_score(dict.fromkeys(DIMENSION_KEYS, 3), rules)
    assert result["score"] == 50
    disabled = next(item for item in result["breakdown"] if item["dimension_key"] == "source_quality")
    assert disabled["counted"] is False


def test_level_validation() -> None:
    for bad in (0, 6, -1, 2.5, True, "3", [3]):
        levels: dict[str, object] = dict.fromkeys(DIMENSION_KEYS, 3)
        levels["urgency"] = bad
        with pytest.raises(InvalidLevelError):
            compute_lead_score(levels, card())


def test_unknown_and_missing_dimensions_are_rejected() -> None:
    with pytest.raises(UnknownDimensionError):
        compute_lead_score({"team_vibe": 3}, card())
    incomplete_card = card()
    incomplete_card.pop("urgency")
    with pytest.raises(MissingDimensionError):
        compute_lead_score(dict.fromkeys(DIMENSION_KEYS, 3), incomplete_card)


def test_same_input_same_score_is_reproducible() -> None:
    levels = {"industry_fit": 4, "need_clarity": 2, "scale_fit": 5, "urgency": 3, "decision_access": 1, "source_quality": 4}
    first = compute_lead_score(levels, card())
    for _ in range(25):
        assert compute_lead_score(levels, card())["score"] == first["score"]


def test_save_rejects_weights_that_do_not_total_100(session: Session) -> None:
    for delta in (-1, 1, -100, +100):
        weights = dict(DEFAULT_WEIGHTS)
        weights["industry_fit"] += delta
        with pytest.raises(WeightSumError):
            save_scorecard(session, ORG, weights)
    assert session.query(ScorecardRow).count() == 0


def test_save_rejects_missing_unknown_or_out_of_range_dimensions(session: Session) -> None:
    missing = dict(DEFAULT_WEIGHTS)
    missing.pop("urgency")
    with pytest.raises(MissingDimensionError):
        save_scorecard(session, ORG, missing)
    with pytest.raises(UnknownDimensionError):
        save_scorecard(session, ORG, {**DEFAULT_WEIGHTS, "team_vibe": 0})
    with pytest.raises(WeightSumError):
        save_scorecard(session, ORG, {**DEFAULT_WEIGHTS, "industry_fit": 125, "source_quality": -15})
    assert session.query(ScorecardRow).count() == 0


def test_scorecard_versions_increase_and_are_scoped_to_the_org(session: Session) -> None:
    assert save_scorecard(session, ORG, DEFAULT_WEIGHTS) == 1
    assert save_scorecard(session, ORG, {**DEFAULT_WEIGHTS, "industry_fit": 30, "source_quality": 5}) == 2
    other = uuid.UUID("00000000-0000-0000-0000-0000000f0002")
    assert save_scorecard(session, other, DEFAULT_WEIGHTS) == 1
    assert load_scorecard(session, other, 2) == {}


def test_seed_default_scorecard_is_idempotent(session: Session) -> None:
    assert seed_default_scorecard(session, ORG) == 1
    assert seed_default_scorecard(session, ORG) == 1
    card_v1 = load_scorecard(session, ORG, 1)
    assert {key: rule["weight"] for key, rule in card_v1.items()} == DEFAULT_WEIGHTS


def test_scoring_without_a_scorecard_is_a_clear_error(session: Session) -> None:
    with pytest.raises(NoScorecardError):
        require_scorecard(session, ORG, None)


def test_score_lead_stores_computed_and_raw_separately(session: Session) -> None:
    seed_default_scorecard(session, ORG)
    raw = {"model": "mock-llm", "dimensions": [{"dimension_key": key, "level": 4} for key in DIMENSION_KEYS]}
    result = score_lead(session, ORG, uuid.uuid4(), dict.fromkeys(DIMENSION_KEYS, 4), raw=raw)
    assert result["score"] == 75 and result["grade"] == "B"
    assert result["scorecard_version"] == 1
    assert set(result) >= {"score", "grade", "breakdown", "scorecard_version", "incomplete"}
