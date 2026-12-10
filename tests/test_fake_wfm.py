from fake_wfm.app import create_app
from fastapi.testclient import TestClient

PAYLOAD = {"employee_id": "E1", "first_name": "A"}


def test_requires_idempotency_key() -> None:
    c = TestClient(create_app())
    assert c.put("/employees/E1", json=PAYLOAD).status_code == 400


def test_repeated_key_replays_without_second_write() -> None:
    c = TestClient(create_app())
    first = c.put("/employees/E1", json=PAYLOAD, headers={"Idempotency-Key": "k1"})
    second = c.put("/employees/E1", json=PAYLOAD, headers={"Idempotency-Key": "k1"})
    assert first.status_code == 201
    assert second.status_code == 201
    assert second.headers["Idempotent-Replay"] == "true"
    assert c.get("/stats").json() == {"employees": 1, "applied": 1}


def test_new_key_updates_existing() -> None:
    c = TestClient(create_app())
    c.put("/employees/E1", json=PAYLOAD, headers={"Idempotency-Key": "k1"})
    r = c.put("/employees/E1", json=PAYLOAD, headers={"Idempotency-Key": "k2"})
    assert r.status_code == 200


def test_rate_limit_429_then_recovers() -> None:
    now = [0.0]
    c = TestClient(create_app(clock=lambda: now[0], max_per_second=10))
    codes = [
        c.put(
            f"/employees/E{i}", json={"employee_id": f"E{i}"}, headers={"Idempotency-Key": f"k{i}"}
        )
        for i in range(12)
    ]
    assert [r.status_code for r in codes[:10]] == [201] * 10
    assert codes[10].status_code == 429
    assert codes[10].headers["Retry-After"] == "1"
    now[0] = 1.5
    ok = c.put("/employees/E99", json={"employee_id": "E99"}, headers={"Idempotency-Key": "k99"})
    assert ok.status_code == 201


def test_id_mismatch_is_400() -> None:
    c = TestClient(create_app())
    r = c.put("/employees/E2", json=PAYLOAD, headers={"Idempotency-Key": "k"})
    assert r.status_code == 400