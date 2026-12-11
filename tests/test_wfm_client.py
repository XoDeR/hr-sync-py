import asyncio
from dataclasses import replace
from decimal import Decimal
from typing import Any

import httpx
import pytest
import respx

from hrsync.clients.base import TargetSystem
from hrsync.clients.wfm_client import (
    ThreadedWfmClient,
    WfmClient,
    idempotency_key,
    to_wfm_payload,
)
from hrsync.domain.models import SfEmployee
from hrsync.domain.records import Employee

BASE = "http://wfm.test"


@pytest.fixture
def emp(raw_employee: dict[str, Any]) -> Employee:
    return SfEmployee.model_validate(raw_employee).to_employee()


async def _nosleep(_: float) -> None:
    return None


def _client(**kw: Any) -> WfmClient:
    return WfmClient(httpx.AsyncClient(base_url=BASE), sleep=_nosleep, **kw)


def test_payload_is_minimised(emp: Employee) -> None:
    payload = to_wfm_payload(emp)
    assert "email" not in payload
    assert "hourly_rate" not in payload
    assert payload["employee_id"] == "E00001"


def test_idempotency_key_stable_and_content_sensitive(emp: Employee) -> None:
    assert idempotency_key(emp) == idempotency_key(replace(emp))
    assert idempotency_key(emp) != idempotency_key(replace(emp, contract_hours=Decimal("32")))
    # fields WFM never sees do not change the key
    assert idempotency_key(emp) == idempotency_key(replace(emp, hourly_rate=Decimal("99")))
    assert idempotency_key(emp).startswith("E00001:2022-03-01:")


def test_protocol_satisfied() -> None:
    target: TargetSystem = _client()
    assert target is not None


@respx.mock
async def test_sends_key_and_payload(emp: Employee) -> None:
    route = respx.put(f"{BASE}/employees/E00001").respond(201, json={})
    result = await _client().send([emp])
    assert (result.sent, result.failed) == (1, [])
    req = route.calls.last.request
    assert req.headers["Idempotency-Key"] == idempotency_key(emp)


@respx.mock
async def test_retries_503_and_429_then_succeeds(emp: Employee) -> None:
    route = respx.put(f"{BASE}/employees/E00001")
    route.side_effect = [
        httpx.Response(503),
        httpx.Response(429, headers={"Retry-After": "2"}),
        httpx.Response(200, json={}),
    ]
    result = await _client().send([emp])
    assert result.sent == 1
    assert route.call_count == 3
    keys = {c.request.headers["Idempotency-Key"] for c in route.calls}
    assert len(keys) == 1  # every retry reuses the same key


@respx.mock
async def test_retry_after_is_honoured(emp: Employee) -> None:
    sleeps: list[float] = []

    async def record(s: float) -> None:
        sleeps.append(s)

    route = respx.put(f"{BASE}/employees/E00001")
    route.side_effect = [httpx.Response(429, headers={"Retry-After": "3"}), httpx.Response(200)]
    result = await WfmClient(httpx.AsyncClient(base_url=BASE), sleep=record).send([emp])
    assert result.sent == 1
    assert sleeps == [3.0]


@respx.mock
async def test_400_is_not_retried_and_reported_per_employee(emp: Employee) -> None:
    ok = replace(emp, employee_id="E2")
    respx.put(f"{BASE}/employees/E00001").respond(400)
    respx.put(f"{BASE}/employees/E2").respond(200)
    result = await _client().send([emp, ok])
    assert result.sent == 1
    assert [f[0] for f in result.failed] == ["E00001"]
    assert respx.calls.call_count == 2  # no retry of the 400


@respx.mock
async def test_gives_up_after_max_attempts(emp: Employee) -> None:
    route = respx.put(f"{BASE}/employees/E00001").respond(503)
    result = await _client(max_attempts=3).send([emp])
    assert route.call_count == 3
    assert result.sent == 0
    assert len(result.failed) == 1


@respx.mock
async def test_concurrency_is_capped(emp: Employee) -> None:
    in_flight = 0
    peak = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal in_flight, peak
        in_flight += 1
        peak = max(peak, in_flight)
        await asyncio.sleep(0.01)
        in_flight -= 1
        return httpx.Response(200)

    respx.put(url__regex=rf"{BASE}/employees/.*").mock(side_effect=handler)
    emps = [replace(emp, employee_id=f"E{i}") for i in range(20)]
    result = await _client(concurrency=3).send(emps)
    assert result.sent == 20
    assert 1 < peak <= 3


@respx.mock
def test_threaded_variant_same_semantics(emp: Employee) -> None:
    route = respx.put(f"{BASE}/employees/E00001")
    route.side_effect = [httpx.Response(503), httpx.Response(200)]
    client = ThreadedWfmClient(httpx.Client(base_url=BASE), sleep=lambda _: None)
    result = client.send_sync([emp])
    assert result.sent == 1
    assert route.call_count == 2


async def test_survives_injected_429_and_503_and_resend_is_replayed(emp: Employee) -> None:
    from fake_wfm.app import create_app

    ticks = iter(range(10_000_000))
    app = create_app(clock=lambda: next(ticks) * 0.05, rate_503=0.3, rng_seed=3)
    transport = httpx.ASGITransport(app=app)
    emps = [replace(emp, employee_id=f"E{i:03d}") for i in range(40)]
    async with httpx.AsyncClient(transport=transport, base_url="http://wfm") as http:
        client = WfmClient(http, sleep=_nosleep, max_attempts=30)
        first = await client.send(emps)
        assert (first.sent, first.failed) == (40, [])
        assert app.state.applied == 40
        second = await client.send(emps)  # same content -> same keys -> replayed, not re-applied
        assert second.sent == 40
        assert app.state.applied == 40
