from __future__ import annotations

import base64
import hashlib
import logging
import time

import jwt
import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError

from app.config import Settings
from app.security.auth import (
    compute_event_hash,
    constant_time_eq,
    verify_qstash_signature,
    verify_strava_webhook_identity,
    verify_telegram_secret,
)
from app.security.crypto import TokenCipher
from app.security.redact import RedactingFilter, redact


def _base_env() -> dict[str, str]:
    return {
        "telegram_bot_token": "123456789:AAFakeBotTokenForUnitTests0000000000",
        "telegram_webhook_secret": "s" * 24,
        "telegram_owner_chat_id": "42",
        "strava_client_id": "12345",
        "strava_client_secret": "a" * 40,
        "strava_verify_token": "v" * 24,
        "strava_athlete_id": "999",
        "gemini_api_key": "AIzaFakeKeyForUnitTests0000000000000000",
        "database_url": "postgresql://u:p@localhost:5432/vayufit",
        "upstash_redis_rest_url": "https://example.upstash.io/",
        "upstash_redis_rest_token": "redis-token",
        "qstash_token": "qstash-token",
        "qstash_current_signing_key": "cur-signing-key",
        "qstash_next_signing_key": "next-signing-key",
        "app_url": "https://vayufit.example.com/",
        "encryption_key": Fernet.generate_key().decode(),
        "internal_api_secret": "i" * 24,
        "strava_subscription_id": "",
        "max_hr": "",
    }


def _sign_qstash(body: bytes, *, key: str, url: str, body_claim: str, exp_offset: int = 60, nbf: int = -62135596800) -> str:
    return jwt.encode(
        {
            "iss": "Upstash",
            "sub": url,
            "body": body_claim,
            "exp": int(time.time()) + exp_offset,
            "nbf": nbf,
        },
        key,
        algorithm="HS256",
    )


def test_settings_strips_slashes_and_treats_blank_numeric_as_none() -> None:
    cfg = Settings(**_base_env())  # type: ignore[arg-type]
    assert cfg.app_url == "https://vayufit.example.com"
    assert cfg.upstash_redis_rest_url == "https://example.upstash.io"
    assert cfg.strava_subscription_id is None
    assert cfg.max_hr is None


def test_settings_rejects_bad_fernet_key_and_short_secret() -> None:
    bad = _base_env()
    bad["encryption_key"] = "not-a-fernet-key"
    with pytest.raises(ValidationError):
        Settings(**bad)  # type: ignore[arg-type]

    short = _base_env()
    short["internal_api_secret"] = "short"
    with pytest.raises(ValidationError):
        Settings(**short)  # type: ignore[arg-type]


def test_token_cipher_round_trip() -> None:
    cipher = TokenCipher(Fernet.generate_key().decode())
    encrypted = cipher.encrypt("super-secret-oauth-token")
    assert encrypted != "super-secret-oauth-token"
    assert cipher.decrypt(encrypted) == "super-secret-oauth-token"


def test_auth_helpers_and_event_hash() -> None:
    assert constant_time_eq("abc", "abc")
    assert not constant_time_eq("abc", "abd")
    assert verify_telegram_secret("secret123", "secret123")
    assert not verify_telegram_secret(None, "secret123")
    assert not verify_strava_webhook_identity(1, 2, -1, 2)
    assert verify_strava_webhook_identity(10, 20, 10, 20)
    assert compute_event_hash("strava", "123", "create", 99) == compute_event_hash("strava", "123", "create", 99)


def test_qstash_signature_accepts_urlsafe_and_unpadded_base64_and_rejects_hex() -> None:
    body = b'{"kind":"telegram_update"}'
    digest = hashlib.sha256(body).digest()
    url = "https://vayufit.example.com/api/worker"
    b64_padded = base64.urlsafe_b64encode(digest).decode("ascii")
    b64_unpadded = b64_padded.rstrip("=")
    b64_std = base64.b64encode(digest).decode("ascii")
    hex_digest = hashlib.sha256(body).hexdigest()

    for claim in (b64_padded, b64_unpadded, b64_std):
        sig = _sign_qstash(body, key="c" * 32, url=url, body_claim=claim)
        assert verify_qstash_signature(
            sig, body, endpoint_url=url, current_signing_key="c" * 32, next_signing_key="n" * 32
        )

    next_sig = _sign_qstash(body, key="n" * 32, url=url, body_claim=b64_padded)
    assert verify_qstash_signature(
        next_sig, body, endpoint_url=url, current_signing_key="c" * 32, next_signing_key="n" * 32
    )

    hex_sig = _sign_qstash(body, key="c" * 32, url=url, body_claim=hex_digest)
    assert not verify_qstash_signature(
        hex_sig, body, endpoint_url=url, current_signing_key="c" * 32, next_signing_key="n" * 32
    )


def test_redacting_filter_masks_known_secret_shapes() -> None:
    sample = (
        "tg=123456789:AAFakeBotTokenForUnitTests0000000000 "
        "g=AIzaFakeKeyForUnitTests0000000000000000 "
        f"hex={'a' * 40} auth=Bearer tokentokentokentoken"
    )
    cleaned = redact(sample)
    assert "AAFakeBotToken" not in cleaned
    assert "AIzaFakeKey" not in cleaned
    assert "a" * 40 not in cleaned
    assert "tokentokentokentoken" not in cleaned
    assert "Bearer [REDACTED]" in cleaned

    record = logging.LogRecord("vayufit", logging.INFO, "", 0, "secret=%s", ("a" * 40,), None)
    assert RedactingFilter().filter(record)
    assert record.args == ("[REDACTED]",)
