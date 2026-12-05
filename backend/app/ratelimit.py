"""Token-bucket rate limiting that works across processes.

Used in two places:
  * EDGAR fetching: one bucket shared by every Celery worker, so the *total*
    request rate stays under SEC's 10 requests/second no matter how many
    workers run. A 429/403 trips a shared cool-down that all workers honor.
  * API: one bucket per user to cap /ask request rates.

The Redis backend runs the whole refill-and-take step as one Lua script, so it
is atomic, and it reads the clock from Redis itself (TIME) so workers on
different machines cannot disagree about "now".

A bucket with rate r and capacity c can release at most c + r*t requests in any
window of t seconds. Pick c + r <= limit to stay under a per-second cap.
"""

from __future__ import annotations

import random
import threading
import time
from typing import Any, Callable, Dict, Optional, Protocol, Tuple

TOKEN_BUCKET_LUA = """
local bucket = KEYS[1]
local blocked = KEYS[2]
local rate = tonumber(ARGV[1])
local capacity = tonumber(ARGV[2])
local cost = tonumber(ARGV[3])

local ttl = redis.call('PTTL', blocked)
if ttl > 0 then
  return tostring(ttl / 1000)
end

local t = redis.call('TIME')
local now = tonumber(t[1]) + tonumber(t[2]) / 1000000
local data = redis.call('HMGET', bucket, 'tokens', 'ts')
local tokens = tonumber(data[1])
local ts = tonumber(data[2])
if tokens == nil or ts == nil then
  tokens = capacity
  ts = now
end
tokens = math.min(capacity, tokens + math.max(0, now - ts) * rate)
local wait = 0
if tokens >= cost - 1e-9 then
  tokens = math.max(0, tokens - cost)
else
  wait = (cost - tokens) / rate
end
redis.call('HSET', bucket, 'tokens', tostring(tokens), 'ts', tostring(now))
redis.call('PEXPIRE', bucket, math.ceil(capacity / rate * 1000) + 1000)
return tostring(wait)
"""


_EPSILON = 1e-9


class RateLimitTimeout(Exception):
    """Could not get a token within the allowed waiting time."""

    def __init__(self, wait_seconds: float):
        super().__init__(f"rate limit: would need to wait {wait_seconds:.1f}s")
        self.wait_seconds = wait_seconds


class TokenBucketBackend(Protocol):
    def take(self, key: str, rate: float, capacity: float, cost: float = 1.0) -> float:
        """Take `cost` tokens. Return 0.0 on success, else seconds to wait."""

    def block(self, key: str, seconds: float) -> None:
        """Make every taker of `key` wait at least `seconds` (shared cool-down)."""


class InMemoryTokenBucket:
    """Same algorithm as the Lua script, for one process (tests, local dev)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._state: Dict[str, Tuple[float, float]] = {}
        self._blocked_until: Dict[str, float] = {}
        self._lock = threading.Lock()

    def take(self, key: str, rate: float, capacity: float, cost: float = 1.0) -> float:
        with self._lock:
            now = self._clock()
            until = self._blocked_until.get(key, 0.0)
            if until > now:
                return until - now
            tokens, ts = self._state.get(key, (capacity, now))
            tokens = min(capacity, tokens + max(0.0, now - ts) * rate)
            wait = 0.0
            if tokens >= cost - _EPSILON:  # float rounding must not strand a caller
                tokens = max(0.0, tokens - cost)
            else:
                wait = (cost - tokens) / rate
            self._state[key] = (tokens, now)
            return wait

    def block(self, key: str, seconds: float) -> None:
        with self._lock:
            self._blocked_until[key] = max(
                self._blocked_until.get(key, 0.0), self._clock() + seconds
            )


class RedisTokenBucket:
    """Atomic, cluster-wide token bucket. `client` is a redis.Redis instance."""

    def __init__(self, client: Any):
        self._client = client
        self._script = client.register_script(TOKEN_BUCKET_LUA)

    @staticmethod
    def _block_key(key: str) -> str:
        return f"{key}:block"

    def take(self, key: str, rate: float, capacity: float, cost: float = 1.0) -> float:
        reply = self._script(keys=[key, self._block_key(key)], args=[rate, capacity, cost])
        if isinstance(reply, bytes):
            reply = reply.decode()
        return float(reply)

    def block(self, key: str, seconds: float) -> None:
        block_key = self._block_key(key)
        millis = max(1, int(seconds * 1000))
        current = self._client.pttl(block_key)
        if current is None or current < millis:
            self._client.set(block_key, "1", px=millis)


class RateLimiter:
    """A named bucket plus blocking (`acquire`) and non-blocking (`try_acquire`) use."""

    def __init__(
        self,
        backend: TokenBucketBackend,
        key: str,
        rate: float,
        capacity: float,
        *,
        sleep: Callable[[float], None] = time.sleep,
        rng: Callable[[], float] = random.random,
        jitter: float = 0.1,
    ):
        if rate <= 0 or capacity < 1:
            raise ValueError("rate must be > 0 and capacity >= 1")
        self.backend = backend
        self.key = key
        self.rate = rate
        self.capacity = capacity
        self._sleep = sleep
        self._rng = rng
        self._jitter = jitter

    def try_acquire(self, cost: float = 1.0) -> float:
        """0.0 if a token was taken, otherwise seconds until one is available."""
        return self.backend.take(self.key, self.rate, self.capacity, cost)

    def acquire(self, timeout: Optional[float] = 120.0, cost: float = 1.0) -> float:
        """Block until a token is taken. Returns total seconds slept.

        Raises RateLimitTimeout if the wait would exceed `timeout` seconds.
        """
        slept = 0.0
        while True:
            wait = self.try_acquire(cost)
            if wait <= 0:
                return slept
            delay = max(wait * (1.0 + self._jitter * self._rng()), 1e-6)
            if timeout is not None and slept + delay > timeout:
                raise RateLimitTimeout(wait)
            self._sleep(delay)
            slept += delay

    def block(self, seconds: float) -> None:
        """Shared cool-down, e.g. after the server answered 429/403."""
        self.backend.block(self.key, seconds)
