"""Defense-in-depth regex redaction for logs and structured runtime logging setup."""

from __future__ import annotations

import logging
import re

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b\d{8,10}:AA[\w-]{25,45}\b"),  # Telegram bot token
    re.compile(r"\bAIza[\w-]{30,45}\b"),  # Google API key
    re.compile(r"\b[0-9a-f]{40}\b"),  # Strava client secret / hex token
    re.compile(r"\b[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}\b"),  # JWT
    re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._~+/=-]{16,}"),  # Bearer header tokens
)

_PLACEHOLDER = "[REDACTED]"


def redact(text: str) -> str:
    """Mask known credential/token shapes inside an arbitrary string."""
    result = text
    for pattern in _SECRET_PATTERNS:
        if pattern.groups:
            result = pattern.sub(rf"\1{_PLACEHOLDER}", result)
        else:
            result = pattern.sub(_PLACEHOLDER, result)
    return result


class RedactingFilter(logging.Filter):
    """Logging filter that redacts secret patterns in messages and string args."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(str(record.msg))
        if isinstance(record.args, dict):
            record.args = {
                k: redact(v) if isinstance(v, str) else v for k, v in record.args.items()
            }
        elif record.args:
            record.args = tuple(redact(a) if isinstance(a, str) else a for a in record.args)
        return True


def configure_logging(level: str = "INFO") -> None:
    """Configure root stream logging with secret redaction enabled."""
    root = logging.getLogger()
    root.setLevel(level.upper())
    handler = logging.StreamHandler()
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    )
    handler.addFilter(RedactingFilter())
    root.handlers = [handler]
