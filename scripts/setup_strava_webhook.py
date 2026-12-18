#!/usr/bin/env python3
"""Manage the Strava push webhook subscription (create | view | delete)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import get_settings

SUBSCRIPTIONS_URL = "https://www.strava.com/api/v3/push_subscriptions"


def main() -> None:
    parser = argparse.ArgumentParser(description="Manage Strava webhook subscription for VayuFit.")
    parser.add_argument("action", choices=["create", "view", "delete"])
    parser.add_argument("--id", type=int, help="Subscription ID (required for delete).")
    args = parser.parse_args()

    settings = get_settings()
    with httpx.Client(timeout=15.0) as client:
        if args.action == "create":
            resp = client.post(
                SUBSCRIPTIONS_URL,
                data={
                    "client_id": settings.strava_client_id,
                    "client_secret": settings.strava_client_secret,
                    "callback_url": f"{settings.app_url}/api/webhook/strava",
                    "verify_token": settings.strava_verify_token,
                },
            )
        elif args.action == "view":
            resp = client.get(
                SUBSCRIPTIONS_URL,
                params={
                    "client_id": settings.strava_client_id,
                    "client_secret": settings.strava_client_secret,
                },
            )
        else:
            if args.id is None:
                parser.error("--id is required when action=delete")
            resp = client.delete(
                f"{SUBSCRIPTIONS_URL}/{args.id}",
                params={
                    "client_id": settings.strava_client_id,
                    "client_secret": settings.strava_client_secret,
                },
            )

    print(f"HTTP {resp.status_code}: {resp.text}")


if __name__ == "__main__":
    main()
