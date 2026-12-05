"""A very small key-value interface (strings and counters with expiry).

Redis in production, a dict in tests. The answer cache and the token budget only need this.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable, Dict, Optional, Protocol, Tuple


class KV(Protocol):
    def get(self, key: str) -> Optional[str]: ...

    def set(self, key: str, value: str, ttl_seconds: int) -> None: ...

    def incrby(self, key: str, amount: int, ttl_seconds: int) -> int:
        """Atomically add to a counter (creating it at 0), refresh its expiry, return the new value."""

    def get_int(self, key: str) -> int: ...


class InMemoryKV:
    def __init__(self, clock: Callable[[], float] = time.time):
        self._clock = clock
        self._data: Dict[str, Tuple[str, float]] = {}
        self._lock = threading.Lock()

    def _live(self, key: str) -> Optional[str]:
        item = self._data.get(key)
        if item is None:
            return None
        value, expires = item
        if expires <= self._clock():
            del self._data[key]
            return None
        return value

    def get(self, key: str) -> Optional[str]:
        with self._lock:
            return self._live(key)

    def set(self, key: str, value: str, ttl_seconds: int) -> None:
        with self._lock:
            self._data[key] = (value, self._clock() + ttl_seconds)

    def incrby(self, key: str, amount: int, ttl_seconds: int) -> int:
        with self._lock:
            current = int(self._live(key) or 0) + amount
            self._data[key] = (str(current), self._clock() + ttl_seconds)
            return current

    def get_int(self, key: str) -> int:
        with self._lock:
            return int(self._live(key) or 0)


class RedisKV:
    def __init__(self, client: Any):
        self._client = client

    @staticmethod
    def _text(value: Any) -> Optional[str]:
        if value is None:
            return None
        return value.decode() if isinstance(value, bytes) else str(value)

    def get(self, key: str) -> Optional[str]:
        return self._text(self._client.get(key))

    def set(self, key: str, value: str, ttl_seconds: int) -> None:
        self._client.set(key, value, ex=ttl_seconds)

    def incrby(self, key: str, amount: int, ttl_seconds: int) -> int:
        pipe = self._client.pipeline()
        pipe.incrby(key, amount)
        pipe.expire(key, ttl_seconds)
        new_value, _ = pipe.execute()
        return int(new_value)

    def get_int(self, key: str) -> int:
        return int(self._text(self._client.get(key)) or 0)
