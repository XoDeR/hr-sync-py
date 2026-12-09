class IntegrationError(Exception):
    """Base class IntegrationError"""


class RetryableError(IntegrationError):
    """Transient failure (429, 5xx, timeouts): safe to retry."""

    def __init__(self, message: str, *, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class PermanentError(IntegrationError):
    """Failure that retrying will not fix (400, validation)."""