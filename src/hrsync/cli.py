"""Command line entry point: `hrsync run --mode delta --dry-run`.

Thin on purpose: parse arguments, build clients once, call pure functions.
"""

import argparse
import asyncio
import json
import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from hrsync.clients.base import PushResult, make_async_client, make_client
from hrsync.clients.sf_client import SfClient
from hrsync.clients.wfm_client import ThreadedWfmClient, WfmClient
from hrsync.config import get_settings
from hrsync.db import repo
from hrsync.db.connection import apply_schema, transaction
from hrsync.domain.errors import IntegrationError
from hrsync.domain.records import Employee, RunStats
from hrsync.etl import pipeline
from hrsync.etl.reconcile import ReconciliationReport, reconcile
from hrsync.logging_setup import setup_logging
from hrsync.utils.timing import Timer

logger = logging.getLogger(__name__)


def run_sync(
    *,
    mode: pipeline.Mode,
    batch_size: int = 500,
    dry_run: bool = False,
    push: bool = True,
    run_id: str | None = None,
) -> RunStats:
    settings = get_settings()
    dsn = settings.database_dsn.get_secret_value()
    timeout = settings.http_timeout
    with make_client(
        settings.sf_base_url, settings.sf_token.get_secret_value(), timeout=timeout
    ) as http:
        if not push:
            return pipeline.run(
                mode=mode,
                sf=SfClient(http),
                dsn=dsn,
                batch_size=batch_size,
                dry_run=dry_run,
                run_id=run_id,
            )
        # The async client is bound to the event loop that runs the push, so build it lazily.
        target = _LazyWfm()
        return pipeline.run(
            mode=mode, sf=SfClient(http), dsn=dsn, batch_size=batch_size, dry_run=dry_run,
            run_id=run_id,
            target=target,
        )  # fmt: skip


class _LazyWfm:
    """TargetSystem that creates and closes its AsyncClient inside the push's event loop."""

    async def send(self, employees: Sequence[Employee]) -> PushResult:
        settings = get_settings()
        async with make_async_client(
            settings.wfm_base_url,
            settings.wfm_token.get_secret_value(),
            timeout=settings.http_timeout,
        ) as http:
            return await WfmClient(http).send(employees)


def repush(path: Path) -> PushResult:
    """Re-send employees listed in a failed/<run_id>.json file."""
    ids = [item["employee_id"] for item in json.loads(path.read_text(encoding="utf-8"))]
    dsn = get_settings().database_dsn.get_secret_value()
    return pipeline.push(target=_LazyWfm(), dsn=dsn, employee_ids=ids)


def reconcile_now() -> ReconciliationReport:
    settings = get_settings()
    with make_client(
        settings.sf_base_url, settings.sf_token.get_secret_value(), timeout=settings.http_timeout
    ) as http:
        sf_records = list(SfClient(http).fetch_employees())
    with transaction(settings.database_dsn.get_secret_value()) as conn:
        hub_rows, _ = repo.list_employees(conn, store=None, limit=1_000_000, offset=0)
    return reconcile(sf_records, hub_rows)


def bench_push(limit: int) -> dict[str, float]:
    """Push the same employees with asyncio and with a thread pool; return seconds for each."""
    settings = get_settings()
    dsn = settings.database_dsn.get_secret_value()
    with transaction(dsn) as conn:
        rows = conn.execute(
            "SELECT employee_id FROM employee ORDER BY employee_id LIMIT %s", (limit,)
        ).fetchall()
        employees = repo.get_employees(conn, [r[0] for r in rows])
    token = settings.wfm_token.get_secret_value()

    async def run_async() -> None:
        async with make_async_client(settings.wfm_base_url, token) as http:
            await WfmClient(http).send(employees)

    timings: dict[str, float] = {}
    with Timer() as t:
        asyncio.run(run_async())
    timings["asyncio"] = t.elapsed
    with make_client(settings.wfm_base_url, token) as http_sync, Timer() as t:
        ThreadedWfmClient(http_sync).send_sync(employees)
    timings["threads"] = t.elapsed
    return timings


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hrsync")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="sync employees from SuccessFactors into the hub")
    run.add_argument("--mode", choices=["full", "delta"], default="delta")
    run.add_argument("--batch-size", type=int, default=500)
    run.add_argument("--dry-run", action="store_true", help="extract and validate only")
    run.add_argument("--no-push", action="store_true", help="load only, skip pushing to WFM")
    rp = sub.add_parser("repush", help="re-send employees from a failed/<run_id>.json file")
    rp.add_argument("file", type=Path)
    bp = sub.add_parser("bench-push", help="time asyncio vs thread-pool push of N employees")
    bp.add_argument("--limit", type=int, default=100)
    sub.add_parser("reconcile", help="compare the SF export with the hub table")
    sub.add_parser("migrate", help="apply sql/*.sql to the database")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    setup_logging()
    args = build_parser().parse_args(argv)
    if args.command == "migrate":
        with transaction(get_settings().database_dsn.get_secret_value()) as conn:
            apply_schema(conn)
        print("schema applied")
        return 0
    if args.command == "reconcile":
        report = reconcile_now()
        print(report.model_dump_json(indent=2))
        print(f"differences: {report.differences}")
        return 0 if report.differences == 0 else 1
    if args.command == "repush":
        result = repush(args.file)
        print(f"repush: sent={result.sent} failed={len(result.failed)}")
        return 0 if not result.failed else 1
    if args.command == "bench-push":
        for name, seconds in bench_push(args.limit).items():
            print(f"{name}: {seconds:.2f}s")
        return 0
    if args.batch_size < 1:
        print("--batch-size must be >= 1", file=sys.stderr)
        return 2
    try:
        stats = run_sync(
            mode=args.mode,
            batch_size=args.batch_size,
            dry_run=args.dry_run,
            push=not args.no_push,
        )
    except IntegrationError as exc:
        print(f"run failed: {exc}", file=sys.stderr)
        return 1
    print(
        f"run {stats.run_id} ({stats.mode}{', dry-run' if args.dry_run else ''}): "
        f"extracted={stats.extracted} loaded={stats.loaded} rejected={stats.rejected} "
        f"changed={len(stats.changed_ids)} pushed={stats.pushed} failed={stats.failed}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
