import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fake_sf.app import create_app
from fastapi.testclient import TestClient

from hrsync.clients.sf_client import SfClient
from hrsync.db import repo
from hrsync.domain.errors import PermanentError, RetryableError
from hrsync.etl import delta, pipeline


def _sf(app_client: TestClient) -> SfClient:
    return SfClient(app_client, sleep=lambda _: None)  # TestClient is an httpx.Client


@pytest.fixture
def sf_app() -> TestClient:
    return TestClient(
        create_app(count=500, rate_429=0, rate_503=0, bad_record_every=100),
        base_url="http://testserver",
    )


def _count(db: psycopg.Connection) -> int:
    return db.execute("SELECT count(*) FROM employee").fetchone()[0]  # type: ignore[index]


# ---- transform ----------------------------------------------------------------------------


def test_transform_collects_rejects_and_keeps_raw_intact(raw_employee: dict[str, Any]) -> None:
    bad = deepcopy(raw_employee)
    bad["contractHours"] = "99"
    snapshot = deepcopy(bad)
    rejects: list[dict[str, Any]] = []
    out = list(pipeline.transform([raw_employee, bad], rejects))
    assert len(out) == 1
    assert len(rejects) == 1
    assert rejects[0]["record"] == snapshot  # evidence preserved
    assert bad == snapshot
    json.dumps(rejects)  # serialisable


def test_transform_default_rejects_not_shared(raw_employee: dict[str, Any]) -> None:
    bad = {**raw_employee, "email": "x"}
    list(pipeline.transform([bad]))
    list(pipeline.transform([bad]))  # would accumulate if the default list were shared


def test_transform_is_lazy(raw_employee: dict[str, Any]) -> None:
    def source() -> Any:
        yield raw_employee
        raise AssertionError("pulled too far")

    gen = pipeline.transform(source())
    next(gen)  # first record only


# ---- delta --------------------------------------------------------------------------------


def test_delta_helpers() -> None:
    t = datetime(2024, 5, 1, 12, tzinfo=UTC)
    assert delta.since_from_watermark(None) is None
    assert delta.since_from_watermark(t) == t - timedelta(minutes=10)
    assert delta.advance_watermark(t, None) == t
    assert delta.advance_watermark(None, t) == t
    assert delta.advance_watermark(t, t - timedelta(days=1)) == t  # never backwards


# ---- full pipeline ------------------------------------------------------------------------


def test_full_run_loads_rejects_and_reconciles(
    db: psycopg.Connection, test_dsn: str, sf_app: TestClient, tmp_path: Path
) -> None:
    stats = pipeline.run(mode="full", sf=_sf(sf_app), dsn=test_dsn, reject_dir=tmp_path)
    assert (stats.extracted, stats.loaded, stats.rejected) == (500, 495, 5)
    assert stats.reconciles()
    assert _count(db) == 495
    rejects = json.loads((tmp_path / f"{stats.run_id}.json").read_text())
    assert len(rejects) == 5
    run = repo.list_runs(db)[0]
    assert run["status"] == "success"
    assert run["extracted"] == 500


def test_second_full_run_changes_nothing(
    db: psycopg.Connection, test_dsn: str, sf_app: TestClient, tmp_path: Path
) -> None:
    pipeline.run(mode="full", sf=_sf(sf_app), dsn=test_dsn, reject_dir=tmp_path)
    again = pipeline.run(mode="full", sf=_sf(sf_app), dsn=test_dsn, reject_dir=tmp_path)
    assert again.changed_ids == []
    assert _count(db) == 495


def test_delta_run_loads_only_changes(
    db: psycopg.Connection, test_dsn: str, sf_app: TestClient, tmp_path: Path
) -> None:
    pipeline.run(mode="full", sf=_sf(sf_app), dsn=test_dsn, reject_dir=tmp_path)
    changed = sf_app.post("/admin/mutate", params={"n": 20}).json()["changed"]
    stats = pipeline.run(mode="delta", sf=_sf(sf_app), dsn=test_dsn, reject_dir=tmp_path)
    assert stats.extracted < 40  # 20 changes plus a few rows inside the overlap window
    # bad records among the changed ones are rejected, the rest are really changed
    assert set(stats.changed_ids) <= set(changed)
    assert len(stats.changed_ids) >= 15
    third = pipeline.run(mode="delta", sf=_sf(sf_app), dsn=test_dsn, reject_dir=tmp_path)
    assert third.changed_ids == []


def test_delta_without_watermark_falls_back_to_full(
    db: psycopg.Connection, test_dsn: str, sf_app: TestClient, tmp_path: Path
) -> None:
    stats = pipeline.run(mode="delta", sf=_sf(sf_app), dsn=test_dsn, reject_dir=tmp_path)
    assert stats.extracted == 500


def test_dry_run_writes_nothing(
    db: psycopg.Connection, test_dsn: str, sf_app: TestClient, tmp_path: Path
) -> None:
    stats = pipeline.run(
        mode="full", sf=_sf(sf_app), dsn=test_dsn, dry_run=True, reject_dir=tmp_path
    )
    assert (stats.extracted, stats.loaded) == (500, 495)
    assert _count(db) == 0
    assert repo.read_watermark(db, delta.SOURCE) is None
    assert repo.list_runs(db) == []
    assert list(tmp_path.iterdir()) == []


