"""HTTP downloads for exchange data (chunk 5): a rate limit, retries with backoff, and a clear 404.

Exchange data are public; no key is ever sent. Only the scheme and host of a URL are logged.
"""

from __future__ import annotations

import logging
import random
import time
from typing import Any

import httpx

from ch1runs import __version__
from ch1runs.rpc import RateLimiter, redact

log = logging.getLogger("ch1runs.http")


class HttpError(Exception):
    """A request that failed for good (after retries, or with a status that retrying cannot fix)."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class NotFound(HttpError):
    """404: the file or product does not exist."""


class HttpClient:
    def __init__(self, *, per_second: float = 5.0, timeout: float = 60.0, max_retries: int = 6):
        self._http = httpx.Client(timeout=httpx.Timeout(timeout, connect=30.0), follow_redirects=True,
                                  headers={"User-Agent": f"ch1runs/{__version__} (academic research)"})
        self._limiter = RateLimiter(per_second)
        self.max_retries = int(max_retries)
        self.requests = 0
        self.bytes = 0

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> HttpClient:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def _backoff(self, attempt: int, retry_after: str | None = None) -> None:
        if retry_after and retry_after.isdigit():
            time.sleep(min(120.0, float(retry_after)))
            return
        time.sleep(min(60.0, 2.0 ** attempt) * (0.5 + random.random()))

    def get(self, url: str, params: dict[str, Any] | None = None) -> httpx.Response:
        """GET with retries on rate limits, server errors and dropped connections; 404 raises NotFound."""
        where = redact(url)
        last = ""
        for attempt in range(self.max_retries + 1):
            self._limiter.wait()
            self.requests += 1
            try:
                resp = self._http.get(url, params=params)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last = f"transport error: {type(exc).__name__}"
            else:
                if resp.status_code == 200:
                    self.bytes += len(resp.content)
                    return resp
                if resp.status_code == 404:
                    raise NotFound(f"{where}: not found", status=404)
                if resp.status_code == 429 or resp.status_code >= 500:
                    last = f"HTTP {resp.status_code}"
                    if attempt < self.max_retries:
                        log.debug("%s: %s, retrying", where, last)
                        self._backoff(attempt, resp.headers.get("retry-after"))
                        continue
                    break
                raise HttpError(f"{where}: HTTP {resp.status_code}: {resp.text[:200]}", status=resp.status_code)
            if attempt < self.max_retries:
                self._backoff(attempt)
        raise HttpError(f"{where}: {last} after {self.max_retries + 1} attempts")
