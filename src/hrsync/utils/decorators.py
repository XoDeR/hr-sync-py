import functools
import logging
import random
import time
from collections.abc import Callable
from typing import ParamSpec, TypeVar

from hrsync.domain.errors import RetryableError
from hrsync.utils.timing import Timer

P = ParamSpec("P")
R = TypeVar("R")

logger = logging.getLogger(__name__)


def retry(
    *,
    max_attempts: int = 5,
    base_delay: float = 0.5,
    max_delay: float = 30.0,
    sleep: Callable[[float], None] = time.sleep,
    rng: random.Random | None = None,
) -> Callable[[Callable[P, R]], Callable[P, R]]:
    """Retry on RetryableError with exponential backoff and full jitter.

    A server-provided Retry-After wins over the computed delay. PermanentError and all
    other exceptions propagate immediately. Options are keyword-only on purpose.
    """
    jitter = rng or random.Random()  # noqa: S311 - backoff jitter, not security

    def decorator(func: Callable[P, R]) -> Callable[P, R]:
        @functools.wraps(func)
        def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            attempt = 1
            while True:
                try:
                    return func(*args, **kwargs)
                except RetryableError as exc:
                    if attempt >= max_attempts:
                        raise
                    if exc.retry_after is not None:
                        delay = min(exc.retry_after, max_delay)
                    else:
                        delay = jitter.uniform(0, min(max_delay, base_delay * 2 ** (attempt - 1)))
                    logger.warning(
                        "retrying %s",
                        func.__name__,
                        extra={"attempt": attempt, "delay": round(delay, 3), "error": str(exc)},
                    )
                    sleep(delay)
                    attempt += 1

        return wrapper

    return decorator


def timed(func: Callable[P, R]) -> Callable[P, R]:
    """Log the duration of each call."""

    @functools.wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        with Timer() as t:
            try:
                return func(*args, **kwargs)
            finally:
                logger.info(
                    "step finished",
                    extra={"step": func.__name__, "duration_s": round(t.elapsed, 4)},
                )

    return wrapper


def log_call(func: Callable[P, R]) -> Callable[P, R]:
    """Log entry and failure of a call (never its arguments: they may hold personal data)."""

    @functools.wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        logger.info("call started", extra={"step": func.__name__})
        try:
            return func(*args, **kwargs)
        except Exception:
            logger.exception("call failed", extra={"step": func.__name__})
            raise

    return wrapper