"""Hub API routes."""

import logging
import uuid
from collections.abc import Iterator
from datetime import date
from typing import Annotated, Any, Literal

import psycopg
from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from hrsync.db import repo
from hrsync.domain.enums import UserRole
from hrsync.domain.models import EmployeeOut
from hrsync.domain.pay import weekly_gross
from hrsync.domain.records import Employee
from hrsync.etl.reconcile import ReconciliationReport, reconcile
from hrsync.hub_api.auth import User, current_user, require_admin

logger = logging.getLogger(__name__)
router = APIRouter()


def get_conn(request: Request) -> Iterator[psycopg.Connection]:
    conn = psycopg.connect(request.app.state.dsn)
    try:
        yield conn
    finally:
        conn.close()


Conn = Annotated[psycopg.Connection, Depends(get_conn)]
CurrentUser = Annotated[User, Depends(current_user)]
Admin = Annotated[User, Depends(require_admin)]


def _can_see_store(user: User, store_id: str) -> bool:
    return user.role is UserRole.HR_ADMIN or user.store_id == store_id


def _out(emp: Employee, user: User) -> EmployeeOut:
    """Sensitive fields (email, hourly rate) are only filled for hr_admin."""
    out = EmployeeOut.model_validate(emp, from_attributes=True)
    if user.role is not UserRole.HR_ADMIN:
        out.email = None
        out.hourly_rate = None
    return out


def _load_authorised(conn: psycopg.Connection, employee_id: str, user: User) -> Employee:
    emp = repo.get_employee(conn, employee_id)
    if emp is None:
        raise HTTPException(404, "employee not found")
    if not _can_see_store(user, emp.store_id):  # per-object check (OWASP A01)
        raise HTTPException(403, "not allowed to access this employee")
    return emp


@router.get("/employees/{employee_id}", response_model=EmployeeOut)
def get_employee(employee_id: str, conn: Conn, user: CurrentUser) -> EmployeeOut:
    return _out(_load_authorised(conn, employee_id, user), user)


class EmployeePage(BaseModel):
    items: list[EmployeeOut]
    total: int
    limit: int
    offset: int


@router.get("/employees", response_model=EmployeePage)
def list_employees(
    conn: Conn,
    user: CurrentUser,
    store: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> EmployeePage:
    if user.role is UserRole.STORE_MANAGER:
        if store is not None and store != user.store_id:
            raise HTTPException(403, "not allowed to list another store")
        store = user.store_id
    rows, total = repo.list_employees(conn, store=store, limit=limit, offset=offset)
    return EmployeePage(
        items=[_out(e, user) for e in rows], total=total, limit=limit, offset=offset
    )


class PayOut(BaseModel):
    employee_id: str
    week: date
    contract_hours: str
    hourly_rate: str
    gross: str


@router.get("/employees/{employee_id}/pay", response_model=PayOut)
def employee_pay(employee_id: str, week: date, conn: Conn, user: Admin) -> PayOut:
    emp = _load_authorised(conn, employee_id, user)
    gross = weekly_gross(emp.hourly_rate, emp.contract_hours)
    return PayOut(
        employee_id=emp.employee_id,
        week=week,
        contract_hours=str(emp.contract_hours),
        hourly_rate=str(emp.hourly_rate),
        gross=str(gross),
    )


@router.get("/sync-runs")
def sync_runs(
    conn: Conn, user: Admin, limit: int = Query(50, ge=1, le=500)
) -> list[dict[str, Any]]:
    return repo.list_runs(conn, limit)


class StartRun(BaseModel):
    mode: Literal["full", "delta"] = "delta"
    dry_run: bool = False


@router.post("/sync-runs", status_code=202)
def start_sync_run(
    body: StartRun,
    request: Request,
    background: BackgroundTasks,
    conn: Conn,
    user: Admin,
    idempotency_key: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    if not idempotency_key:
        raise HTTPException(400, "Idempotency-Key header required")
    run_id = uuid.uuid4().hex[:12]
    claim = {"run_id": run_id, "request": body.model_dump()}
    existing = repo.claim_idempotency_key(conn, idempotency_key, "POST /sync-runs", claim)
    conn.commit()
    if existing is not None:
        if existing["request"] != body.model_dump():
            raise HTTPException(422, "Idempotency-Key reused with a different request")
        return JSONResponse(
            {"run_id": existing["run_id"], "status": "accepted"},
            status_code=202,
            headers={"Idempotent-Replay": "true"},
        )
    background.add_task(request.app.state.runner, run_id=run_id, **body.model_dump())
    return JSONResponse({"run_id": run_id, "status": "accepted"}, status_code=202)


@router.get("/reports/reconciliation", response_model=ReconciliationReport)
def reconciliation_report(request: Request, conn: Conn, user: Admin) -> ReconciliationReport:
    """Compare the live SF export with the hub table: what HR asks for when numbers differ."""
    hub_rows, _ = repo.list_employees(conn, store=None, limit=1_000_000, offset=0)
    return reconcile(request.app.state.sf_export(), hub_rows)
