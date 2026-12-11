"""ASGI entry point: `uvicorn app.main:app`.

DATABASE_URL must point at a PostgreSQL 16 database with the migrations applied
(`alembic upgrade head`).
"""

from __future__ import annotations

from .api import create_app
from .db import make_engine, make_session_factory, session_dependency

_engine = make_engine()
app = create_app(session_dependency(make_session_factory(_engine)))
