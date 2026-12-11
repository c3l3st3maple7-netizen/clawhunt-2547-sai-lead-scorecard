"""Deterministic lead scoring (S5-SAI-013).

The AI only supplies a level per dimension; the score is always computed here from a
stored, versioned scorecard, so the same input and the same scorecard version always
yield the same score.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

DIMENSION_KEYS: tuple[str, ...] = (
    "industry_fit",
    "need_clarity",
    "scale_fit",
    "urgency",
    "decision_access",
    "source_quality",
)

DEFAULT_WEIGHTS: dict[str, int] = {
    "industry_fit": 25,
    "need_clarity": 20,
    "scale_fit": 15,
    "urgency": 15,
    "decision_access": 15,
    "source_quality": 10,
}

DIMENSION_LABELS: dict[str, str] = {
    "industry_fit": "行业匹配",
    "need_clarity": "需求清晰度",
    "scale_fit": "规模匹配",
    "urgency": "紧迫度",
    "decision_access": "决策可达性",
    "source_quality": "线索来源质量",
}

# level 1-5 -> points
LEVEL_POINTS: dict[int, int] = {1: 0, 2: 25, 3: 50, 4: 75, 5: 100}

# grade floors, highest first
GRADE_FLOORS: tuple[tuple[str, int], ...] = (("A", 80), ("B", 60), ("C", 40), ("D", 0))

NULL_POLICIES: tuple[str, ...] = ("zero", "skip")
WEIGHT_SUM = 100


class ScorecardError(ValueError):
    """A scorecard or dimension payload that must be rejected with 422."""

    code = "SCORECARD_INVALID"


class WeightSumError(ScorecardError):
    """The enabled weights of a scorecard do not add up to 100."""

    code = "WEIGHT_SUM_INVALID"


class UnknownDimensionError(ScorecardError):
    code = "UNKNOWN_DIMENSION"


class MissingDimensionError(ScorecardError):
    code = "MISSING_DIMENSION"


class InvalidLevelError(ScorecardError):
    code = "INVALID_LEVEL"


class InvalidNullPolicyError(ScorecardError):
    code = "INVALID_NULL_POLICY"


class NoScorecardError(ScorecardError):
    code = "SCORECARD_NOT_FOUND"


def grade_for(score: int) -> str:
    """A >= 80, B 60-79, C 40-59, D < 40."""
    for grade, floor in GRADE_FLOORS:
        if score >= floor:
            return grade
    return "D"


def parse_level(value: Any, dimension_key: str) -> int | None:
    """Accept an integer 1-5 or None; reject bools, numeric strings and anything else."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise InvalidLevelError(f"{dimension_key}: level {value!r} must be an integer 1-5 or null")
    if value not in LEVEL_POINTS:
        raise InvalidLevelError(f"{dimension_key}: level {value!r} is outside 1-5")
    return value


def round_half_up(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def compute_lead_score(
    dimensions: Mapping[str, Any],
    scorecard: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    """Score one lead against one scorecard version.

    ``dimensions`` maps dimension_key -> level (1-5) or None.
    ``scorecard`` maps dimension_key -> {weight, enabled, null_policy}.

    * level 1-5 -> 0/25/50/75/100 points
    * score = round_half_up(sum(points * weight) / sum(weights counted)), i.e. 0-100
    * a null level is scored by its null_policy: ``zero`` counts 0 points and keeps the
      weight in the denominator, ``skip`` drops the dimension from both sides so the
      remaining weights are renormalised
    * any null level sets ``incomplete`` true and is listed in ``null_dimensions``
    * disabled dimensions take no part in the score
    """
    unknown = sorted(set(dimensions) - set(DIMENSION_KEYS))
    if unknown:
        raise UnknownDimensionError(f"unknown dimensions: {unknown}")

    breakdown: list[dict[str, Any]] = []
    null_dimensions: list[str] = []
    numerator = 0
    denominator = 0

    for key in DIMENSION_KEYS:
        rule = scorecard.get(key)
        if rule is None:
            raise MissingDimensionError(f"scorecard has no rule for {key}")
        weight = rule["weight"]
        if isinstance(weight, bool) or not isinstance(weight, int) or not 0 <= weight <= 100:
            raise WeightSumError(f"{key}: weight {weight!r} must be an integer 0-100")
        enabled = bool(rule.get("enabled", True))
        policy = str(rule.get("null_policy", "zero"))
        if policy not in NULL_POLICIES:
            raise InvalidNullPolicyError(f"{key}: null_policy {policy!r} is not one of {NULL_POLICIES}")

        level = parse_level(dimensions.get(key), key)
        if not enabled:
            breakdown.append(
                {
                    "dimension_key": key,
                    "dimension_label": DIMENSION_LABELS[key],
                    "level": level,
                    "points": None,
                    "weight": weight,
                    "contribution": 0.0,
                    "counted": False,
                    "null_policy": policy,
                }
            )
            continue

        if level is None:
            null_dimensions.append(key)
            counted = policy == "zero"
            points: int | None = 0 if counted else None
        else:
            counted = True
            points = LEVEL_POINTS[level]

        if counted:
            denominator += weight
            numerator += (points or 0) * weight

        breakdown.append(
            {
                "dimension_key": key,
                "dimension_label": DIMENSION_LABELS[key],
                "level": level,
                "points": points,
                "weight": weight,
                "contribution": 0.0,
                "counted": counted,
                "null_policy": policy,
            }
        )

    if denominator <= 0:
        raise WeightSumError("no dimension contributes to the score (weights or levels are empty)")

    for item in breakdown:
        if item["counted"]:
            item["contribution"] = round((item["points"] or 0) * item["weight"] / denominator, 2)

    score = min(100, max(0, round_half_up(Decimal(numerator) / Decimal(denominator))))
    return {
        "score": score,
        "grade": grade_for(score),
        "breakdown": breakdown,
        "incomplete": bool(null_dimensions),
        "null_dimensions": null_dimensions,
        "weight_sum": denominator,
    }
