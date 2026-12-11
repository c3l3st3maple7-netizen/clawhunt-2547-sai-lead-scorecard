"""End-to-end demo on fictive data: seed the default card, score 240 leads, simulate a revision.

    export DATABASE_URL=postgresql+psycopg://... ; python -m alembic upgrade head
    python scripts/demo.py --org <uuid>

Everything is deterministic (uuid5 + a fixed LCG), no real person or company is involved, and
`tests/test_demo.py` asserts the exact grade counts printed here.
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.db import make_engine, make_session_factory
from app.scoring import DIMENSION_KEYS
from app.service import save_scorecard, score_lead, seed_default_scorecard, simulate

NAMESPACE = uuid.UUID("6f1c2a10-2547-4c5a-9d2e-000000000001")
SEED = 20261211
REVISION = {
    "industry_fit": 30,
    "need_clarity": 25,
    "scale_fit": 15,
    "urgency": 10,
    "decision_access": 10,
    "source_quality": 10,
}


def lcg(seed: int) -> int:
    return (1103515245 * seed + 12345) % (2**31)


def levels_for(index: int, state: int) -> tuple[dict[str, int | None], int]:
    """Six levels for lead `index`: fixed LCG walk, every 17th lead misses source_quality."""
    levels: dict[str, int | None] = {}
    for key in DIMENSION_KEYS:
        state = lcg(state)
        levels[key] = state % 5 + 1
    if index % 17 == 3:
        levels["source_quality"] = None
    return levels, state


def run(factory: sessionmaker[Session], org: uuid.UUID, leads: int = 240) -> dict[str, Any]:
    with factory() as session:
        version = seed_default_scorecard(session, org)
        state = SEED
        for index in range(leads):
            levels, state = levels_for(index, state)
            score_lead(session, org, uuid.uuid5(NAMESPACE, str(index)), levels)
        session.commit()

        before = simulate(session, org, version)
        new_version = save_scorecard(session, org, REVISION)
        session.commit()
        after = simulate(session, org, new_version)
        rows = session.execute(
            text("SELECT count(*), min(scorecard_version), max(scorecard_version) FROM sai_output WHERE org_id = :org"),
            {"org": org},
        ).one()
    assert sum(before["counts"].values()) == before["sample_size"]
    assert sum(after["counts"].values()) == after["sample_size"]
    return {
        "seeded_version": version,
        "revision_version": new_version,
        "before": before,
        "after": after,
        "output_rows": rows[0],
        "output_versions": [rows[1], rows[2]],
        "revision_weights": REVISION,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--org", required=True)
    parser.add_argument("--leads", type=int, default=240)
    args = parser.parse_args()
    result = run(make_session_factory(make_engine()), uuid.UUID(args.org), args.leads)
    print(json.dumps(result, ensure_ascii=False, indent=1))
    print(
        f"sai_output rows={result['output_rows']} versions={result['output_versions'][0]}.."
        f"{result['output_versions'][1]} (history kept, nothing recomputed)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
