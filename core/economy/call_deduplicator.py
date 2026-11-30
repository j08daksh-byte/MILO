from __future__ import annotations

import copy
import hashlib
import threading
import time
from collections import OrderedDict, deque
from dataclasses import dataclass
from typing import Any, Callable, Deque, Dict, Optional


def hash_prompt(prompt: str) -> str:
    """Return a deterministic SHA-256 hex digest for a prompt string."""
    if not isinstance(prompt, str):
        raise TypeError("prompt must be a str")
    return hashlib.sha256(prompt.encode("utf-8")).hexdigest()


@dataclass
class _CacheEntry:
    """Internal representation of a cached model call result."""

    result: Dict[str, Any]
    created_at: float
    expires_at: Optional[float]
    hits: int = 0


class CallDeduplicator:
    """Thread-safe redundant-call cache and rolling-window free-tier quota guard."""

    def __init__(
        self,
        ttl_seconds: Optional[float] = 3600.0,
        max_entries: int = 1024,
        quota_limit: Optional[int] = None,
        quota_window_seconds: float = 3600.0,
        time_fn: Optional[Callable[[], float]] = None,
    ) -> None:
        if ttl_seconds is not None and ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive or None")
        if max_entries <= 0:
            raise ValueError("max_entries must be a positive integer")
        if quota_limit is not None and quota_limit < 0:
            raise ValueError("quota_limit must be non-negative or None")
        if quota_window_seconds <= 0:
            raise ValueError("quota_window_seconds must be positive")

        self._ttl_seconds = ttl_seconds
        self._max_entries = max_entries
        self._quota_limit = quota_limit
        self._quota_window_seconds = quota_window_seconds
        self._time_fn: Callable[[], float] = time_fn or time.monotonic

        self._lock = threading.RLock()
        self._cache: OrderedDict[str, _CacheEntry] = OrderedDict()
        self._call_timestamps: Deque[float] = deque()

        self._hits = 0
        self._misses = 0
        self._stores = 0
        self._evictions = 0
        self._expirations = 0
        self._quota_blocks = 0

    @staticmethod
    def _validate_non_empty_str(value: str, field_name: str) -> str:
        if not isinstance(value, str):
            raise TypeError(f"{field_name} must be a str")
        if not value.strip():
            raise ValueError(f"{field_name} must be a non-empty string")
        return value

    def build_key(self, objective_id: str, prompt_hash: str, model_id: str) -> str:
        """Build a collision-resistant deterministic cache key for a model call."""
        obj = self._validate_non_empty_str(objective_id, "objective_id")
        phash = self._validate_non_empty_str(prompt_hash, "prompt_hash")
        mid = self._validate_non_empty_str(model_id, "model_id")
        canonical = f"{len(obj)}:{obj}|{len(phash)}:{phash}|{len(mid)}:{mid}"
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def _prune_expired_cache(self, now: float) -> None:
        expired_keys = [
            k
            for k, entry in self._cache.items()
            if entry.expires_at is not None and now >= entry.expires_at
        ]
        for k in expired_keys:
            del self._cache[k]
            self._expirations += 1

    def _prune_expired_quota(self, now: float) -> None:
        cutoff = now - self._quota_window_seconds
        while self._call_timestamps and self._call_timestamps[0] <= cutoff:
            self._call_timestamps.popleft()

    def is_cached(self, key: str) -> bool:
        """Return True if key is present and unexpired; updates hit/miss stats and LRU order."""
        self._validate_non_empty_str(key, "key")
        now = self._time_fn()
        with self._lock:
            entry = self._cache.get(key)
            if entry is None:
                self._misses += 1
                return False
            if entry.expires_at is not None and now >= entry.expires_at:
                del self._cache[key]
                self._expirations += 1
                self._misses += 1
                return False
            entry.hits += 1
            self._hits += 1
            self._cache.move_to_end(key)
            return True

    def get_result(self, key: str) -> Optional[Dict[str, Any]]:
        """Return a deep copy of the cached result dict if present and unexpired, else None."""
        self._validate_non_empty_str(key, "key")
        now = self._time_fn()
        with self._lock:
            entry = self._cache.get(key)
            if entry is None:
                return None
            if entry.expires_at is not None and now >= entry.expires_at:
                del self._cache[key]
                self._expirations += 1
                return None
            self._cache.move_to_end(key)
            return copy.deepcopy(entry.result)

    def store_result(self, key: str, result: dict) -> None:
        """Store a result dict under key with configured TTL and LRU capacity."""
        self._validate_non_empty_str(key, "key")
        if not isinstance(result, dict):
            raise TypeError("result must be a dict")

        now = self._time_fn()
        expires_at = None if self._ttl_seconds is None else now + self._ttl_seconds
        stored_copy = copy.deepcopy(result)

        with self._lock:
            self._prune_expired_cache(now)
            if key in self._cache:
                self._cache[key] = _CacheEntry(
                    result=stored_copy,
                    created_at=now,
                    expires_at=expires_at,
                    hits=0,
                )
                self._cache.move_to_end(key)
            else:
                if len(self._cache) >= self._max_entries:
                    self._cache.popitem(last=False)
                    self._evictions += 1
                self._cache[key] = _CacheEntry(
                    result=stored_copy,
                    created_at=now,
                    expires_at=expires_at,
                    hits=0,
                )
            self._stores += 1

    def allow_call(self) -> bool:
        """Return True if a non-cached call is permitted within the rolling quota."""
        now = self._time_fn()
        with self._lock:
            self._prune_expired_quota(now)
            if self._quota_limit is None:
                return True
            return len(self._call_timestamps) < self._quota_limit

    def record_call(self) -> bool:
        """Attempt to consume one quota slot. Returns True if allowed, False if blocked."""
        now = self._time_fn()
        with self._lock:
            self._prune_expired_quota(now)
            if self._quota_limit is not None and len(self._call_timestamps) >= self._quota_limit:
                self._quota_blocks += 1
                return False
            self._call_timestamps.append(now)
            return True

    def remaining_quota(self) -> Optional[int]:
        """Return remaining calls in the current rolling window, or None if unlimited."""
        if self._quota_limit is None:
            return None
        now = self._time_fn()
        with self._lock:
            self._prune_expired_quota(now)
            return max(0, self._quota_limit - len(self._call_timestamps))

    def invalidate(self, key: str) -> bool:
        """Remove key from cache if present. Returns True if removed."""
        self._validate_non_empty_str(key, "key")
        with self._lock:
            if key in self._cache:
                del self._cache[key]
                return True
            return False

    def clear(self) -> None:
        """Clear all cached entries and quota timestamps."""
        with self._lock:
            self._cache.clear()
            self._call_timestamps.clear()

    def get_stats(self) -> Dict[str, Any]:
        """Return a snapshot of cache and quota telemetry."""
        now = self._time_fn()
        with self._lock:
            self._prune_expired_cache(now)
            self._prune_expired_quota(now)
            total_lookups = self._hits + self._misses
            hit_rate = (self._hits / total_lookups) if total_lookups > 0 else 0.0
            quota_used = len(self._call_timestamps)
            quota_remaining = (
                None
                if self._quota_limit is None
                else max(0, self._quota_limit - quota_used)
            )
            return {
                "entries": len(self._cache),
                "max_entries": self._max_entries,
                "hits": self._hits,
                "misses": self._misses,
                "stores": self._stores,
                "evictions": self._evictions,
                "expirations": self._expirations,
                "hit_rate": hit_rate,
                "quota_limit": self._quota_limit,
                "quota_used": quota_used,
                "quota_remaining": quota_remaining,
                "quota_blocks": self._quota_blocks,
            }