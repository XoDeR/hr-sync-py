from datetime import UTC, datetime

import httpx
import pytest
import respx

from hrsync.clients.sf_client import USERS_PATH, SfClient
from hrsync.domain.errors import PermanentError, RetryableError

BASE = "http://sf.test"


def _client(**kw: object) -> SfClient:
    return SfClient(httpx.Client(base_url=BASE), sleep=lambda _: None, **kw)  # type: ignore[arg-type]


def _page(ids: list[str], next_url: str | None = None) -> httpx.Response:
    d: dict[str, object] = {"results": [{"personIdExternal": i} for i in ids]}
    if next_url:
        d["__next"] = next_url
    return httpx.Response(200, json={"d": d})


@respx.mock
def test_follows_next_links_lazily() -> None:
    route = respx.get(BASE + USERS_PATH)
    route.side_effect = [
        _page(["1", "2"], BASE + USERS_PATH + "?$skiptoken=2"),
        _page(["3"]),
    ]
    gen = _client().fetch_employees()
    assert next(gen)["personIdExternal"] == "1"
    assert route.call_count == 1  # generator is lazy: page 2 not fetched yet
    assert [r["personIdExternal"] for r in gen] == ["2", "3"]
    assert route.call_count == 2


@respx.mock
def test_retries_503_then_succeeds() -> None:
    route = respx.get(BASE + USERS_PATH)
    route.side_effect = [httpx.Response(503), httpx.Response(503), _page(["1"])]
    assert [r["personIdExternal"] for r in _client().fetch_employees()] == ["1"]
    assert route.call_count == 3


@respx.mock
def test_retries_only_failed_page_not_whole_run() -> None:
    route = respx.get(BASE + USERS_PATH)
    route.side_effect = [
        _page(["1"], BASE + USERS_PATH + "?$skiptoken=1"),
        httpx.Response(503),
        _page(["2"]),
    ]
    assert [r["personIdExternal"] for r in _client().fetch_employees()] == ["1", "2"]


@respx.mock
def test_stops_on_400_without_retry() -> None:
    route = respx.get(BASE + USERS_PATH).respond(400)
    with pytest.raises(PermanentError):
        list(_client().fetch_employees())
    assert route.call_count == 1


@respx.mock
def test_retry_after_honoured() -> None:
    sleeps: list[float] = []
    route = respx.get(BASE + USERS_PATH)
    route.side_effect = [httpx.Response(429, headers={"Retry-After": "3"}), _page(["1"])]
    client = SfClient(httpx.Client(base_url=BASE), sleep=sleeps.append)
    assert len(list(client.fetch_employees())) == 1
    assert sleeps == [3.0]


@respx.mock
def test_gives_up_after_max_attempts() -> None:
    route = respx.get(BASE + USERS_PATH).respond(503)
    with pytest.raises(RetryableError):
        list(_client(max_attempts=3).fetch_employees())
    assert route.call_count == 3


@respx.mock
def test_timeout_is_retryable_with_cause() -> None:
    respx.get(BASE + USERS_PATH).mock(side_effect=httpx.ReadTimeout("slow"))
    with pytest.raises(RetryableError) as info:
        list(_client(max_attempts=2).fetch_employees())
    assert isinstance(info.value.__cause__, httpx.ReadTimeout)


@respx.mock
def test_malformed_body_is_permanent() -> None:
    respx.get(BASE + USERS_PATH).respond(200, json={"nope": 1})
    with pytest.raises(PermanentError):
        list(_client().fetch_employees())


@respx.mock
def test_delta_filter_sent() -> None:
    route = respx.get(BASE + USERS_PATH).mock(return_value=_page([]))
    list(_client().fetch_employees(since=datetime(2024, 5, 1, 10, 0, tzinfo=UTC)))
    assert route.calls.last.request.url.params["$filter"] == (
        "lastModifiedDateTime gt 2024-05-01T10:00:00Z"
    )
