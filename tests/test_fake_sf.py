import httpx
import pytest
from fake_sf.app import create_app
from fastapi.testclient import TestClient


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app(count=250, rate_429=0, rate_503=0, bad_record_every=0))


def _collect(client: TestClient, params: dict[str, str] | None = None) -> list[dict]:  # type: ignore[type-arg]
    rows: list[dict] = []  # type: ignore[type-arg]
    resp = client.get("/odata/v2/User", params=params)
    while True:
        resp.raise_for_status()
        d = resp.json()["d"]
        rows.extend(d["results"])
        if "__next" not in d:
            return rows
        resp = client.get(httpx.URL(d["__next"]).raw_path.decode())


def test_paging_follows_next_and_returns_all(client: TestClient) -> None:
    rows = _collect(client)
    assert len(rows) == 250
    assert len({r["personIdExternal"] for r in rows}) == 250


def test_page_size_is_100(client: TestClient) -> None:
    assert len(client.get("/odata/v2/User").json()["d"]["results"]) == 100


def test_mutate_and_filter_returns_only_changed(client: TestClient) -> None:
    changed = client.post("/admin/mutate", params={"n": 20}).json()
    rows = _collect(client, {"$filter": "lastModifiedDateTime gt 2024-06-01T00:00:00Z"})
    assert {r["personIdExternal"] for r in rows} == set(changed["changed"])


def test_bad_filter_is_400(client: TestClient) -> None:
    assert client.get("/odata/v2/User", params={"$filter": "x eq 1"}).status_code == 400


def test_injected_errors() -> None:
    c = TestClient(create_app(count=10, rate_429=1.0, rate_503=0))
    r = c.get("/odata/v2/User")
    assert r.status_code == 429
    assert r.headers["Retry-After"] == "1"
    c = TestClient(create_app(count=10, rate_429=0, rate_503=1.0))
    assert c.get("/odata/v2/User").status_code == 503


def test_error_rates_roughly_match() -> None:
    c = TestClient(create_app(count=10, rng_seed=1))
    codes = [c.get("/odata/v2/User").status_code for _ in range(600)]
    assert 0.02 < codes.count(429) / 600 < 0.09
    assert 0.003 < codes.count(503) / 600 < 0.05


def test_deterministic_generation() -> None:
    a = create_app(count=20, seed=7).state.employees
    b = create_app(count=20, seed=7).state.employees
    assert a == b