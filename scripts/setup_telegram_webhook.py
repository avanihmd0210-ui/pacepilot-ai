#!/usr/bin/env python3
"""Manage the Telegram Bot webhook registration (set | info | delete)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.clients.telegram import TelegramClient
from app.config import get_settings


def main() -> None:
    parser = argparse.ArgumentParser(description="Manage Telegram webhook for VayuFit.")
    parser.add_argument("action", choices=["set", "info", "delete"])
    args = parser.parse_args()

    settings = get_settings()
    tg = TelegramClient(settings.telegram_bot_token)
    if args.action == "set":
        result = tg.set_webhook(
            url=f"{settings.app_url}/api/webhook/telegram",
            secret_token=settings.telegram_webhook_secret,
            allowed_updates=["message", "callback_query"],
        )
    elif args.action == "info":
        result = tg.get_webhook_info()
    else:
        result = tg.delete_webhook()

    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
