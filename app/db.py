"""Database wiring: one engine, one session factory, configuration from the environment only."""

from __future__ import annotations

import os
from collections.abc import Iterator

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker


def database_url() -> str:
    """DSN from DATABASE_URL (production) or PIC_TEST_DSN (tests); never hard-coded."""
    url = os.environ.get("DATABASE_URL") or os.environ.get("PIC_TEST_DSN")
    if not url:
        raise RuntimeError("DATABASE_URL is not set")
    return url


def make_engine(url: str | None = None, **kwargs: object) -> Engine:
    return create_engine(url or database_url(), pool_pre_ping=True, future=True, **kwargs)


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)


def session_dependency(factory: sessionmaker[Session]) -> callable:  # type: ignore[valid-type]
    def get_session() -> Iterator[Session]:
        with factory() as session:
            yield session

    return get_session
