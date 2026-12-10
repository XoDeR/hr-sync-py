from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Protocol

import httpx

from hrsync.domain.errors import PermanentError, RetryableError
from hrsync.domain.records import Employee


@dataclass(slots=True)
class PushResult:
    sent: int = 0
    failed: list[tuple[str, str]] = field(default_factory=list)  # (employee_id, reason)


class TargetSystem(Protocol):
    """Anything that can receive employee changes (fake_wfm, a test double, a second target)."""

    async def send(self, employees: Sequence[Employee]) -> PushResult: ...


def make_timeout(seconds: float) -> httpx.Timeout:
    return httpx.Timeout(seconds, connect=min(seconds, 5.0))


def make_client(base_url: str, token: str, *, timeout: float = 10.0) -> httpx.Client:
    return httpx.Client(
        base_url=base_url,
        headers={"Authorization": f"Bearer {token}"},
        timeout=make_timeout(timeout),
    )


def make_async_client(base_url: str, token: str, *, timeout: float = 10.0) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=base_url,
        headers={"Authorization": f"Bearer {token}"},
        timeout=make_timeout(timeout),
    )


def parse_retry_after(response: httpx.Response) -> float | None:
    raw = response.headers.get("Retry-After")
    if raw is None:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        return None


def check_response(response: httpx.Response) -> httpx.Response:
    """Map an HTTP response to the exception hierarchy: 429/5xx retryable, other 4xx permanent."""
    status = response.status_code
    if status < 400:
        return response
    msg = f"{response.request.method} {response.request.url.path} -> {status}"
    if status == 429 or status >= 500:
        raise RetryableError(msg, retry_after=parse_retry_after(response))
    raise PermanentError(msg)