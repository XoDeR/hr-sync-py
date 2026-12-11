import argparse
import logging
import sys
from collections.abc import Sequence

from hrsync.clients.base import make_client
from hrsync.clients.sf_client import SfClient
from hrsync.config import get_settings
from hrsync.db.connection import apply_schema, transaction
from hrsync.domain.errors import IntegrationError
from hrsync.domain.records import RunStats
from hrsync.etl import pipeline

logger = logging.getLogger(__name__)


def run_sync(*, mode: pipeline.Mode, batch_size: int, dry_run: bool) -> RunStats:
    settings = get_settings()
    dsn = settings.database_dsn.get_secret_value()
    with make_client(
        settings.sf_base_url,
        settings.sf_token.get_secret_value(),
        timeout=settings.http_timeout,
    ) as http:
        return pipeline.run(
            mode=mode, sf=SfClient(http), dsn=dsn, batch_size=batch_size, dry_run=dry_run
        )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hrsync")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="sync employees from SuccessFactors into the hub")
    run.add_argument("--mode", choices=["full", "delta"], default="delta")
    run.add_argument("--batch-size", type=int, default=500)
    run.add_argument("--dry-run", action="store_true", help="extract and validate only")
    sub.add_parser("migrate", help="apply sql/*.sql to the database")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    args = build_parser().parse_args(argv)
    if args.command == "migrate":
        with transaction(get_settings().database_dsn.get_secret_value()) as conn:
            apply_schema(conn)
        print("schema applied")
        return 0
    if args.batch_size < 1:
        print("--batch-size must be >= 1", file=sys.stderr)
        return 2
    try:
        stats = run_sync(mode=args.mode, batch_size=args.batch_size, dry_run=args.dry_run)
    except IntegrationError as exc:
        print(f"run failed: {exc}", file=sys.stderr)
        return 1
    print(
        f"run {stats.run_id} ({stats.mode}{', dry-run' if args.dry_run else ''}): "
        f"extracted={stats.extracted} loaded={stats.loaded} rejected={stats.rejected} "
        f"changed={len(stats.changed_ids)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())