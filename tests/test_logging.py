import io
import json
import logging

import pytest

from hrsync.logging_setup import JsonFormatter, PiiMaskFilter, RunIdFilter, run_id_var


@pytest.fixture
def stream() -> io.StringIO:
    return io.StringIO()


@pytest.fixture
def logger(stream: io.StringIO) -> logging.Logger:
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    handler.addFilter(RunIdFilter())
    handler.addFilter(PiiMaskFilter())
    log = logging.getLogger("test.pii")
    log.handlers[:] = [handler]
    log.setLevel(logging.INFO)
    log.propagate = False
    return log


def _lines(stream: io.StringIO) -> list[dict[str, object]]:
    return [json.loads(line) for line in stream.getvalue().splitlines()]


def test_output_is_one_json_line_with_extras(logger: logging.Logger, stream: io.StringIO) -> None:
    logger.info("step finished", extra={"step": "load", "duration_s": 1.5})
    (rec,) = _lines(stream)
    assert rec["step"] == "load"
    assert rec["duration_s"] == 1.5
    assert rec["level"] == "INFO"


def test_sensitive_keys_masked(logger: logging.Logger, stream: io.StringIO) -> None:
    logger.info(
        "x",
        extra={"bsn": "123456782", "iban": "NL91ABNA0417164300", "salary": 3000, "email": "a@b.nl"},
    )
    out = stream.getvalue()
    for secret in ("123456782", "NL91ABNA0417164300", "3000", "a@b.nl"):
        assert secret not in out


def test_pii_in_message_and_nested_dict_masked(logger: logging.Logger, stream: io.StringIO) -> None:
    logger.info(
        "failed for anna@example.com iban NL91ABNA0417164300", extra={"ctx": {"email": "q@q.nl"}}
    )
    out = stream.getvalue()
    assert "anna@example.com" not in out
    assert "NL91ABNA0417164300" not in out
    assert "q@q.nl" not in out


def test_pii_in_exception_text_masked(logger: logging.Logger, stream: io.StringIO) -> None:
    try:
        raise ValueError("bad row for anna@example.com")
    except ValueError:
        logger.exception("boom")
    assert "anna@example.com" not in stream.getvalue()


def test_run_id_correlation(logger: logging.Logger, stream: io.StringIO) -> None:
    token = run_id_var.set("run42")
    try:
        logger.info("one")
        logger.info("two", extra={"run_id": "explicit"})
    finally:
        run_id_var.reset(token)
    logger.info("three")
    one, two, three = _lines(stream)
    assert one["run_id"] == "run42"
    assert two["run_id"] == "explicit"
    assert "run_id" not in three
