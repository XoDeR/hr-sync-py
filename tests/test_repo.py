from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import psycopg
import pytest

from hrsync.db import repo
from hrsync.db.connection import transaction
from hrsync.domain.models import SfEmployee
from hrsync.domain.records import Employee


def _emp(raw: dict[str, Any], **over: Any) -> Employee:
    return replace(SfEmployee.model_validate(raw).to_employee(), **over)


def test_upsert_insert_then_noop_then_update(
    db: psycopg.Connection, raw_employee: dict[str, Any]
) -> None:
    e = _emp(raw_employee)
    assert repo.upsert_many(db, [e]) == (["E00001"], [])
    assert repo.upsert_many(db, [e]) == ([], [])  # idempotent: nothing changed
    e2 = replace(e, contract_hours=Decimal("32"))
    assert repo.upsert_many(db, [e2]) == (["E00001"], [])
    (count,) = db.execute("SELECT count(*) FROM employee").fetchone()  # type: ignore[misc]
    assert count == 1
    assert repo.get_employees(db, ["E00001"])[0].contract_hours == Decimal("32.00")


def test_bad_row_does_not_sink_batch(db: psycopg.Connection, raw_employee: dict[str, Any]) -> None:
    good = _emp(raw_employee)
    bad = _emp(raw_employee, employee_id="E2", contract_hours=Decimal("99999"))  # numeric overflow
    changed, failed = repo.upsert_many(db, [good, bad])
    assert changed == ["E00001"]
    assert [f[0].employee_id for f in failed] == ["E2"]
    (count,) = db.execute("SELECT count(*) FROM employee").fetchone()  # type: ignore[misc]
    assert count == 1


def test_watermark_roundtrip(db: psycopg.Connection) -> None:
    assert repo.read_watermark(db, "sf") is None
    t = datetime(2024, 5, 1, tzinfo=UTC)
    repo.write_watermark(db, "sf", t)
    repo.write_watermark(db, "sf", t.replace(day=2))
    assert repo.read_watermark(db, "sf") == t.replace(day=2)


def test_sync_run_lifecycle(db: psycopg.Connection) -> None:
    now = datetime(2024, 5, 1, tzinfo=UTC)
    repo.start_run(db, "r1", "full", now)
    repo.finish_run(db, "r1", status="success", finished_at=now, extracted=3, loaded=2, rejected=1)
    runs = repo.list_runs(db)
    assert runs[0]["run_id"] == "r1"
    assert (runs[0]["extracted"], runs[0]["loaded"], runs[0]["rejected"]) == (3, 2, 1)


def test_transaction_rolls_back_on_error(test_dsn: str, db: psycopg.Connection) -> None:
    now = datetime(2024, 5, 1, tzinfo=UTC)
    with pytest.raises(RuntimeError), transaction(test_dsn) as conn:
        repo.start_run(conn, "r-rollback", "full", now)
        raise RuntimeError("boom")
    assert db.execute("SELECT count(*) FROM sync_run").fetchone() == (0,)
    with transaction(test_dsn) as conn:
        repo.start_run(conn, "r-commit", "full", now)
    assert db.execute("SELECT count(*) FROM sync_run").fetchone() == (1,)


def test_sql_injection_is_inert(db: psycopg.Connection, raw_employee: dict[str, Any]) -> None:
    e = _emp(raw_employee, last_name="x'); DROP TABLE employee;--")
    repo.upsert_many(db, [e])
    assert repo.get_employees(db, ["E00001"])[0].last_name.startswith("x')")
