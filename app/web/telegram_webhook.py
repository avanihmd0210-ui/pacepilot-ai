"""Telegram Bot API webhook handler with silent rejection, owner gate, and optional dedupe."""

from __future__ import annotations

import json
import logging
from typing import Protocol

from app.security.auth import is_owner_chat, verify_telegram_secret
from app.web.types import WebResponse

logger = logging.getLogger(__name__)


class QueueLike(Protocol):
    def publish(self, destination_url: str, payload: dict, delay_seconds: int | None = None) -> dict: ...


class DedupeLike(Protocol):
    def set_nx(self, key: str, value: str, ex: int) -> bool: ...


def _extract_chat_id(update: dict) -> int | None:
    message = update.get("message") or update.get("edited_message")
    if isinstance(message, dict):
        chat = message.get("chat")
        if isinstance(chat, dict) and isinstance(chat.get("id"), int):
            return chat["id"]
    callback = update.get("callback_query")
    if isinstance(callback, dict):
        cb_msg = callback.get("message")
        if isinstance(cb_msg, dict):
            chat = cb_msg.get("chat")
            if isinstance(chat, dict) and isinstance(chat.get("id"), int):
                return chat["id"]
    return None


def handle_post(
    headers: dict[str, str],
    body: bytes,
    *,
    webhook_secret: str,
    owner_chat_id: int,
    queue: QueueLike,
    worker_url: str,
    dedupe_store: DedupeLike | None = None,
) -> WebResponse:
    secret_header = headers.get("X-Telegram-Bot-Api-Secret-Token") or headers.get(
        "x-telegram-bot-api-secret-token"
    )
    if not verify_telegram_secret(secret_header, webhook_secret):
        # Always 200 to avoid confirming the webhook route exists to scanners.
        return WebResponse(status=200, body=b"")

    try:
        update = json.loads(body)
    except (json.JSONDecodeError, TypeError):
        return WebResponse(status=200, body=b"")

    if not isinstance(update, dict):
        return WebResponse(status=200, body=b"")

    update_id = update.get("update_id")
    if dedupe_store is not None and isinstance(update_id, int):
        try:
            if not dedupe_store.set_nx(f"tg:update:{update_id}", "1", 300):
                return WebResponse(status=200, body=b"")
        except Exception:
            logger.warning("Telegram update_id dedupe unavailable; continuing.")

    chat_id = _extract_chat_id(update)
    if chat_id is None:
        return WebResponse(status=200, body=b"")

    try:
        if not is_owner_chat(chat_id, owner_chat_id):
            queue.publish(worker_url, {"kind": "telegram_non_owner", "chat_id": chat_id})
        else:
            queue.publish(worker_url, {"kind": "telegram_update", "update": update})
    except Exception:
        logger.exception("Failed to enqueue Telegram update.")

    return WebResponse(status=200, body=b"")
