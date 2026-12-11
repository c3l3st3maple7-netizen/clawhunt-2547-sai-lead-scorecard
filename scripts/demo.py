"""End-to-end demo on fictive data: seed the default card, score 240 leads, simulate a revision.

    export DATABASE_URL=postgresql+psycopg://... ; python -m app.seed --org <uuid>
    python scripts/demo.py --org <uuid>

Everything is deterministic (uuid5 + a fixed LCG), no real person or company is involved.
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text

from app.db import make_engine, make_session_factory
from app.scoring import DEFAULT_WEIGHTS, DIMENSION_KEYS
from app.service import save_scorecard, score_lead, seed_default_scorecard, simulate

NAMESPACE = uuid.UUID("6f1c2a10-2547-4c5a-9d2e-000000000001")


def lcg(seed: int) -> int:
    return (1103515245 * seed + 12345) % (2**31)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--org", required=True)
    parser.add_argument("--leads", type=int, default=240)
    args = parser.parse_args()
    org = uuid.UUID(args.org)
    factory = make_session_factory(make_engine())

    with factory() as session:
        version = seed_default_scorecard(session, org)
        state = 20261211
        for index in range(args.leads):
            levels = {}
            for key in DIMENSION_KEYS:
                state = lcg(state)
                levels[key] = state % 5 + 1  # 1-5, deterministic
            if index % 17 == 3:
                levels["source_quality"] = None  # some leads arrive with a missing dimension
            score_lead(session, org, uuid.uuid5(NAMESPACE, str(index)), levels)
        session.commit()

        base = simulate(session, org, version)
        revision = {"industry_fit": 30, "need_clarity": 25, "scale_fit": 15, "urgency": 10, "decision_access": 10, "source_quality": 10}
        new_version = save_scorecard(session, org, revision)
        session.commit()
        after = simulate(session, org, new_version)
        history = session.execute(
            text(
                "SELECT count(*), min(scorecard_version), max(scorecard_version) FROM sai_output WHERE org_id = :org"
            ),
            {"org": org},
        ).one()

    print(json.dumps({"seeded_version": version, "default_weights": DEFAULT_WEIGHTS}, ensure_ascii=False))
    print(json.dumps({"before": base, "after": after}, ensure_ascii=False, indent=1))
    print(f"sai_output rows={history[0]} versions={history[1]}..{history[2]} (history kept, nothing recomputed)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
