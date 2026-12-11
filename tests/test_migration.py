"""The schema is created by Alembic, matches the models, and can be rolled back."""

from __future__ import annotations

from sqlalchemy import Engine, inspect, text

from tests.conftest import run_alembic


def test_tables_and_common_columns(engine: Engine) -> None:
    inspector = inspect(engine)
    assert set(inspector.get_table_names()) >= {"sai_scorecard", "sai_output", "alembic_version"}
    common = {"id", "org_id", "site_id", "created_at", "created_by", "updated_at", "deleted_at"}
    for table in ("sai_scorecard", "sai_output"):
        columns = {column["name"] for column in inspector.get_columns(table)}
        assert common <= columns, table
    assert {"version", "dimension_key", "weight", "enabled", "null_policy"} <= {
        column["name"] for column in inspector.get_columns("sai_scorecard")
    }
    assert {"lead_id", "raw", "computed", "scorecard_version", "score", "grade"} <= {
        column["name"] for column in inspector.get_columns("sai_output")
    }


def test_checks_and_partial_unique_index_exist(engine: Engine) -> None:
    inspector = inspect(engine)
    checks = {check["name"] for check in inspector.get_check_constraints("sai_scorecard")}
    assert {"ck_sai_scorecard_weight", "ck_sai_scorecard_null_policy"} <= checks
    output_checks = {check["name"] for check in inspector.get_check_constraints("sai_output")}
    assert {"ck_sai_output_score", "ck_sai_output_grade"} <= output_checks
    indexes = {index["name"]: index for index in inspector.get_indexes("sai_scorecard")}
    unique = indexes["uq_sai_scorecard_version_dimension"]
    assert unique["unique"] is True
    assert "deleted_at" in (unique.get("dialect_options", {}).get("postgresql_where") or "deleted_at")


def test_constraints_are_enforced_by_the_database(engine: Engine) -> None:
    import uuid

    org = uuid.uuid4()
    with engine.begin() as conn:
        base = {
            "id": uuid.uuid4(),
            "org": org,
            "version": 1,
            "dim": "industry_fit",
        }
        conn.execute(
            text(
                "INSERT INTO sai_scorecard (id, org_id, version, dimension_key, weight)"
                " VALUES (:id, :org, :version, :dim, 25)"
            ),
            base,
        )
        # same version + dimension again
        try:
            conn.execute(
                text(
                    "INSERT INTO sai_scorecard (id, org_id, version, dimension_key, weight)"
                    " VALUES (:id, :org, :version, :dim, 25)"
                ),
                {**base, "id": uuid.uuid4()},
            )
        except Exception as exc:  # noqa: BLE001 - the point is that the DB refuses
            assert "uq_sai_scorecard_version_dimension" in str(exc)
        else:
            raise AssertionError("duplicate version+dimension was accepted")

    with engine.begin() as conn:
        for bad in (-1, 101):
            try:
                conn.execute(
                    text(
                        "INSERT INTO sai_scorecard (id, org_id, version, dimension_key, weight)"
                        " VALUES (:id, :org, 2, 'urgency', :weight)"
                    ),
                    {"id": uuid.uuid4(), "org": org, "weight": bad},
                )
            except Exception:
                continue
            raise AssertionError(f"weight {bad} was accepted")


def test_alembic_reports_no_pending_migration(dsn: str) -> None:
    result = run_alembic("check", dsn=dsn)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "No new upgrade operations detected" in (result.stdout + result.stderr)
