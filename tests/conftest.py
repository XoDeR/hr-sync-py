from typing import Any

import pytest


@pytest.fixture
def raw_employee() -> dict[str, Any]:
    return {
        "personIdExternal": "E00001",
        "firstName": "Anna",
        "lastName": "de Vries",
        "email": "Anna.DeVries@Example.com",
        "store": "S001",
        "jobTitle": "Cashier",
        "emplStatus": "A",
        "contractType": "PT",
        "contractHours": "24",
        "hourlyRate": "14.50",
        "startDate": "2022-03-01",
        "endDate": None,
        "validFrom": "2022-03-01",
        "lastModifiedDateTime": "2024-05-01T10:00:00Z",
    }


# ---- database fixtures -------------------------------------------------------------------

import os  # noqa: E402
from collections.abc import Iterator  # noqa: E402

import psycopg  # noqa: E402

from hrsync.db.connection import apply_schema  # noqa: E402

ADMIN_DSN = os.environ.get("HRSYNC_ADMIN_DSN", "postgresql://hrsync:hrsync@localhost:5432/hrsync")
TEST_DB = "hrsync_test"
TEST_DSN = ADMIN_DSN.rsplit("/", 1)[0] + f"/{TEST_DB}"


@pytest.fixture(scope="session")
def test_dsn() -> str:
    """A separate database for tests, created on demand."""
    try:
        with psycopg.connect(ADMIN_DSN, autocommit=True, connect_timeout=3) as admin:
            exists = admin.execute("SELECT 1 FROM pg_database WHERE datname=%s", (TEST_DB,))
            if exists.fetchone() is None:
                admin.execute(f"CREATE DATABASE {TEST_DB}")  # type: ignore[arg-type]
    except psycopg.OperationalError as exc:
        pytest.skip(f"PostgreSQL not available (docker compose up -d): {exc}")
    with psycopg.connect(TEST_DSN) as conn:
        apply_schema(conn)
    return TEST_DSN


@pytest.fixture
def db(test_dsn: str) -> Iterator[psycopg.Connection]:
    """Connection to the test database; tables truncated before each test."""
    with psycopg.connect(test_dsn) as conn:
        conn.execute("TRUNCATE employee, sync_run, watermark, idempotency_key")
        conn.commit()
        yield conn
        conn.rollback()


# ---- hub api fixtures ---------------------------------------------------------------------

from fastapi.testclient import TestClient  # noqa: E402

from hrsync.domain.models import SfEmployee  # noqa: E402
from hrsync.hub_api.main import create_app as create_hub_app  # noqa: E402

TOKENS = "admin-tok:hr_admin,mgr1-tok:store_manager:S001,mgr2-tok:store_manager:S002"


@pytest.fixture
def started_runs() -> list[dict[str, Any]]:
    return []


@pytest.fixture
def api(test_dsn: str, db: psycopg.Connection, started_runs: list[dict[str, Any]]) -> TestClient:
    """Hub API client on the test database; background sync runs are recorded, not executed."""
    app = create_hub_app(dsn=test_dsn, tokens=TOKENS, runner=lambda **kw: started_runs.append(kw))
    return TestClient(app)


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def seeded(db: psycopg.Connection, raw_employee: dict[str, Any]) -> None:
    """E00001 and E00002 in store S001, E00003 in store S002."""
    from hrsync.db import repo

    emps = []
    for emp_id, store in [("E00001", "S001"), ("E00002", "S001"), ("E00003", "S002")]:
        raw = {**raw_employee, "personIdExternal": emp_id, "store": store}
        emps.append(SfEmployee.model_validate(raw).to_employee())
    repo.upsert_many(db, emps)
    db.commit()
