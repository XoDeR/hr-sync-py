import json
import logging
import re
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

run_id_var: ContextVar[str | None] = ContextVar("run_id", default=None)

SENSITIVE_KEYS = frozenset({"bsn", "iban", "salary", "email", "hourly_rate", "password", "token"})
MASK = "***"
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{10,30}\b")
_STANDARD = set(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {"message", "asctime"}


def mask_text(text: str) -> str:
    return _IBAN.sub(MASK, _EMAIL.sub(MASK, text))


def _mask_value(key: str, value: Any) -> Any:
    if key.lower() in SENSITIVE_KEYS:
        return MASK
    if isinstance(value, dict):
        return {k: _mask_value(str(k), v) for k, v in value.items()}
    if isinstance(value, str):
        return mask_text(value)
    return value


class PiiMaskFilter(logging.Filter):
    """Mask sensitive extras by key, and emails/IBANs inside message text."""

    def filter(self, record: logging.LogRecord) -> bool:
        for key in set(record.__dict__) - _STANDARD:
            setattr(record, key, _mask_value(key, record.__dict__[key]))
        record.msg = mask_text(record.getMessage())
        record.args = None
        return True


class RunIdFilter(logging.Filter):
    """Attach the current run_id (context variable) unless the call set one explicitly."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not hasattr(record, "run_id"):
            rid = run_id_var.get()
            if rid is not None:
                record.run_id = rid
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        data: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key in record.__dict__.keys() - _STANDARD:
            data[key] = record.__dict__[key]
        if record.exc_info:
            data["exc"] = mask_text(self.formatException(record.exc_info))
        return json.dumps(data, default=str)


def setup_logging(level: int = logging.INFO) -> None:
    """Configure the root logger once: one JSON line per record, PII masked."""
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    handler.addFilter(RunIdFilter())
    handler.addFilter(PiiMaskFilter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    logging.getLogger("httpx").setLevel(logging.WARNING)