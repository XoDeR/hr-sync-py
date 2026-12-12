"""FastAPI app for the central hub."""

import logging
from collections.abc import Callable, Iterable, Iterator
from typing import Any

from fastapi import FastAPI

from hrsync.config import get_settings
from hrsync.hub_api.auth import parse_tokens
from hrsync.hub_api.routes import router

logger = logging.getLogger(__name__)


def _default_runner(*, run_id: str, mode: str, dry_run: bool) -> None:
    from hrsync import cli

    try:
        cli.run_sync(mode=mode, dry_run=dry_run, run_id=run_id)  # type: ignore[arg-type]
    except Exception:
        logger.exception("background sync failed", extra={"run_id": run_id})


def _default_sf_export() -> Iterator[dict[str, Any]]:
    from hrsync.clients.base import make_client
    from hrsync.clients.sf_client import SfClient

    settings = get_settings()
    with make_client(
        settings.sf_base_url, settings.sf_token.get_secret_value(), timeout=settings.http_timeout
    ) as http:
        yield from SfClient(http).fetch_employees()


def create_app(
    *,
    dsn: str | None = None,
    tokens: str | None = None,
    runner: Callable[..., Any] | None = None,
    sf_export: Callable[[], Iterable[dict[str, Any]]] | None = None,
) -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="HR Sync Hub")
    app.state.dsn = dsn or settings.database_dsn.get_secret_value()
    app.state.tokens = parse_tokens(tokens or settings.api_tokens.get_secret_value())
    app.state.runner = runner or _default_runner
    app.state.sf_export = sf_export or _default_sf_export
    app.include_router(router)
    return app


def app_factory() -> FastAPI:
    """uvicorn --factory hrsync.hub_api.main:app_factory"""
    return create_app()
