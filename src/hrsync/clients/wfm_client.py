import asyncio
import hashlib
import json
import logging
import time
from collections.abc import Awaitable, Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx
from tenacity import (
    AsyncRetrying,
    RetryCallState,
    retry_if_exception_type,
    stop_after_attempt,
    wait_random_exponential,
)

from hrsync.clients.base import PushResult, check_response
from hrsync.domain.errors import IntegrationError, PermanentError, RetryableError
from hrsync.domain.records import Employee
from hrsync.utils.decorators import retry

logger = logging.getLogger(__name__)


def to_wfm_payload(e: Employee) -> dict[str, Any]:
    """Data minimisation: only what WFM needs. No email, no pay rate."""
    return {
        "employee_id": e.employee_id,
        "first_name": e.first_name,
        "last_name": e.last_name,
        "store_id": e.store_id,
        "role": e.role,
        "contract_hours": str(e.contract_hours),
        "start_date": e.start_date.isoformat(),
        "end_date": e.end_date.isoformat() if e.end_date else None,
        "valid_from": e.valid_from.isoformat(),
    }


def idempotency_key(e: Employee) -> str:
    """Stable per (employee, valid_from, payload): same content -> same key -> replay."""
    body = json.dumps(to_wfm_payload(e), sort_keys=True).encode()
    digest = hashlib.sha256(body).hexdigest()[:16]
    return f"{e.employee_id}:{e.valid_from.isoformat()}:{digest}"


def _raise_for_transport(exc: httpx.HTTPError) -> RetryableError:
    if isinstance(exc, httpx.TimeoutException):
        return RetryableError("timeout calling WFM")
    return RetryableError(f"transport error calling WFM: {type(exc).__name__}")


def _wait(retry_state: RetryCallState) -> float:
    """Honour Retry-After when the server sent one, else exponential backoff with jitter."""
    outcome = retry_state.outcome
    exc = outcome.exception() if outcome else None
    if isinstance(exc, RetryableError) and exc.retry_after is not None:
        return exc.retry_after
    return wait_random_exponential(multiplier=0.5, max=20)(retry_state)


class WfmClient:
    """Async push with at most `concurrency` requests in flight."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        concurrency: int = 5,
        max_attempts: int = 6,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._client = client
        self._concurrency = concurrency
        self._max_attempts = max_attempts
        self._sleep = sleep

    async def _put_once(self, e: Employee) -> None:
        try:
            resp = await self._client.put(
                f"/employees/{e.employee_id}",
                json=to_wfm_payload(e),
                headers={"Idempotency-Key": idempotency_key(e)},
            )
        except httpx.HTTPError as exc:
            raise _raise_for_transport(exc) from exc
        check_response(resp)

    async def _put_with_retry(self, e: Employee) -> None:
        async for attempt in AsyncRetrying(
            retry=retry_if_exception_type(RetryableError),
            stop=stop_after_attempt(self._max_attempts),
            wait=_wait,
            sleep=self._sleep,
            reraise=True,
        ):
            with attempt:
                await self._put_once(e)

    async def send(self, employees: Sequence[Employee]) -> PushResult:
        """Push all employees; failures are collected per employee, never raised for the batch."""
        sem = asyncio.Semaphore(self._concurrency)
        result = PushResult()

        async def one(e: Employee) -> None:
            async with sem:
                try:
                    await self._put_with_retry(e)
                except IntegrationError as exc:
                    result.failed.append((e.employee_id, str(exc)))
                else:
                    result.sent += 1

        await asyncio.gather(*(one(e) for e in employees))
        return result


class ThreadedWfmClient:
    """Same job with a ThreadPoolExecutor and a blocking httpx.Client (for timing comparison)."""

    def __init__(
        self,
        client: httpx.Client,
        *,
        workers: int = 5,
        max_attempts: int = 6,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._client = client
        self._workers = workers
        self._put = retry(max_attempts=max_attempts, base_delay=0.5, sleep=sleep)(self._put_once)

    def _put_once(self, e: Employee) -> None:
        try:
            resp = self._client.put(
                f"/employees/{e.employee_id}",
                json=to_wfm_payload(e),
                headers={"Idempotency-Key": idempotency_key(e)},
            )
        except httpx.HTTPError as exc:
            raise _raise_for_transport(exc) from exc
        check_response(resp)

    def send_sync(self, employees: Sequence[Employee]) -> PushResult:
        result = PushResult()

        def one(e: Employee) -> tuple[str, str | None]:
            try:
                self._put(e)
            except IntegrationError as exc:
                return e.employee_id, str(exc)
            return e.employee_id, None

        with ThreadPoolExecutor(max_workers=self._workers) as pool:
            for emp_id, error in pool.map(one, employees):
                if error is None:
                    result.sent += 1
                else:
                    result.failed.append((emp_id, error))
        return result

    async def send(self, employees: Sequence[Employee]) -> PushResult:
        """TargetSystem-compatible: run the blocking pool off the event loop."""
        return await asyncio.to_thread(self.send_sync, employees)


__all__ = ["PermanentError", "ThreadedWfmClient", "WfmClient", "idempotency_key", "to_wfm_payload"]
