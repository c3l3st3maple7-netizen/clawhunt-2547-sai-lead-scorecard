"""Install the default scorecard for one org.

    python -m app.seed --org 00000000-0000-0000-0000-0000000f0001

Idempotent: an org that already has a scorecard keeps it. The same thing is reachable at
POST /api/sai/scorecards/seed.
"""

from __future__ import annotations

import argparse
import uuid

from .db import make_engine, make_session_factory
from .service import seed_default_scorecard


def main() -> int:
    parser = argparse.ArgumentParser(description="seed the default lead scorecard")
    parser.add_argument("--org", required=True, help="org_id (UUID)")
    args = parser.parse_args()
    org_id = uuid.UUID(args.org)
    factory = make_session_factory(make_engine())
    with factory() as session:
        version = seed_default_scorecard(session, org_id)
        session.commit()
    print(f"sai_scorecard: org={org_id} version={version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
