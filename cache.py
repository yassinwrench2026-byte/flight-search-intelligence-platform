"""In-memory TTL cache for avoiding duplicate SerpAPI calls on Streamlit reruns."""

from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import dataclass
from typing import Any, Generic, TypeVar

T = TypeVar("T")


@dataclass
class _CacheEntry(Generic[T]):
    value: T
    expires_at: float
    stored_at: float


class TTLCache(Generic[T]):
    """Thread-safe bounded in-memory TTL cache."""

    def __init__(self, ttl_seconds: int = 600, max_entries: int = 128) -> None:
        self.ttl_seconds = max(0, int(ttl_seconds))
        self.max_entries = max(1, int(max_entries))
        self._store: dict[str, _CacheEntry[T]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def make_key(prefix: str, payload: dict[str, Any]) -> str:
        """Create a deterministic cache key without including secrets."""
        serialized = json.dumps(payload, sort_keys=True, default=str)
        digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:24]
        return f"{prefix}:{digest}"

    def get(self, key: str) -> T | None:
        if self.ttl_seconds == 0:
            return None
        now = time.monotonic()
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                return None
            if entry.expires_at <= now:
                del self._store[key]
                return None
            return entry.value

    def set(self, key: str, value: T) -> None:
        if self.ttl_seconds == 0:
            return
        now = time.monotonic()
        with self._lock:
            if len(self._store) >= self.max_entries and key not in self._store:
                oldest_key = min(self._store.items(), key=lambda item: item[1].stored_at)[0]
                del self._store[oldest_key]
            self._store[key] = _CacheEntry(
                value=value,
                expires_at=now + self.ttl_seconds,
                stored_at=now,
            )

    def clear(self) -> None:
        with self._lock:
            self._store.clear()

    def size(self) -> int:
        with self._lock:
            return len(self._store)
