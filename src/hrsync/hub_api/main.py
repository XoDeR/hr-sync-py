import logging
from collections.abc import Callable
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


def create_app(
    *,
    dsn: str | None = None,
    tokens: str | None = None,
    runner: Callable[..., Any] | None = None,
) -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="HR Sync Hub")
    app.state.dsn = dsn or settings.database_dsn.get_secret_value()
    app.state.tokens = parse_tokens(tokens or settings.api_tokens.get_secret_value())
    app.state.runner = runner or _default_runner
    app.include_router(router)
    return app


def app_factory() -> FastAPI:
    """uvicorn --factory hrsync.hub_api.main:app_factory"""
    return create_app()