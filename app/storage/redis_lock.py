"""Bounded Redis SET NX EX lock for coordinating Strava token refreshes."""

from __future__ import annotations

import time
import uuid

from app.storage.redis import UpstashRedis


class RedisLock:
    def __init__(
        self,
        redis: UpstashRedis,
        key: str,
        ttl_seconds: int = 10,
        max_attempts: int = 50,
        retry_delay_s: float = 0.1,
    ) -> None:
        self._redis = redis
        self._key = key
        self._ttl = ttl_seconds
        self._max_attempts = max_attempts
        self._retry_delay_s = retry_delay_s
        self._token = uuid.uuid4().hex
        self._acquired = False

    def __enter__(self) -> RedisLock:
        for _ in range(self._max_attempts):
            if self._redis.set_nx(self._key, self._token, self._ttl):
                self._acquired = True
                return self
            time.sleep(self._retry_delay_s)
        # Avoid deadlocking a serverless request if a peer crashed mid-refresh.
        return self

    def __exit__(self, *exc_info: object) -> None:
        if self._acquired:
            current = self._redis.get(self._key)
            if current == self._token:
                self._redis.delete(self._key)
            self._acquired = False
