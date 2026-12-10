import random
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse

PAGE_SIZE = 100
FIRST = ["Anna", "Bram", "Cato", "Daan", "Eva", "Finn", "Gijs", "Hanna", "Iris", "Jan"]
LAST = [
    "de Vries",
    "Jansen",
    "Bakker",
    "Visser",
    "Smit",
    "Meijer",
    "Mulder",
    "Bos",
    "Vos",
    "Peters",
]
ROLES = ["Cashier", "Stock Clerk", "Team Lead", "Store Manager", "Baker"]
BASE_TIME = datetime(2024, 1, 1, tzinfo=UTC)


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def generate_employees(count: int = 5000, seed: int = 42, stores: int = 50) -> list[dict[str, Any]]:
    rng = random.Random(seed)  # noqa: S311 - fake data only
    out: list[dict[str, Any]] = []
    for i in range(1, count + 1):
        ctype = rng.choice(["FT", "PT", "PT", "ZH"])
        hours = {"FT": 40, "PT": rng.choice([16, 20, 24, 32]), "ZH": 0}[ctype]
        first, last = rng.choice(FIRST), rng.choice(LAST)
        start = datetime(2018, 1, 1) + timedelta(days=rng.randint(0, 2200))
        out.append(
            {
                "personIdExternal": f"E{i:05d}",
                "firstName": first,
                "lastName": last,
                "email": f"{first}.{last}{i}@example.com".replace(" ", "").lower(),
                "store": f"S{rng.randint(1, stores):03d}",
                "jobTitle": rng.choice(ROLES),
                "emplStatus": rng.choice(["A", "A", "A", "A", "L", "T"]),
                "contractType": ctype,
                "contractHours": str(hours),
                "hourlyRate": f"{rng.uniform(11, 25):.2f}",
                "startDate": start.date().isoformat(),
                "endDate": None,
                "validFrom": start.date().isoformat(),
                "lastModifiedDateTime": _iso(
                    BASE_TIME + timedelta(minutes=rng.randint(0, 120 * 24 * 60))
                ),
            }
        )
    return out


def create_app(
    *,
    count: int = 5000,
    seed: int = 42,
    rate_429: float = 0.05,
    rate_503: float = 0.02,
    bad_record_every: int = 250,
    rng_seed: int | None = None,
) -> FastAPI:
    """Build the app. Error rates are parameters so tests can force or disable them.

    bad_record_every: every Nth employee gets an invalid email so rejects can be exercised
    (0 disables).
    """
    app = FastAPI(title="fake-sf")
    employees = generate_employees(count, seed)
    if bad_record_every:
        for idx in range(bad_record_every - 1, len(employees), bad_record_every):
            employees[idx]["email"] = "not-an-email"
    chaos = random.Random(rng_seed)  # noqa: S311
    app.state.employees = employees
    app.state.rates = {"429": rate_429, "503": rate_503}
    app.state.mutate_rng = random.Random(seed + 1)  # noqa: S311

    def maybe_fail() -> None:
        roll = chaos.random()
        rates = app.state.rates
        if roll < rates["429"]:
            raise HTTPException(429, "too many requests", headers={"Retry-After": "1"})
        if roll < rates["429"] + rates["503"]:
            raise HTTPException(503, "service unavailable")

    @app.get("/odata/v2/User")
    def list_users(
        request: Request,
        filter: str | None = Query(None, alias="$filter"),  # noqa: A002
        skiptoken: int = Query(0, alias="$skiptoken", ge=0),
    ) -> dict[str, Any]:
        maybe_fail()
        rows: list[dict[str, Any]] = app.state.employees
        if filter:
            parts = filter.split()
            if len(parts) != 3 or parts[0] != "lastModifiedDateTime" or parts[1] != "gt":
                raise HTTPException(400, "unsupported $filter")
            threshold = parts[2].strip("'")
            try:
                datetime.fromisoformat(threshold.replace("Z", "+00:00"))
            except ValueError as exc:
                raise HTTPException(400, "bad datetime in $filter") from exc
            rows = [r for r in rows if r["lastModifiedDateTime"] > threshold]
        page = rows[skiptoken : skiptoken + PAGE_SIZE]
        body: dict[str, Any] = {"d": {"results": page}}
        if skiptoken + PAGE_SIZE < len(rows):
            params: dict[str, str] = {"$skiptoken": str(skiptoken + PAGE_SIZE)}
            if filter:
                params["$filter"] = filter
            body["d"]["__next"] = f"{request.base_url}odata/v2/User?{urlencode(params)}"
        return body

    @app.post("/admin/mutate")
    def mutate(n: int = 20) -> JSONResponse:
        """Simulate upstream updates: change contract hours of n random employees."""
        now = _iso(datetime.now(UTC))
        ids: list[str] = []
        rows: list[dict[str, Any]] = app.state.employees
        for idx in app.state.mutate_rng.sample(range(len(rows)), min(n, len(rows))):
            updated = deepcopy(rows[idx])
            updated["contractHours"] = str(app.state.mutate_rng.choice([8, 16, 24, 32]))
            updated["lastModifiedDateTime"] = now
            rows[idx] = updated
            ids.append(updated["personIdExternal"])
        return JSONResponse({"changed": ids, "lastModifiedDateTime": now})

    @app.post("/admin/chaos")
    def set_chaos(rate_429: float = 0.0, rate_503: float = 0.0) -> dict[str, float]:
        app.state.rates = {"429": rate_429, "503": rate_503}
        return {"429": rate_429, "503": rate_503}

    return app


app = create_app()