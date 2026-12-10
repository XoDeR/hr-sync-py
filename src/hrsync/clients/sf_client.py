import logging
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import Any, TypedDict

import httpx

from hrsync.clients.base import check_response
from hrsync.domain.errors import PermanentError, RetryableError
from hrsync.utils.decorators import retry

logger = logging.getLogger(__name__)

USERS_PATH = "/odata/v2/User"


class SfPageBody(TypedDict):
    results: list[dict[str, Any]]
    __next: str  # noqa: N815 - SF field name


def format_filter(since: datetime) -> str:
    return "lastModifiedDateTime gt " + since.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class SfClient:
    def __init__(
        self,
        client: httpx.Client,
        *,
        max_attempts: int = 5,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._client = client
        # Wrap the single-page fetch (not the generator): a retry re-requests one page only.
        self._get_page = retry(max_attempts=max_attempts, sleep=sleep)(self._get_page_once)

    def _get_page_once(self, url: str, params: dict[str, str] | None) -> dict[str, Any]:
        try:
            response = self._client.get(url, params=params)
        except httpx.TimeoutException as exc:
            raise RetryableError("timeout calling SF") from exc
        except httpx.TransportError as exc:
            raise RetryableError(f"transport error calling SF: {type(exc).__name__}") from exc
        check_response(response)
        try:
            body = response.json()
            d = body["d"]
            if not isinstance(d["results"], list):
                raise TypeError("results is not a list")
        except (ValueError, KeyError, TypeError) as exc:
            raise PermanentError("malformed SF page") from exc
        return dict(d)

    def fetch_employees(self, *, since: datetime | None = None) -> Iterator[dict[str, Any]]:
        """Stream raw employee records page by page, following __next links."""
        url: str | None = USERS_PATH
        params: dict[str, str] | None = {"$filter": format_filter(since)} if since else None
        pages = 0
        while url is not None:
            page = self._get_page(url, params)
            pages += 1
            yield from page["results"]
            url = page.get("__next")
            params = None  # __next already carries the query string
        logger.info("sf extract finished", extra={"pages": pages})