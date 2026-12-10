import logging
import random
import time

import pytest

from hrsync.domain.errors import PermanentError, RetryableError
from hrsync.utils.decorators import log_call, retry, timed
from hrsync.utils.timing import Timer


def test_retry_succeeds_after_transient_failures() -> None:
    sleeps: list[float] = []
    calls = {"n": 0}

    @retry(max_attempts=4, base_delay=1.0, sleep=sleeps.append, rng=random.Random(1))
    def flaky(x: int, *, y: int = 0) -> int:
        calls["n"] += 1
        if calls["n"] < 3:
            raise RetryableError("503")
        return x + y

    assert flaky(1, y=2) == 3
    assert calls["n"] == 3
    assert len(sleeps) == 2
    assert 0 <= sleeps[0] <= 1.0
    assert 0 <= sleeps[1] <= 2.0


def test_retry_gives_up_and_reraises() -> None:
    @retry(max_attempts=3, sleep=lambda _: None)
    def always() -> None:
        raise RetryableError("nope")

    with pytest.raises(RetryableError):
        always()


def test_retry_does_not_retry_permanent() -> None:
    calls = {"n": 0}

    @retry(sleep=lambda _: None)
    def bad() -> None:
        calls["n"] += 1
        raise PermanentError("400")

    with pytest.raises(PermanentError):
        bad()
    assert calls["n"] == 1


def test_retry_honours_retry_after() -> None:
    sleeps: list[float] = []
    calls = {"n": 0}

    @retry(sleep=sleeps.append)
    def limited() -> str:
        calls["n"] += 1
        if calls["n"] == 1:
            raise RetryableError("429", retry_after=7)
        return "ok"

    assert limited() == "ok"
    assert sleeps == [7]


def test_decorators_preserve_metadata() -> None:
    @timed
    @log_call
    def documented() -> None:
        """doc"""

    assert documented.__name__ == "documented"
    assert documented.__doc__ == "doc"


def test_timed_logs_duration(caplog: pytest.LogCaptureFixture) -> None:
    @timed
    def work() -> int:
        return 1

    with caplog.at_level(logging.INFO, logger="hrsync.utils.decorators"):
        assert work() == 1
    rec = next(r for r in caplog.records if r.getMessage() == "step finished")
    assert rec.step == "work"  # type: ignore[attr-defined]


def test_log_call_logs_and_reraises(caplog: pytest.LogCaptureFixture) -> None:
    @log_call
    def boom() -> None:
        raise ValueError("x")

    with caplog.at_level(logging.INFO), pytest.raises(ValueError):
        boom()
    assert any(r.getMessage() == "call failed" for r in caplog.records)


def test_timer_measures() -> None:
    with Timer() as t:
        time.sleep(0.02)
    assert t.elapsed >= 0.015