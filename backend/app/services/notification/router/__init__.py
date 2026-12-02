"""Server-sent notification streaming routes."""

from fastapi import APIRouter, Request, status
from fastapi.responses import StreamingResponse
from redis.asyncio import Redis

from app.services.notification.streaming import (
    authenticated_user_id,
    stream_notifications,
)

router = APIRouter(prefix="/notification", tags=["notifications"])


@router.get(
    "/push",
    response_class=StreamingResponse,
    status_code=status.HTTP_200_OK,
)
async def stream_push_notifications(request: Request) -> StreamingResponse:
    """Stream push notifications for the authenticated user over SSE."""

    user_id = authenticated_user_id(request)
    settings = request.app.state.settings
    redis: Redis = request.app.state.redis

    pubsub = redis.pubsub()
    return StreamingResponse(
        stream_notifications(
            pubsub,
            settings.notification_topic,
            user_id,
            request,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


__all__ = ["router"]
