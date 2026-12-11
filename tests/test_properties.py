"""AC2: property tests — score always 0-100, and never drops when a level rises."""

from __future__ import annotations

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from app.scoring import DEFAULT_WEIGHTS, DIMENSION_KEYS, compute_lead_score, grade_for

LEVEL = st.integers(min_value=1, max_value=5)
SIX_LEVELS = st.lists(LEVEL, min_size=6, max_size=6)


def normalise(raw: list[int]) -> dict[str, int]:
    """Turn six arbitrary non-negative ints into six weights that total exactly 100."""
    total = sum(raw)
    if total == 0:
        return dict.fromkeys(DIMENSION_KEYS, 0) | {"industry_fit": 100}
    scaled = [value * 100 // total for value in raw]
    remainder = 100 - sum(scaled)
    order = sorted(range(6), key=lambda index: (raw[index] * 100) % total, reverse=True)
    for index in order[:remainder]:
        scaled[index] += 1
    return dict(zip(DIMENSION_KEYS, scaled, strict=True))


def card_for(weights: dict[str, int]) -> dict[str, dict[str, object]]:
    return {key: {"weight": weights[key], "enabled": True, "null_policy": "zero"} for key in DIMENSION_KEYS}


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(values=SIX_LEVELS, raise_index=st.integers(min_value=0, max_value=5))
def test_ac2_range_and_monotonic_with_default_weights(values: list[int], raise_index: int) -> None:
    levels = dict(zip(DIMENSION_KEYS, values, strict=True))
    result = compute_lead_score(levels, card_for(DEFAULT_WEIGHTS))
    assert 0 <= result["score"] <= 100
    assert isinstance(result["score"], int)
    assert result["grade"] == grade_for(result["score"])
    assert result["incomplete"] is False

    key = DIMENSION_KEYS[raise_index]
    if levels[key] < 5:
        raised = dict(levels, **{key: levels[key] + 1})
        assert compute_lead_score(raised, card_for(DEFAULT_WEIGHTS))["score"] >= result["score"]


@settings(max_examples=250, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(raw_weights=st.lists(st.integers(min_value=0, max_value=1000), min_size=6, max_size=6), values=SIX_LEVELS)
def test_ac2_holds_for_every_scorecard_that_totals_100(raw_weights: list[int], values: list[int]) -> None:
    weights = normalise(raw_weights)
    assert sum(weights.values()) == 100
    card = card_for(weights)
    levels = dict(zip(DIMENSION_KEYS, values, strict=True))
    result = compute_lead_score(levels, card)
    assert 0 <= result["score"] <= 100
    for key in DIMENSION_KEYS:
        if levels[key] < 5:
            raised = dict(levels, **{key: levels[key] + 1})
            assert compute_lead_score(raised, card)["score"] >= result["score"], key


@settings(max_examples=200, deadline=None)
@given(values=SIX_LEVELS, null_index=st.integers(min_value=0, max_value=5), raise_index=st.integers(min_value=0, max_value=5))
def test_ac2_also_holds_with_missing_dimensions(values: list[int], null_index: int, raise_index: int) -> None:
    levels: dict[str, int | None] = dict(zip(DIMENSION_KEYS, values, strict=True))
    levels[DIMENSION_KEYS[null_index]] = None
    card = card_for(DEFAULT_WEIGHTS)
    result = compute_lead_score(levels, card)
    assert 0 <= result["score"] <= 100
    assert result["incomplete"] is True

    key = DIMENSION_KEYS[raise_index]
    current = levels[key]
    if current is not None and current < 5:
        raised: dict[str, int | None] = dict(levels)
        raised[key] = current + 1
        assert compute_lead_score(raised, card)["score"] >= result["score"]


@settings(max_examples=100, deadline=None)
@given(values=SIX_LEVELS)
def test_extremes_are_exact(values: list[int]) -> None:
    card = card_for(DEFAULT_WEIGHTS)
    assert compute_lead_score(dict.fromkeys(DIMENSION_KEYS, 5), card)["score"] == 100
    assert compute_lead_score(dict.fromkeys(DIMENSION_KEYS, 1), card)["score"] == 0
    assert compute_lead_score(dict.fromkeys(DIMENSION_KEYS, 3), card)["score"] == 50
    levels = dict(zip(DIMENSION_KEYS, values, strict=True))
    first = compute_lead_score(levels, card)
    assert compute_lead_score(dict(levels), card) == first  # deterministic: no clock, no randomness
