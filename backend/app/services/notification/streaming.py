"""Shared Redis pub/sub helpers for Server-Sent Events streams."""

import json
import logging
from collections.abc import AsyncIterator
from typing import Any

from fastapi import HTTPException, Request, status

logger = logging.getLogger("notification.streaming")

SSE_POLL_TIMEOUT_SECONDS = 1.0
SSE_KEEPALIVE = ": keepalive\n\n"
INVALID_AUTH_SESSION = "Invalid authentication session"


def authenticated_user_id(request: Request) -> str:
    """Return the authenticated session user ID."""

    user = getattr(request.state, "user", None)
    if not isinstance(user, dict):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=INVALID_AUTH_SESSION,
        )

    user_id = user.get("id")
    if not isinstance(user_id, str) or not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=INVALID_AUTH_SESSION,
        )

    return user_id


def decode_payload(raw_data: Any) -> dict[str, Any] | None:
    """Decode a Redis message into a JSON object."""

    try:
        if isinstance(raw_data, bytes):
            raw_data = raw_data.decode("utf-8")
        payload = (
            json.loads(raw_data)
            if isinstance(raw_data, str)
            else raw_data
        )
    except (TypeError, ValueError):
        logger.warning("Notification channel received non-JSON data")
        return None

    if not isinstance(payload, dict):
        logger.warning("Notification channel received a non-object payload")
        return None

    return payload


def unwrap_message(payload: dict[str, Any]) -> dict[str, Any]:
    """Return the message body from a wrapped push payload."""

    channel = payload.get("channel")
    message = payload.get("message")
    if (
        isinstance(channel, str)
        and channel
        and isinstance(message, dict)
    ):
        return message
    return payload


def payload_recipient_id(payload: dict[str, Any]) -> str | None:
    """Return the recipient ID from a push payload."""

    message = unwrap_message(payload)
    recipient_id = message.get("recipient_id")
    if recipient_id is None:
        recipient_id = message.get("user_id")
    if recipient_id is None:
        return None
    return str(recipient_id)


async def stream_notifications(
    pubsub: Any,
    channel: str,
    user_id: str,
    request: Request,
) -> AsyncIterator[str]:
    """Subscribe to Redis and yield only the authenticated user's messages."""

    try:
        await pubsub.subscribe(channel)
        while not await request.is_disconnected():
            message = await pubsub.get_message(
                ignore_subscribe_messages=True,
                timeout=SSE_POLL_TIMEOUT_SECONDS,
            )
            if message is None:
                yield SSE_KEEPALIVE
                continue

            payload = decode_payload(message.get("data"))
            if payload is None:
                continue

            if payload_recipient_id(payload) != user_id:
                continue

            yield f"data: {json.dumps(unwrap_message(payload))}\n\n"
    finally:
        try:
            await pubsub.unsubscribe(channel)
        except Exception:
            logger.warning(
                "Failed to unsubscribe from notification channel",
                exc_info=True,
            )
        try:
            await pubsub.aclose()
        except Exception:
            logger.warning(
                "Failed to close notification subscription",
                exc_info=True,
            )


__all__ = [
    "INVALID_AUTH_SESSION",
    "SSE_KEEPALIVE",
    "SSE_POLL_TIMEOUT_SECONDS",
    "authenticated_user_id",
    "decode_payload",
    "payload_recipient_id",
    "stream_notifications",
    "unwrap_message",
]
