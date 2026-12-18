"""Strava OAuth 2.0 callback handler with single-use CSRF state validation."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Protocol

import httpx

from app.clients.strava import StravaTokens
from app.web.types import WebResponse

logger = logging.getLogger(__name__)

STRAVA_TOKEN_URL = "https://www.strava.com/oauth/token"


class TokenSaver(Protocol):
    def save(self, tokens: StravaTokens) -> None: ...


def handle_get(
    query: dict[str, str],
    *,
    consume_state: Callable[[str], bool],
    client_id: str,
    client_secret: str,
    token_store: TokenSaver,
    http_client: httpx.Client | None = None,
) -> WebResponse:
    error = query.get("error")
    if error:
        return WebResponse.text(200, f"Strava authorization denied: {error}")

    code = query.get("code")
    state = query.get("state")
    if not code or not state:
        return WebResponse.json(400, {"error": "missing code or state"})
    if not consume_state(state):
        return WebResponse.json(400, {"error": "invalid or expired state — restart the authorization flow"})

    payload = {
        "client_id": client_id,
        "client_secret": client_secret,
        "code": code,
        "grant_type": "authorization_code",
    }

    try:
        if http_client is not None:
            response = http_client.post(STRAVA_TOKEN_URL, data=payload)
        else:
            with httpx.Client(timeout=15.0) as client:
                response = client.post(STRAVA_TOKEN_URL, data=payload)
        response.raise_for_status()
        data = response.json()
    except httpx.HTTPError:
        logger.exception("Strava OAuth token exchange failed.")
        return WebResponse.json(502, {"error": "strava token exchange failed"})

    token_store.save(
        StravaTokens(
            access_token=data["access_token"],
            refresh_token=data["refresh_token"],
            expires_at=int(data["expires_at"]),
        )
    )
    return WebResponse.text(200, "VayuFit connected to Strava. You can close this tab.")
