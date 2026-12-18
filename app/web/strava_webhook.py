"""Strava webhook validation (GET) and event ingestion (POST).

Always returns HTTP 200 on POST so transient errors never exhaust Strava's
3-retry limit and permanently drop events. Releases `event_log` claim if
QStash enqueueing fails so retries can succeed cleanly.
"""

from __future__ import annotations

import json
import logging
from typing import Protocol

from app.security.auth import compute_event_hash, verify_strava_verify_token, verify_strava_webhook_identity
from app.web.types import WebResponse

logger = logging.getLogger(__name__)


class EventLogLike(Protocol):
    def try_claim(self, *, provider: str, event_hash: str, payload: dict) -> bool: ...
    def release_claim(self, event_hash: str) -> None: ...


class QueueLike(Protocol):
    def publish(self, destination_url: str, payload: dict, delay_seconds: int | None = None) -> dict: ...


def handle_get(query: dict[str, str], *, verify_token: str) -> WebResponse:
    if not verify_strava_verify_token(query.get("hub.verify_token"), verify_token):
        return WebResponse.json(403, {"error": "invalid verify_token"})
    return WebResponse.json(200, {"hub.challenge": query.get("hub.challenge", "")})


def handle_post(
    body: bytes,
    *,
    expected_subscription_id: int,
    expected_athlete_id: int,
    event_log: EventLogLike,
    queue: QueueLike,
    worker_url: str,
) -> WebResponse:
    claimed_hash: str | None = None
    try:
        payload = json.loads(body)
        if not isinstance(payload, dict):
            return WebResponse.json(200, {"status": "ignored_malformed"})

        subscription_id = payload.get("subscription_id")
        owner_id = payload.get("owner_id")
        if not verify_strava_webhook_identity(
            subscription_id,
            owner_id,
            expected_subscription_id=expected_subscription_id,
            expected_athlete_id=expected_athlete_id,
        ):
            if expected_subscription_id < 0:
                logger.error(
                    "STRAVA_SUBSCRIPTION_ID is unset — dropping event for subscription %s. "
                    "Run `python scripts/setup_strava_webhook.py view` and configure it.",
                    subscription_id,
                )
            else:
                logger.info(
                    "Ignoring foreign Strava webhook: subscription=%s owner=%s (expected %s / %s).",
                    subscription_id,
                    owner_id,
                    expected_subscription_id,
                    expected_athlete_id,
                )
            return WebResponse.json(200, {"status": "ignored_not_ours"})

        object_type = str(payload.get("object_type") or "")
        aspect_type = str(payload.get("aspect_type") or "")
        object_id = payload.get("object_id")
        event_time = payload.get("event_time", 0)

        if object_type == "athlete" and (payload.get("updates") or {}).get("authorized") == "false":
            queue.publish(worker_url, {"kind": "strava_deauthorized"})
            return WebResponse.json(200, {"status": "deauth_queued"})

        h = compute_event_hash("strava", str(object_id), aspect_type, event_time)
        if not event_log.try_claim(provider="strava", event_hash=h, payload=payload):
            return WebResponse.json(200, {"status": "duplicate"})
        claimed_hash = h

        queue.publish(
            worker_url,
            {
                "kind": "strava_activity",
                "object_id": object_id,
                "object_type": object_type,
                "aspect_type": aspect_type,
                "event_hash": h,
            },
        )
        return WebResponse.json(200, {"status": "queued"})

    except Exception:
        if claimed_hash is not None:
            try:
                event_log.release_claim(claimed_hash)
            except Exception:
                logger.exception("Failed releasing event claim for %s.", claimed_hash)
        logger.exception("Unhandled error ingesting Strava webhook event.")
        return WebResponse.json(200, {"status": "error_logged"})
