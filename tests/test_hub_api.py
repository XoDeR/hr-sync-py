from typing import Any

import pytest
from fastapi.testclient import TestClient

from hrsync.hub_api.auth import parse_tokens
from tests.conftest import auth

ADMIN = auth("admin-tok")
MGR1 = auth("mgr1-tok")


def test_parse_tokens() -> None:
    users = parse_tokens("a:hr_admin,b:store_manager:S9")
    assert users["b"].store_id == "S9"
    with pytest.raises(ValueError):
        parse_tokens("c:store_manager")
    with pytest.raises(ValueError):
        parse_tokens("d:wizard")


@pytest.mark.usefixtures("seeded")
class TestAccess:
    def test_no_token_401(self, api: TestClient) -> None:
        assert api.get("/employees/E00001").status_code == 401

    def test_bad_token_401(self, api: TestClient) -> None:
        assert api.get("/employees/E00001", headers=auth("nope")).status_code == 401

    def test_manager_sees_own_store(self, api: TestClient) -> None:
        assert api.get("/employees/E00001", headers=MGR1).status_code == 200

    def test_manager_gets_403_for_other_store(self, api: TestClient) -> None:
        assert api.get("/employees/E00003", headers=MGR1).status_code == 403

    def test_admin_sees_everything(self, api: TestClient) -> None:
        assert api.get("/employees/E00003", headers=ADMIN).status_code == 200

    def test_unknown_employee_404(self, api: TestClient) -> None:
        assert api.get("/employees/NOPE", headers=ADMIN).status_code == 404

    def test_sensitive_fields_only_for_admin(self, api: TestClient) -> None:
        admin_view = api.get("/employees/E00001", headers=ADMIN).json()
        mgr_view = api.get("/employees/E00001", headers=MGR1).json()
        assert admin_view["email"] == "anna.devries@example.com"
        assert admin_view["hourly_rate"] == "14.50"
        assert mgr_view["email"] is None
        assert mgr_view["hourly_rate"] is None

    def test_manager_list_limited_to_own_store(self, api: TestClient) -> None:
        body = api.get("/employees", headers=MGR1).json()
        assert {i["store_id"] for i in body["items"]} == {"S001"}
        assert body["total"] == 2
        assert api.get("/employees?store=S002", headers=MGR1).status_code == 403

    def test_admin_list_filter_and_pagination(self, api: TestClient) -> None:
        assert api.get("/employees", headers=ADMIN).json()["total"] == 3
        page = api.get("/employees?store=S001&limit=1&offset=1", headers=ADMIN).json()
        assert [i["employee_id"] for i in page["items"]] == ["E00002"]
        assert page["total"] == 2
        assert api.get("/employees?limit=1000", headers=ADMIN).status_code == 422

    def test_pay_admin_only_and_exact(self, api: TestClient) -> None:
        r = api.get("/employees/E00001/pay?week=2024-05-06", headers=ADMIN)
        assert r.status_code == 200
        assert r.json()["gross"] == "348.00"  # 14.50 * 24
        assert api.get("/employees/E00001/pay?week=2024-05-06", headers=MGR1).status_code == 403
        assert api.get("/employees/E00001/pay?week=junk", headers=ADMIN).status_code == 422

    def test_sync_runs_admin_only(self, api: TestClient) -> None:
        assert api.get("/sync-runs", headers=ADMIN).status_code == 200
        assert api.get("/sync-runs", headers=MGR1).status_code == 403


class TestSyncRunTrigger:
    def test_requires_idempotency_key(self, api: TestClient) -> None:
        assert api.post("/sync-runs", json={}, headers=ADMIN).status_code == 400

    def test_manager_cannot_trigger(self, api: TestClient) -> None:
        r = api.post("/sync-runs", json={}, headers={**MGR1, "Idempotency-Key": "k"})
        assert r.status_code == 403

    def test_same_key_does_not_start_second_run(
        self, api: TestClient, started_runs: list[dict[str, Any]]
    ) -> None:
        h = {**ADMIN, "Idempotency-Key": "key-1"}
        first = api.post("/sync-runs", json={"mode": "full"}, headers=h)
        second = api.post("/sync-runs", json={"mode": "full"}, headers=h)
        assert first.status_code == second.status_code == 202
        assert first.json()["run_id"] == second.json()["run_id"]
        assert second.headers["Idempotent-Replay"] == "true"
        assert len(started_runs) == 1
        assert started_runs[0]["run_id"] == first.json()["run_id"]
        assert started_runs[0]["mode"] == "full"

    def test_new_key_starts_new_run(
        self, api: TestClient, started_runs: list[dict[str, Any]]
    ) -> None:
        api.post("/sync-runs", json={}, headers={**ADMIN, "Idempotency-Key": "a"})
        api.post("/sync-runs", json={}, headers={**ADMIN, "Idempotency-Key": "b"})
        assert len(started_runs) == 2

    def test_same_key_different_body_rejected(self, api: TestClient) -> None:
        h = {**ADMIN, "Idempotency-Key": "k"}
        api.post("/sync-runs", json={"mode": "full"}, headers=h)
        assert api.post("/sync-runs", json={"mode": "delta"}, headers=h).status_code == 422

    def test_invalid_mode_422(self, api: TestClient) -> None:
        r = api.post("/sync-runs", json={"mode": "x"}, headers={**ADMIN, "Idempotency-Key": "z"})
        assert r.status_code == 422


def test_openapi_docs_work(api: TestClient) -> None:
    assert api.get("/docs").status_code == 200
    paths = api.get("/openapi.json").json()["paths"]
    assert "/employees/{employee_id}" in paths
    assert "/sync-runs" in paths
