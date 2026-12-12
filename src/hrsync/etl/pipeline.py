"""ETL pipeline: extract (SF) -> transform (validate) -> load (PostgreSQL)."""

import asyncio
import json
import logging
import uuid
from collections.abc import Callable, Iterable, Iterator
from datetime import UTC, datetime
from itertools import batched
from pathlib import Path
from typing import Any, Literal

from pydantic import ValidationError

from hrsync.clients.base import PushResult, TargetSystem
from hrsync.clients.sf_client import SfClient
from hrsync.db import repo
from hrsync.db.connection import transaction
from hrsync.domain.errors import PermanentError
from hrsync.domain.models import SfEmployee
from hrsync.domain.records import Employee, RunStats
from hrsync.etl import delta
from hrsync.logging_setup import run_id_var
from hrsync.utils.decorators import timed

logger = logging.getLogger(__name__)

Mode = Literal["full", "delta"]


def _utcnow() -> datetime:
    return datetime.now(UTC)


def transform(
    raw_records: Iterable[dict[str, Any]],
    rejects: list[dict[str, Any]] | None = None,
) -> Iterator[Employee]:
    """Validate raw SF records lazily. Invalid ones are appended to `rejects`, never fatal.

    The raw dict is never modified: it is kept as evidence in the reject file.
    """
    if rejects is None:  # not `rejects=[]`: a shared default list would leak between runs
        rejects = []
    for raw in raw_records:
        try:
            yield SfEmployee.model_validate(raw).to_employee()
        except ValidationError as exc:
            rejects.append(
                {
                    "employee_id": raw.get("personIdExternal"),
                    "errors": json.loads(exc.json(include_url=False, include_input=False)),
                    "record": raw,
                }
            )


def _counted(records: Iterable[dict[str, Any]], stats: RunStats) -> Iterator[dict[str, Any]]:
    for rec in records:
        stats.extracted += 1
        yield rec


def write_rejects(directory: Path, run_id: str, rejects: list[dict[str, Any]]) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{run_id}.json"
    path.write_text(json.dumps(rejects, indent=2, default=str), encoding="utf-8")
    return path