def test_failed_run_keeps_watermark_and_data_rolled_back(
    db: psycopg.Connection, test_dsn: str, tmp_path: Path
) -> None:
    app = TestClient(
        create_app(count=300, rate_429=0, rate_503=0, bad_record_every=0),
        base_url="http://testserver",
    )
    sf = SfClient(app, max_attempts=1, sleep=lambda _: None)
    app.app.state.rates = {"429": 0, "503": 0}  # type: ignore[attr-defined]
    original = sf._get_page_once
    calls = {"n": 0}

    def flaky(url: str, params: dict[str, str] | None) -> dict[str, Any]:
        calls["n"] += 1
        if calls["n"] == 3:  # fail on the last page
            raise RetryableError("503")
        return original(url, params)

    sf._get_page = flaky  # type: ignore[method-assign]
    with pytest.raises(RetryableError):
        pipeline.run(mode="full", sf=sf, dsn=test_dsn, batch_size=100, reject_dir=tmp_path)
    assert _count(db) == 0  # earlier batches rolled back too
    assert repo.read_watermark(db, delta.SOURCE) is None
    assert repo.list_runs(db)[0]["status"] == "failed"


def test_clock_is_injectable(
    db: psycopg.Connection, test_dsn: str, sf_app: TestClient, tmp_path: Path
) -> None:
    fixed = datetime(2030, 1, 1, tzinfo=UTC)
    pipeline.run(mode="full", sf=_sf(sf_app), dsn=test_dsn, reject_dir=tmp_path, now=lambda: fixed)
    assert repo.list_runs(db)[0]["started_at"] == fixed


def test_unreconciled_counts_fail_run(
    db: psycopg.Connection, test_dsn: str, sf_app: TestClient, tmp_path: Path, mocker: Any
) -> None:
    mocker.patch.object(pipeline.RunStats, "reconciles", return_value=False)
    with pytest.raises(PermanentError):
        pipeline.run(mode="full", sf=_sf(sf_app), dsn=test_dsn, reject_dir=tmp_path)
    assert repo.list_runs(db)[0]["status"] == "failed"


# ---- push integration ---------------------------------------------------------------------


class FakeTarget:
    def __init__(self, fail_ids: set[str] | None = None) -> None:
        self.sent: list[str] = []
        self.fail_ids = fail_ids or set()

    async def send(self, employees: Any) -> Any:
        from hrsync.clients.base import PushResult

        result = PushResult()
        for e in employees:
            if e.employee_id in self.fail_ids:
                result.failed.append((e.employee_id, "boom"))
            else:
                self.sent.append(e.employee_id)
                result.sent += 1
        return result


def test_run_pushes_only_changed_and_not_again(
    db: psycopg.Connection, test_dsn: str, sf_app: TestClient, tmp_path: Path
) -> None:
    pipeline.run(mode="full", sf=_sf(sf_app), dsn=test_dsn, reject_dir=tmp_path)
    sf_app.post("/admin/mutate", params={"n": 20})
    target = FakeTarget()
    stats = pipeline.run(
        mode="delta", sf=_sf(sf_app), dsn=test_dsn, reject_dir=tmp_path, target=target
    )
    assert stats.pushed == len(stats.changed_ids) == len(target.sent) >= 15
    assert repo.list_runs(db)[0]["pushed"] == stats.pushed
    again = pipeline.run(
        mode="delta", sf=_sf(sf_app), dsn=test_dsn, reject_dir=tmp_path, target=target
    )
    assert again.pushed == 0
    assert len(target.sent) == stats.pushed  # no duplicates on re-run


def test_partial_push_failures_written_for_rerun(
    db: psycopg.Connection, test_dsn: str, sf_app: TestClient, tmp_path: Path
) -> None:
    target = FakeTarget(fail_ids={"E00001", "E00002"})
    stats = pipeline.run(
        mode="full", sf=_sf(sf_app), dsn=test_dsn, reject_dir=tmp_path,
        failed_dir=tmp_path / "failed", target=target,
    )  # fmt: skip
    assert stats.failed == 2
    failed = json.loads((tmp_path / "failed" / f"{stats.run_id}.json").read_text())
    assert {f["employee_id"] for f in failed} == {"E00001", "E00002"}
    assert repo.list_runs(db)[0]["failed"] == 2
    retry_result = pipeline.push(target=FakeTarget(), dsn=test_dsn, employee_ids=["E00001"])
    assert retry_result.sent == 1


def test_dry_run_does_not_push(
    db: psycopg.Connection, test_dsn: str, sf_app: TestClient, tmp_path: Path
) -> None:
    target = FakeTarget()
    pipeline.run(
        mode="full", sf=_sf(sf_app), dsn=test_dsn, dry_run=True, reject_dir=tmp_path, target=target
    )
    assert target.sent == []
