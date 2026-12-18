"""Minimal Upstash Redis REST client using POST command arrays."""

from __future__ import annotations

import httpx


class UpstashRedisError(RuntimeError):
    """Raised when Upstash Redis returns a command-level error."""


class UpstashRedis:
    def __init__(
        self,
        url: str,
        token: str,
        timeout: float = 5.0,
        client: httpx.Client | None = None,
    ) -> None:
        self._base = url.rstrip("/")
        self._headers = {"Authorization": f"Bearer {token}"}
        self._client = client or httpx.Client(timeout=timeout)

    def _command(self, *parts: str):
        response = self._client.post(f"{self._base}/", headers=self._headers, json=list(parts))
        response.raise_for_status()
        data = response.json()
        if data.get("error"):
            raise UpstashRedisError(str(data["error"]))
        return data.get("result")

    def get(self, key: str) -> str | None:
        return self._command("GET", key)

    def set(self, key: str, value: str, ex: int | None = None) -> None:
        if ex is not None and ex > 0:
            self._command("SET", key, value, "EX", str(ex))
        else:
            self._command("SET", key, value)

    def set_nx(self, key: str, value: str, ex: int) -> bool:
        return self._command("SET", key, value, "NX", "EX", str(ex)) == "OK"

    def delete(self, key: str) -> None:
        self._command("DEL", key)

    def expire(self, key: str, seconds: int) -> None:
        self._command("EXPIRE", key, str(seconds))

    def incr(self, key: str) -> int:
        return int(self._command("INCR", key))

    def scan_delete_prefix(self, prefix: str) -> int:
        """Delete keys matching `<prefix>*` (used by maintenance scripts)."""
        deleted = 0
        cursor = "0"
        while True:
            result = self._command("SCAN", cursor, "MATCH", f"{prefix}*", "COUNT", "100")
            if not result or len(result) < 2:
                break
            cursor, keys = str(result[0]), result[1]
            for key in keys:
                self.delete(str(key))
                deleted += 1
            if cursor == "0":
                break
        return deleted