def write_failed(directory: Path, run_id: str, failed: list[tuple[str, str]]) -> Path:
    """Per-employee push failures, kept for a re-run (`hrsync repush`)."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{run_id}.json"
    items = [{"employee_id": emp_id, "reason": reason} for emp_id, reason in failed]
    path.write_text(json.dumps(items, indent=2), encoding="utf-8")
    return path


@timed
def push(*, target: TargetSystem, dsn: str, employee_ids: list[str]) -> PushResult:
    """Push the current rows of the given employees to the target system."""
    with transaction(dsn) as conn:
        employees = repo.get_employees(conn, employee_ids)
    return asyncio.run(target.send(employees))


@timed
def run(
    *,
    mode: Mode,
    sf: SfClient,
    dsn: str,
    batch_size: int = 500,
    dry_run: bool = False,
    reject_dir: Path = Path("rejects"),
    target: TargetSystem | None = None,
    run_id: str | None = None,
    failed_dir: Path = Path("failed"),
    now: Callable[[], datetime] = _utcnow,
) -> RunStats:
    """Run one sync. Keyword-only so `dry_run=True` can never be passed by accident."""
    stats = RunStats(run_id=run_id or uuid.uuid4().hex[:12], mode=mode)
    token = run_id_var.set(stats.run_id)  # every log line of this run carries the run_id
    try:
        return _run(
            stats, sf=sf, dsn=dsn, batch_size=batch_size, dry_run=dry_run,
            reject_dir=reject_dir, target=target, failed_dir=failed_dir, now=now,
        )  # fmt: skip
    finally:
        run_id_var.reset(token)


def _run(
    stats: RunStats,
    *,
    sf: SfClient,
    dsn: str,
    batch_size: int,
    dry_run: bool,
    reject_dir: Path,
    target: TargetSystem | None,
    failed_dir: Path,
    now: Callable[[], datetime],
) -> RunStats:
    mode: Mode = stats.mode  # type: ignore[assignment]
    extra = {"run_id": stats.run_id}
    logger.info("run started", extra={**extra, "mode": mode, "dry_run": dry_run})
    if not dry_run:
        with transaction(dsn) as conn:
            repo.start_run(conn, stats.run_id, mode, now())
    try:
        extract_transform_load(
            stats, mode=mode, sf=sf, dsn=dsn, batch_size=batch_size, dry_run=dry_run
        )
        if not stats.reconciles():
            raise PermanentError(
                f"counts do not reconcile: extracted={stats.extracted} "
                f"loaded={stats.loaded} rejected={stats.rejected}"
            )
    except Exception:
        logger.exception("run failed", extra=extra)
        if not dry_run:
            _finish(dsn, stats, "failed", now())
        raise
    if stats.rejects and not dry_run:
        path = write_rejects(reject_dir, stats.run_id, stats.rejects)
        logger.warning("rejects written", extra={**extra, "path": str(path)})
    if target is not None and stats.changed_ids:
        if dry_run:
            logger.info(
                "dry run: push skipped", extra={**extra, "would_push": len(stats.changed_ids)}
            )
        else:
            result = push(target=target, dsn=dsn, employee_ids=stats.changed_ids)
            stats.pushed = result.sent
            stats.failed = len(result.failed)
            if result.failed:
                path = write_failed(failed_dir, stats.run_id, result.failed)
                logger.warning("push failures written", extra={**extra, "path": str(path)})
    if not dry_run:
        _finish(dsn, stats, "success", now())
    logger.info(
        "run finished",
        extra={
            **extra,
            "extracted": stats.extracted,
            "loaded": stats.loaded,
            "rejected": stats.rejected,
            "pushed": stats.pushed,
            "failed": stats.failed,
        },
    )
    return stats


def _finish(dsn: str, stats: RunStats, status: str, finished_at: datetime) -> None:
    with transaction(dsn) as conn:
        repo.finish_run(
            conn,
            stats.run_id,
            status=status,
            finished_at=finished_at,
            extracted=stats.extracted,
            loaded=stats.loaded,
            rejected=stats.rejected,
            pushed=stats.pushed,
            failed=stats.failed,
        )


@timed
def extract_transform_load(
    stats: RunStats, *, mode: Mode, sf: SfClient, dsn: str, batch_size: int, dry_run: bool
) -> None:
    """Extract -> transform -> load in one transaction; watermark saved only if all succeeded."""
    with transaction(dsn) as conn:
        watermark = repo.read_watermark(conn, delta.SOURCE)
        since = delta.since_from_watermark(watermark) if mode == "delta" else None
        if mode == "delta" and since is None:
            logger.info("no watermark yet: delta run falls back to a full extract")
        rejects: list[dict[str, Any]] = []
        employees = transform(_counted(sf.fetch_employees(since=since), stats), rejects)
        seen_max: datetime | None = None
        for batch in batched(employees, batch_size):
            batch_max = max(e.last_modified for e in batch)
            seen_max = batch_max if seen_max is None else max(seen_max, batch_max)
            if dry_run:
                stats.loaded += len(batch)
                continue
            changed, failed = repo.upsert_many(conn, batch)
            stats.loaded += len(batch) - len(failed)
            stats.changed_ids.extend(changed)
            for emp, reason in failed:
                rejects.append(
                    {"employee_id": emp.employee_id, "errors": [{"msg": reason}], "record": None}
                )
        stats.rejects = rejects
        stats.rejected = len(rejects)
        new_mark = delta.advance_watermark(watermark, seen_max)
        if not dry_run and new_mark is not None and new_mark != watermark:
            repo.write_watermark(conn, delta.SOURCE, new_mark)
