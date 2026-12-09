"""
Sliding-window rate limiter for AI endpoints (/chat, /api/analyze-condition).
Uses Redis sorted sets when REDIS_URL is configured and reachable;
falls back cleanly to a thread-safe in-memory sliding window.
"""

import threading
import time
from collections import defaultdict, deque
from typing import Tuple

from backend.config import REDIS_URL

try:
    import redis as _redis_lib
except ImportError:
    _redis_lib = None


class SlidingWindowRateLimiter:
    def __init__(self, redis_url=None):
        self.redis_url = redis_url if redis_url is not None else REDIS_URL
        self._lock = threading.Lock()
        self._buckets = defaultdict(deque)
        self._redis_client = None
        self._redis_failed = False

    def _get_redis(self):
        if not self.redis_url or _redis_lib is None or self._redis_failed:
            return None
        if self._redis_client is None:
            try:
                client = _redis_lib.from_url(
                    self.redis_url,
                    decode_responses=True,
                    socket_connect_timeout=1,
                    socket_timeout=1,
                )
                client.ping()
                self._redis_client = client
            except Exception:
                self._redis_failed = True
                self._redis_client = None
        return self._redis_client

    def allow(self, key: str, limit: int, window_seconds: int) -> Tuple[bool, int]:
        """
        Check and record a request for `key`.
        Returns (allowed: bool, retry_after_seconds: int).
        """
        now = time.time()
        window_start = now - window_seconds

        client = self._get_redis()
        if client is not None:
            try:
                rkey = f"agrorent:rl:{key}"
                pipe = client.pipeline()
                pipe.zremrangebyscore(rkey, 0, window_start)
                pipe.zcard(rkey)
                _, current_count = pipe.execute()
                if current_count >= limit:
                    oldest = client.zrange(rkey, 0, 0, withscores=True)
                    retry_after = max(1, int((oldest[0][1] + window_seconds) - now)) if oldest else window_seconds
                    return False, retry_after
                pipe = client.pipeline()
                pipe.zadd(rkey, {f"{now}:{threading.get_ident()}": now})
                pipe.expire(rkey, window_seconds + 1)
                pipe.execute()
                return True, 0
            except Exception:
                pass

        with self._lock:
            bucket = self._buckets[key]
            while bucket and bucket[0] <= window_start:
                bucket.popleft()
            if len(bucket) >= limit:
                retry_after = max(1, int((bucket[0] + window_seconds) - now))
                return False, retry_after
            bucket.append(now)
            return True, 0

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


rate_limiter = SlidingWindowRateLimiter()
