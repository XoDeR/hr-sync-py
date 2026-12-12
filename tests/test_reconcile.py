from copy import deepcopy
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
from fake_sf.app import create_app
from fastapi.testclient import TestClient

from hrsync.clients.sf_client import SfClient
from hrsync.db import repo
from hrsync.domain.models import SfEmployee
from hrsync.etl import pipeline
from hrsync.etl.reconcile import reconcile
from tests.conftest import auth


def _raw(raw_employee: dict[str, Any], emp_id: str, hours: str = "24") -> dict[str, Any]:
    return {**deepcopy(raw_employee), "personIdExternal": emp_id, "contractHours": hours}


def test_identical_sides_have_no_differences(raw_employee: dict[str, Any]) -> None:
    raws = [_raw(raw_employee, "E1"), _raw(raw_employee, "E2")]
    hub = [SfEmployee.model_validate(r).to_employee() for r in raws]
    report = reconcile(raws, hub)
    assert report.differences == 0
    assert (report.sf_count, report.hub_count) == (2, 2)


def test_finds_missing_on_both_sides_and_hour_mismatch(raw_employee: dict[str, Any]) -> None:
    raws = [_raw(raw_employee, "E1"), _raw(raw_employee, "E2"), _raw(raw_employee, "E3")]
    hub = [SfEmployee.model_validate(r).to_employee() for r in raws]
    hub = [
        hub[0],
        replace(hub[1], contract_hours=Decimal("32")),  # mismatch
        replace(hub[2], employee_id="E9"),  # E3 missing in hub, E9 missing in SF
    ]
    report = reconcile(raws, hub)
    assert report.missing_in_hub == ["E3"]
    assert report.missing_in_sf == ["E9"]
    assert [(m.employee_id, m.sf_hours, m.hub_hours) for m in report.hours_mismatch] == [
        ("E2", "24", "32")
    ]
    assert report.differences == 3


def test_equal_hours_with_different_scale_are_not_a_mismatch(raw_employee: dict[str, Any]) -> None:
    raws = [_raw(raw_employee, "E1", "24")]
    hub = [
        replace(SfEmployee.model_validate(raws[0]).to_employee(), contract_hours=Decimal("24.00"))
    ]
    assert reconcile(raws, hub).differences == 0


def test_invalid_source_records_counted_not_flagged(raw_employee: dict[str, Any]) -> None:
    raws = [_raw(raw_employee, "E1"), _raw(raw_employee, "E2", "99")]
    hub = [SfEmployee.model_validate(raws[0]).to_employee()]
    report = reconcile(raws, hub)
    assert report.invalid_in_source == 1
    assert report.differences == 0


def test_empty_inputs() -> None:
    assert reconcile([], []).differences == 0


def test_zero_differences_after_clean_run_and_endpoint(
    api: TestClient, db: psycopg.Connection, test_dsn: str, tmp_path: Path
) -> None:
    sf_app = TestClient(
        create_app(count=300, rate_429=0, rate_503=0, bad_record_every=50),
        base_url="http://testserver",
    )
    pipeline.run(mode="full", sf=SfClient(sf_app), dsn=test_dsn, reject_dir=tmp_path)
    api.app.state.sf_export = SfClient(sf_app).fetch_employees  # type: ignore[attr-defined]
    r = api.get("/reports/reconciliation", headers=auth("admin-tok"))
    assert r.status_code == 200
    body = r.json()
    assert body["differences"] == 0
    assert body["invalid_in_source"] == 6
    assert body["hub_count"] == body["sf_count"] == 294

    # drift: someone changes a row in the hub behind the pipeline's back
    row = repo.get_employees(db, ["E00001"])[0]
    repo.upsert_many(db, [replace(row, contract_hours=Decimal("8"))])
    db.commit()
    body = api.get("/reports/reconciliation", headers=auth("admin-tok")).json()
    assert body["differences"] == 1
    assert body["hours_mismatch"][0]["employee_id"] == "E00001"


def test_report_requires_admin(api: TestClient) -> None:
    assert api.get("/reports/reconciliation", headers=auth("mgr1-tok")).status_code == 403
