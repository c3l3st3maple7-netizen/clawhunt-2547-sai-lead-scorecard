"""The demo is reproducible: these exact grade counts come out of the fictive 240 leads."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import sessionmaker

from scripts.demo import NAMESPACE, REVISION, levels_for, run

ORG = uuid.UUID("00000000-0000-0000-0000-0000000f0001")

EXPECTED_BEFORE = {"A": 5, "B": 50, "C": 99, "D": 46}
EXPECTED_AFTER = {"A": 7, "B": 57, "C": 89, "D": 47}


@pytest.fixture
def demo_engine(engine: Engine) -> Engine:
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE sai_output, sai_scorecard"))
    return engine


def test_levels_are_deterministic() -> None:
    first, state = levels_for(0, 20261211)
    second, _ = levels_for(0, 20261211)
    assert first == second
    assert len(first) == 6 and state != 20261211
    nulls = [index for index in range(240) if levels_for(index, 20261211)[0]["source_quality"] is None]
    assert nulls == list(range(3, 240, 17))


def test_demo_reproduces_the_documented_counts(demo_engine: Engine) -> None:
    result = run(sessionmaker(bind=demo_engine, expire_on_commit=False), ORG, leads=240)
    assert result["seeded_version"] == 1
    assert result["revision_version"] == 2
    before = result["before"]
    after = result["after"]
    assert before["counts"] == EXPECTED_BEFORE
    assert after["counts"] == EXPECTED_AFTER
    assert before["sample_size"] == after["sample_size"] == 200
    assert before["total"] == before["sample_size"] == sum(EXPECTED_BEFORE.values())
    assert after["total"] == after["sample_size"] == sum(EXPECTED_AFTER.values())
    assert result["output_rows"] == 240
    assert result["output_versions"] == [1, 1]  # every stored score still belongs to v1
    assert after["weights"] == REVISION
    assert uuid.UUID("6f1c2a10-2547-4c5a-9d2e-000000000001") == NAMESPACE
