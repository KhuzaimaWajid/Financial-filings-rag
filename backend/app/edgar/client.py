"""HTTP client for SEC EDGAR: identifying header, shared rate limit, careful retries.

Policy (SEC fair-access rules): <= 10 requests/second and a User-Agent that
identifies the caller. Exceeding the limit gets the IP blocked for ~10 minutes.

  * Every request first takes a token from the shared (Redis) bucket.
  * 429 or 403 -> assume we tripped the limit: start a shared cool-down so *all*
    workers pause, then raise ThrottledError. The Celery task retries later
    instead of holding a worker slot.
  * 5xx / network errors -> short exponential backoff, retried inline.
  * 404 and other 4xx -> PermanentEdgarError, not retried.
"""

from __future__ import annotations

import json
import random
import time
from typing import Any, Callable, Dict, Optional

import requests

from app.edgar.fetcher import validate_user_agent
from app.ratelimit import RateLimiter, RateLimitTimeout


class EdgarError(Exception):
    """Base class for EDGAR failures."""


class TransientEdgarError(EdgarError):
    """Worth retrying later (throttling, 5xx, network, local rate-limit timeout)."""


class ThrottledError(TransientEdgarError):
    def __init__(self, message: str, retry_after: float):
        super().__init__(message)
        self.retry_after = retry_after


class PermanentEdgarError(EdgarError):
    """Retrying will not help (404, malformed request, bad document)."""


class EdgarClient:
    def __init__(
        self,
        user_agent: str,
        limiter: RateLimiter,
        session: Optional[Any] = None,
        *,
        max_retries: int = 4,
        backoff_base: float = 2.0,
        backoff_max: float = 60.0,
        throttle_cooldown: float = 60.0,
        throttle_cooldown_max: float = 600.0,
        timeout: float = 30.0,
        acquire_timeout: float = 120.0,
        sleep: Callable[[float], None] = time.sleep,
        rng: Callable[[], float] = random.random,
    ):
        self.user_agent = validate_user_agent(user_agent)
        self.limiter = limiter
        self.session = session if session is not None else requests.Session()
        self.max_retries = max_retries
        self.backoff_base = backoff_base
        self.backoff_max = backoff_max
        self.throttle_cooldown = throttle_cooldown
        self.throttle_cooldown_max = throttle_cooldown_max
        self.timeout = timeout
        self.acquire_timeout = acquire_timeout
        self._sleep = sleep
        self._rng = rng

    @property
    def headers(self) -> Dict[str, str]:
        return {"User-Agent": self.user_agent, "Accept-Encoding": "gzip, deflate"}

    def get_bytes(self, url: str) -> bytes:
        last_error: Optional[str] = None
        for attempt in range(self.max_retries + 1):
            try:
                self.limiter.acquire(timeout=self.acquire_timeout)
            except RateLimitTimeout as exc:
                raise TransientEdgarError(f"local rate limiter busy: {exc}") from exc

            try:
                resp = self.session.get(url, headers=self.headers, timeout=self.timeout)
            except requests.RequestException as exc:
                last_error = f"network error: {exc}"
                self._backoff(attempt)
                continue

            status = resp.status_code
            if status == 200:
                return bytes(resp.content)
            if status in (429, 403):
                retry_after = self._retry_after(resp)
                cooldown = max(retry_after, self.throttle_cooldown)
                cooldown = min(cooldown, self.throttle_cooldown_max)
                self.limiter.block(cooldown)  # every worker waits, not just this one
                raise ThrottledError(f"HTTP {status} from SEC for {url}", retry_after=cooldown)
            if status >= 500:
                last_error = f"HTTP {status}"
                self._backoff(attempt)
                continue
            raise PermanentEdgarError(f"HTTP {status} for {url}")
        raise TransientEdgarError(f"gave up on {url} after {self.max_retries + 1} attempts: {last_error}")

    def get_json(self, url: str) -> Any:
        data = self.get_bytes(url)
        try:
            return json.loads(data)
        except ValueError as exc:
            raise PermanentEdgarError(f"invalid JSON from {url}") from exc

    # -- internals -----------------------------------------------------------

    def _backoff(self, attempt: int) -> None:
        if attempt >= self.max_retries:
            return  # last attempt failed; the loop will raise
        delay = min(self.backoff_max, self.backoff_base ** attempt)
        self._sleep(delay * (1.0 + 0.25 * self._rng()))

    @staticmethod
    def _retry_after(resp: Any) -> float:
        raw = None
        try:
            raw = resp.headers.get("Retry-After")
        except AttributeError:
            return 0.0
        try:
            return max(0.0, float(raw)) if raw is not None else 0.0
        except (TypeError, ValueError):
            return 0.0
