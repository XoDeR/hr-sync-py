import logging
from collections.abc import Sequence
from dataclasses import astuple
from datetime import datetime
from typing import Any

import psycopg
from psycopg.rows import dict_row

from hrsync.domain.records import Employee

logger = logging.getLogger(__name__)

COLUMNS = (
    "employee_id, valid_from, first_name, last_name, email, store_id, role, status, "
    "contract_type, contract_hours, hourly_rate, start_date, end_date, last_modified"
)
_PLACEHOLDERS = ", ".join(["%s"] * 14)
# Only touch (and report) a row when something actually differs: re-runs change nothing.
UPSERT_SQL = f"""
INSERT INTO employee ({COLUMNS}) VALUES ({_PLACEHOLDERS})
ON CONFLICT (employee_id, valid_from) DO UPDATE SET
    first_name = EXCLUDED.first_name, last_name = EXCLUDED.last_name,
    email = EXCLUDED.email, store_id = EXCLUDED.store_id, role = EXCLUDED.role,
    status = EXCLUDED.status, contract_type = EXCLUDED.contract_type,
    contract_hours = EXCLUDED.contract_hours, hourly_rate = EXCLUDED.hourly_rate,
    start_date = EXCLUDED.start_date, end_date = EXCLUDED.end_date,
    last_modified = EXCLUDED.last_modified, updated_at = now()
WHERE (employee.first_name, employee.last_name, employee.email, employee.store_id,
       employee.role, employee.status, employee.contract_type, employee.contract_hours,
       employee.hourly_rate, employee.start_date, employee.end_date, employee.last_modified)
  IS DISTINCT FROM
      (EXCLUDED.first_name, EXCLUDED.last_name, EXCLUDED.email, EXCLUDED.store_id,
       EXCLUDED.role, EXCLUDED.status, EXCLUDED.contract_type, EXCLUDED.contract_hours,
       EXCLUDED.hourly_rate, EXCLUDED.start_date, EXCLUDED.end_date, EXCLUDED.last_modified)
RETURNING employee_id
"""  # noqa: S608 - constants only, values are bound parameters


def _row(e: Employee) -> tuple[Any, ...]:
    return astuple(e)


def _upsert_batch(conn: psycopg.Connection, batch: Sequence[Employee]) -> list[str]:
    changed: list[str] = []
    with conn.cursor() as cur:
        cur.executemany(UPSERT_SQL, [_row(e) for e in batch], returning=True)
        while True:
            row = cur.fetchone()
            if row is not None:
                changed.append(row[0])
            if not cur.nextset():
                break
    return changed


def upsert_many(
    conn: psycopg.Connection, batch: Sequence[Employee]
) -> tuple[list[str], list[tuple[Employee, str]]]:
    """Upsert a batch. Returns (ids of rows inserted/changed, rows that failed with a reason).

    The batch runs inside a savepoint. If the database rejects it (constraint violation,
    bad value), it falls back to row by row so one bad row does not sink the batch.
    """
    try:
        with conn.transaction():
            changed = _upsert_batch(conn, batch)
    except (psycopg.errors.IntegrityError, psycopg.errors.DataError) as exc:
        logger.warning(
            "batch failed, falling back to row-by-row", extra={"error": type(exc).__name__}
        )
        changed = []
        failed: list[tuple[Employee, str]] = []
        for emp in batch:
            try:
                with conn.transaction():
                    changed.extend(_upsert_batch(conn, [emp]))
            except (psycopg.errors.IntegrityError, psycopg.errors.DataError) as row_exc:
                failed.append((emp, type(row_exc).__name__))
        return changed, failed
    else:
        return changed, []


def read_watermark(conn: psycopg.Connection, source: str) -> datetime | None:
    row = conn.execute("SELECT value FROM watermark WHERE source = %s", (source,)).fetchone()
    return row[0] if row else None


def write_watermark(conn: psycopg.Connection, source: str, value: datetime) -> None:
    conn.execute(
        "INSERT INTO watermark (source, value) VALUES (%s, %s) "
        "ON CONFLICT (source) DO UPDATE SET value = EXCLUDED.value, updated_at = now()",
        (source, value),
    )


def start_run(conn: psycopg.Connection, run_id: str, mode: str, started_at: datetime) -> None:
    conn.execute(
        "INSERT INTO sync_run (run_id, mode, started_at, status) VALUES (%s, %s, %s, 'running')",
        (run_id, mode, started_at),
    )


def finish_run(
    conn: psycopg.Connection,
    run_id: str,
    *,
    status: str,
    finished_at: datetime,
    extracted: int,
    loaded: int,
    rejected: int,
    pushed: int = 0,
    failed: int = 0,
) -> None:
    conn.execute(
        "UPDATE sync_run SET status=%s, finished_at=%s, extracted=%s, loaded=%s, rejected=%s, "
        "pushed=%s, failed=%s WHERE run_id=%s",
        (status, finished_at, extracted, loaded, rejected, pushed, failed, run_id),
    )


def list_runs(conn: psycopg.Connection, limit: int = 50) -> list[dict[str, Any]]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT * FROM sync_run ORDER BY started_at DESC LIMIT %s", (limit,))
        return cur.fetchall()


def get_employees(conn: psycopg.Connection, ids: Sequence[str]) -> list[Employee]:
    """Current (latest valid_from) rows for the given employee ids."""
    if not ids:
        return []
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT DISTINCT ON (employee_id) {COLUMNS} FROM employee "  # noqa: S608
            "WHERE employee_id = ANY(%s) ORDER BY employee_id, valid_from DESC",
            (list(ids),),
        )
        return [Employee(*r) for r in cur.fetchall()]