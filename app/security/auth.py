"""Constant-time authentication and webhook signature verification helpers.

All functions return plain booleans and never raise on untrusted input so
authentication failures cannot leak endpoint existence or internal stack traces.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import time

import jwt


def constant_time_eq(left: str, right: str) -> bool:
    """Compare two strings using constant-time digest comparison."""
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def verify_telegram_secret(header_value: str | None, expected: str) -> bool:
    if not header_value:
        return False
    return constant_time_eq(header_value, expected)


def is_owner_chat(chat_id: int, owner_chat_id: int) -> bool:
    return chat_id == owner_chat_id


def verify_strava_verify_token(token: str | None, expected: str) -> bool:
    if not token:
        return False
    return constant_time_eq(token, expected)


def verify_strava_webhook_identity(
    subscription_id: int | None,
    owner_id: int | None,
    expected_subscription_id: int,
    expected_athlete_id: int,
) -> bool:
    if expected_subscription_id < 0:
        return False
    return subscription_id == expected_subscription_id and owner_id == expected_athlete_id


def compute_event_hash(provider: str, object_id: str, aspect_type: str, event_time: int | str) -> str:
    """Compute a deterministic SHA-256 idempotency key for webhook events."""
    raw = f"{provider}|{object_id}|{aspect_type}|{event_time}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _normalize_b64(value: str) -> str:
    """Normalize standard/URL-safe base64 strings and strip trailing padding."""
    return value.replace("+", "-").replace("/", "_").rstrip("=")


def verify_qstash_signature(
    signature: str | None,
    body: bytes,
    *,
    endpoint_url: str,
    current_signing_key: str,
    next_signing_key: str,
) -> bool:
    """Verify Upstash QStash's HS256 `Upstash-Signature` JWT.

    Upstash sets `iss="Upstash"`, `sub=<destination url>`, `exp`, `nbf`, and
    `body=<base64 sha256 digest bytes>` (NOT hex). Both current and next signing
    keys are checked to handle key-rotation windows cleanly.
    """
    if not signature:
        return False

    digest_bytes = hashlib.sha256(body).digest()
    expected_body = _normalize_b64(base64.urlsafe_b64encode(digest_bytes).decode("ascii"))
    now = time.time()

    for key in (current_signing_key, next_signing_key):
        if not key:
            continue
        try:
            claims = jwt.decode(
                signature,
                key,
                algorithms=["HS256"],
                options={"verify_aud": False},
            )
        except jwt.InvalidTokenError:
            continue

        if claims.get("iss") != "Upstash":
            continue
        if claims.get("sub") != endpoint_url:
            continue

        claimed_body = claims.get("body")
        if not isinstance(claimed_body, str):
            continue
        if not constant_time_eq(_normalize_b64(claimed_body), expected_body):
            continue

        exp = claims.get("exp")
        if exp is not None and now > float(exp):
            continue

        nbf = claims.get("nbf")
        if nbf is not None and now < float(nbf):
            continue

        return True

    return False
