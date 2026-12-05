"""Per-user abuse and cost protection: request rate limit and a daily token budget."""

from __future__ import annotations

import math
import time
from datetime import datetime, timezone
from typing import Callable

from app.answer.kv import KV
from app.ratelimit import RateLimiter, TokenBucketBackend


class RateLimited(Exception):
    def __init__(self, retry_after: float):
        super().__init__(f"too many requests; retry in {math.ceil(retry_after)}s")
        self.retry_after = retry_after


class BudgetExceeded(Exception):
    def __init__(self, used: int, limit: int, resets_in: float):
        super().__init__(f"daily token budget used up ({used}/{limit}); resets in {math.ceil(resets_in)}s")
        self.used = used
        self.limit = limit
        self.resets_in = resets_in


class UserRateLimiter:
    """Token bucket per user: `per_minute` sustained, `burst` at once."""

    def __init__(self, backend: TokenBucketBackend, per_minute: float, burst: float):
        self._backend = backend
        self._rate = per_minute / 60.0
        self._burst = burst

    def check(self, user_id: int) -> None:
        limiter = RateLimiter(self._backend, f"ratelimit:user:{user_id}", self._rate, self._burst)
        wait = limiter.try_acquire()
        if wait > 0:
            raise RateLimited(wait)


class TokenBudget:
    """Counts LLM tokens per user per UTC day.

    `check` runs before a request, `charge` after it, so one request can overshoot the
    limit by its own size, which is the price of not holding a lock across an LLM call.
    """

    def __init__(self, kv: KV, daily_limit: int, clock: Callable[[], float] = time.time):
        self._kv = kv
        self._limit = daily_limit
        self._clock = clock

    def _day(self) -> str:
        return datetime.fromtimestamp(self._clock(), tz=timezone.utc).strftime("%Y%m%d")

    def _key(self, user_id: int) -> str:
        return f"budget:{user_id}:{self._day()}"

    def _seconds_to_reset(self) -> float:
        now = datetime.fromtimestamp(self._clock(), tz=timezone.utc)
        tomorrow = (now.replace(hour=0, minute=0, second=0, microsecond=0)).timestamp() + 86400
        return max(1.0, tomorrow - now.timestamp())

    def used(self, user_id: int) -> int:
        return self._kv.get_int(self._key(user_id))

    def check(self, user_id: int) -> None:
        used = self.used(user_id)
        if used >= self._limit:
            raise BudgetExceeded(used, self._limit, self._seconds_to_reset())

    def charge(self, user_id: int, tokens: int) -> int:
        if tokens <= 0:
            return self.used(user_id)
        return self._kv.incrby(self._key(user_id), tokens, 2 * 86400)
