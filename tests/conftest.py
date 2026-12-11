from __future__ import annotations

import os
import subprocess
import sys
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.api import create_app

ROOT = Path(__file__).resolve().parents[1]
ORG = uuid.UUID("00000000-0000-0000-0000-0000000f0001")
OTHER_ORG = uuid.UUID("00000000-0000-0000-0000-0000000f0002")


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "db: needs PostgreSQL (PIC_TEST_DSN)")


def run_alembic(*args: str, dsn: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "DATABASE_URL": dsn, "PIC_TEST_DSN": dsn}
    return subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(ROOT / "alembic.ini"), *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.fixture(scope="session")
def dsn() -> str:
    value = os.environ.get("PIC_TEST_DSN")
    if not value:
        pytest.skip("PIC_TEST_DSN not set: run scripts/test.sh for a real PostgreSQL 16")
    return value


@pytest.fixture(scope="session")
def migrated(dsn: str) -> str:
    """Build the schema from nothing with Alembic: downgrade base -> upgrade head."""
    for args in (("downgrade", "base"), ("upgrade", "head")):
        result = run_alembic(*args, dsn=dsn)
        if result.returncode != 0:
            pytest.fail(f"alembic {' '.join(args)} failed:\n{result.stdout}\n{result.stderr}")
    return dsn


@pytest.fixture(scope="session")
def engine(migrated: str) -> Iterator[Engine]:
    eng = create_engine(migrated, future=True)
    yield eng
    eng.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE sai_output, sai_scorecard"))
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as s:
        yield s


@pytest.fixture
def other_session(engine: Engine) -> Iterator[Session]:
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as s:
        yield s


@pytest.fixture
def client(engine: Engine) -> Iterator[TestClient]:
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE sai_output, sai_scorecard"))
    factory = sessionmaker(bind=engine, expire_on_commit=False)

    def get_session() -> Iterator[Session]:
        with factory() as s:
            yield s

    with TestClient(create_app(get_session)) as test_client:
        yield test_client
