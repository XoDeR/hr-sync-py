"""Fake WFM: idempotent employee upserts with a 10 req/s rate limit."""

import json
import os
import random
import time
from collections import deque
from collections.abc import Callable
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse

MAX_PER_SECOND = 10


def create_app(
    *,
    clock: Callable[[], float] = time.monotonic,
    max_per_second: int = MAX_PER_SECOND,
    rate_503: float = 0.0,
    rng_seed: int | None = None,
) -> FastAPI:
    app = FastAPI(title="fake-wfm")
    chaos = random.Random(rng_seed)  # noqa: S311
    window: deque[float] = deque()
    app.state.responses = {}  # idempotency key -> (status, body)
    app.state.employees = {}  # employee_id -> payload
    app.state.applied = 0  # number of non-replayed writes
    app.state.rate_503 = rate_503

    def check_rate() -> None:
        now = clock()
        while window and now - window[0] >= 1.0:
            window.popleft()
        if len(window) >= max_per_second:
            raise HTTPException(429, "rate limit exceeded", headers={"Retry-After": "1"})
        window.append(now)

    @app.put("/employees/{employee_id}")
    async def put_employee(
        employee_id: str,
        request: Request,
        idempotency_key: str | None = Header(None),
    ) -> JSONResponse:
        check_rate()
        if not idempotency_key:
            raise HTTPException(400, "Idempotency-Key header required")
        if chaos.random() < app.state.rate_503:
            raise HTTPException(503, "temporarily unavailable")
        cached = app.state.responses.get(idempotency_key)
        if cached is not None:
            status, body = cached
            return JSONResponse(body, status_code=status, headers={"Idempotent-Replay": "true"})
        try:
            payload: dict[str, Any] = json.loads(await request.body())
        except ValueError as exc:
            raise HTTPException(400, "invalid JSON") from exc
        if payload.get("employee_id") != employee_id:
            raise HTTPException(400, "employee_id mismatch")
        created = employee_id not in app.state.employees
        app.state.employees[employee_id] = payload
        app.state.applied += 1
        body = {"employee_id": employee_id, "created": created}
        status = 201 if created else 200
        app.state.responses[idempotency_key] = (status, body)
        return JSONResponse(body, status_code=status)

    @app.get("/employees/{employee_id}")
    def get_employee(employee_id: str) -> dict[str, Any]:
        found = app.state.employees.get(employee_id)
        if found is None:
            raise HTTPException(404, "not found")
        return found  # type: ignore[no-any-return]

    @app.get("/stats")
    def stats() -> dict[str, int]:
        return {"employees": len(app.state.employees), "applied": app.state.applied}

    @app.post("/admin/reset")
    def reset() -> dict[str, str]:
        app.state.responses.clear()
        app.state.employees.clear()
        app.state.applied = 0
        window.clear()
        return {"status": "ok"}

    return app


app = create_app(rate_503=float(os.environ.get("FAKE_WFM_503_RATE", "0.05")))
