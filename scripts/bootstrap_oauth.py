#!/usr/bin/env python3
"""Generate a CSRF-protected Strava OAuth 2.0 authorization URL for VayuFit."""

from __future__ import annotations

import sys
from pathlib import Path
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import get_settings
from app.storage.oauth_state import create_oauth_state
from app.storage.redis import UpstashRedis

STRAVA_AUTHORIZE_URL = "https://www.strava.com/oauth/authorize"


def main() -> None:
    settings = get_settings()
    redis = UpstashRedis(settings.upstash_redis_rest_url, settings.upstash_redis_rest_token)
    state = create_oauth_state(redis)
    params = urlencode(
        {
            "client_id": settings.strava_client_id,
            "redirect_uri": f"{settings.app_url}/api/oauth/strava/callback",
            "response_type": "code",
            "approval_prompt": "auto",
            "scope": "read,activity:read_all",
            "state": state,
        }
    )
    print("Open this URL in your browser and approve access (expires in 10 minutes):\n")
    print(f"{STRAVA_AUTHORIZE_URL}?{params}")


if __name__ == "__main__":
    main()
