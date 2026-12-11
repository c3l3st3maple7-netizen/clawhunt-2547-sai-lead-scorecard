"""Data-safety checks: fictive data only, no outbound third-party SDK, no secrets in code."""

from __future__ import annotations

import re
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"

FORBIDDEN_IMPORTS = (
    "requests",
    "httpx",
    "aiohttp",
    "urllib3",
    "openai",
    "anthropic",
    "boto3",
    "google.cloud",
    "sentry_sdk",
    "mixpanel",
    "segment",
    "datadog",
)


def test_app_has_no_outbound_http_or_foreign_sdk() -> None:
    for path in APP.rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        for name in FORBIDDEN_IMPORTS:
            assert not re.search(rf"^\s*(import|from)\s+{re.escape(name)}\b", source, re.MULTILINE), f"{path}: {name}"


def test_no_real_personal_data_patterns() -> None:
    phone = re.compile(r"(?<!\d)01[016789]-?\d{3,4}-?\d{4}(?!\d)")
    email = re.compile(r"[\w.+-]+@(?!example\.(com|org)|clawhunt)[\w-]+\.[a-z]{2,}", re.IGNORECASE)
    rrn = re.compile(r"(?<!\d)\d{6}-\d{7}(?!\d)")
    for path in list(APP.rglob("*.py")) + list((Path(__file__).resolve().parents[1] / "alembic").rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        for pattern in (phone, email, rrn):
            assert not pattern.search(source), f"{path}: {pattern.pattern}"


def test_no_hardcoded_dsn_or_api_key() -> None:
    pattern = re.compile(r"(postgresql(?:\+\w+)?://[^\s\"']+:[^\s\"'@]+@|sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,})")
    for path in APP.rglob("*.py"):
        assert not pattern.search(path.read_text(encoding="utf-8")), path


def test_configuration_comes_from_the_environment_only() -> None:
    db_source = (APP / "db.py").read_text(encoding="utf-8")
    assert "os.environ" in db_source
    assert "DATABASE_URL" in db_source
    scoring_source = (APP / "scoring.py").read_text(encoding="utf-8")
    assert "os.environ" not in scoring_source  # the scoring function depends on its arguments only
    assert "datetime" not in scoring_source  # no clock: same input, same score
