"""Verification routes."""

import base64
import binascii
import json
from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import Select, and_, or_
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.base_dependencies import get_session
from app.services.admin.model import Admin
from app.services.instructor.model import (
    Instructor,
    InstructorInfo,
    InstructorVerificationStatus,
)
from app.services.instructor.utils import (
    INSTRUCTOR_NOT_FOUND,
    _authenticated_instructor_id,
    _build_email_notification,
    instructor_full_name,
)
from app.services.notification.streaming import (
    INVALID_AUTH_SESSION,
    authenticated_user_id,
    stream_notifications,
)
from app.services.notification.template_manager import TemplateType
from app.services.outbox.model import Outbox, OutboxStatus
from app.services.permisson import RequireRolePermission, RoleEnum
from app.services.verification import (
    VERIFICATION_LIST_PAGE_SIZE,
    VERIFICATION_NOTIFICATION_CHANNEL,
)
from app.services.verification.schema import (
    AdminInstructorInfoResponse,
    InstructorReviewRequest,
    InstructorReviewStatus,
    VerificationListQuery,
    VerificationListResponse,
    VerificationSubmitResponse,
)

INSTRUCTOR_INFO_NOT_FOUND = "Instructor info not found"
INSTRUCTOR_INFO_NOT_UNDER_REVIEW = "Instructor info is not under review"
INVALID_CURSOR = "Invalid cursor"
VERIFICATION_SUBMITTED = "Verification submitted successfully"

router = APIRouter(
    prefix="/verification/api/v1",
    tags=["verification"],
    dependencies=[
        Depends(RequireRolePermission(roles=[RoleEnum.INSTRUCTOR]))
    ],
)

admin_router = APIRouter(
    prefix="/verification/api/v1",
    tags=["verification-admin"],
    dependencies=[
        Depends(RequireRolePermission(roles=[RoleEnum.ADMIN]))
    ],
)


async def _get_pending_info(
    session: AsyncSession,
    instructor_id: UUID,
) -> InstructorInfo | None:
    """Return the instructor's newest info awaiting review."""

    result = await session.exec(
        select(InstructorInfo)
        .where(
            col(InstructorInfo.instructor_id) == instructor_id,
            col(InstructorInfo.verification_status)
            == InstructorVerificationStatus.PENDING_REVIEW,
        )
        .order_by(
            col(InstructorInfo.version).desc(),
            col(InstructorInfo.created_at).desc(),
        )
        .with_for_update()
        .limit(1)
    )
    return result.first()


def _authenticated_admin_id(request: Request) -> UUID:
    """Return the authenticated admin UUID from the session."""

    user_id = authenticated_user_id(request)
    try:
        return UUID(user_id)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=INVALID_AUTH_SESSION,
        ) from exc


def _encode_cursor(info: InstructorInfo) -> str:
    """Encode the assignment timestamp and ID as an opaque cursor."""

    if info.assign_date is None:
        raise ValueError("Cannot encode a cursor without an assign date")

    raw = json.dumps(
        {
            "assign_date": info.assign_date.isoformat(),
            "id": str(info.id),
        },
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    """Decode an opaque cursor into its assignment timestamp and ID."""

    padding = "=" * (-len(cursor) % 4)
    try:
        raw = base64.urlsafe_b64decode(f"{cursor}{padding}")
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("Cursor payload must be an object")
        assign_date_value = data.get("assign_date")
        info_id_value = data.get("id")
        if not isinstance(assign_date_value, str):
            raise ValueError("Cursor assign date must be a string")
        if not isinstance(info_id_value, str):
            raise ValueError("Cursor ID must be a string")
        assign_date = datetime.fromisoformat(assign_date_value)
        info_id = UUID(info_id_value)
    except (
        binascii.Error,
        KeyError,
        TypeError,
        ValueError,
    ) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=INVALID_CURSOR,
        ) from exc

    if assign_date.tzinfo is None:
        assign_date = assign_date.replace(tzinfo=timezone.utc)
    return assign_date, info_id


def _build_assigned_info_query(
    admin_id: UUID,
    query: VerificationListQuery,
) -> Select[tuple[InstructorInfo]]:
    """Build the filtered, cursor-paginated admin list query."""

    statement = select(InstructorInfo).where(
        col(InstructorInfo.assigned_to) == admin_id,
        col(InstructorInfo.assign_date).is_not(None),
        col(InstructorInfo.verification_status)
        == query.status.to_model_status(),
    )

    if query.cursor is not None:
        assign_date, info_id = _decode_cursor(query.cursor)
        statement = statement.where(
            or_(
                col(InstructorInfo.assign_date) > assign_date,
                and_(
                    col(InstructorInfo.assign_date) == assign_date,
                    col(InstructorInfo.id) > info_id,
                ),
            )
        )

    return statement.order_by(
        col(InstructorInfo.assign_date).asc(),
        col(InstructorInfo.id).asc(),
    ).limit(VERIFICATION_LIST_PAGE_SIZE + 1)


@router.post(
    "/submit",
    response_model=VerificationSubmitResponse,
)
async def submit_verification(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> VerificationSubmitResponse:
    """Move the instructor's pending info into review and queue distribution."""

    instructor_id = _authenticated_instructor_id(request)
    info = await _get_pending_info(session, instructor_id)
    if info is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=INSTRUCTOR_INFO_NOT_FOUND,
        )

    info.verification_status = InstructorVerificationStatus.UNDER_REVIEW
    session.add(
        Outbox(
            status=OutboxStatus.PENDING,
            payload={
                "task_name": "verification_distributor",
                "argument": {"instructor_id": str(instructor_id)},
            },
            table="instructor_info",
            ref_id=str(info.id),
        )
    )

    try:
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    return VerificationSubmitResponse(message=VERIFICATION_SUBMITTED)


@admin_router.get(
    "/",
    response_model=VerificationListResponse,
)
async def list_assigned_verifications(
    request: Request,
    query: Annotated[VerificationListQuery, Query()],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> VerificationListResponse:
    """List verification work assigned to the authenticated admin."""

    admin_id = _authenticated_admin_id(request)
    result = await session.exec(
        _build_assigned_info_query(admin_id, query)
    )
    rows = list(result.all())

    has_more = len(rows) > VERIFICATION_LIST_PAGE_SIZE
    items = rows[:VERIFICATION_LIST_PAGE_SIZE]
    next_cursor = (
        _encode_cursor(items[-1])
        if has_more and items
        else None
    )

    return VerificationListResponse(
        items=[
            AdminInstructorInfoResponse.model_validate(item)
            for item in items
        ],
        next_cursor=next_cursor,
    )


@admin_router.get(
    "/notify",
    response_class=StreamingResponse,
    status_code=status.HTTP_200_OK,
)
async def stream_assigned_verifications(
    request: Request,
) -> StreamingResponse:
    """Stream verification pushes for the authenticated admin over SSE."""

    admin_id = _authenticated_admin_id(request)
    redis = request.app.state.redis

    pubsub = redis.pubsub()
    return StreamingResponse(
        stream_notifications(
            pubsub,
            VERIFICATION_NOTIFICATION_CHANNEL,
            str(admin_id),
            request,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@admin_router.get(
    "/{instructor_info_id}",
    response_model=AdminInstructorInfoResponse,
)
async def get_assigned_verification(
    instructor_info_id: UUID,
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> AdminInstructorInfoResponse:
    """Return one verification record only when assigned to this admin."""

    admin_id = _authenticated_admin_id(request)
    result = await session.exec(
        select(InstructorInfo).where(
            col(InstructorInfo.id) == instructor_info_id,
            col(InstructorInfo.assigned_to) == admin_id,
        )
    )
    info = result.first()
    if info is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=INSTRUCTOR_INFO_NOT_FOUND,
        )

    return AdminInstructorInfoResponse.model_validate(info)


@admin_router.patch(
    "/{instructor_info_id}/instructor-reviewed",
    response_model=AdminInstructorInfoResponse,
)
async def review_instructor_info(
    instructor_info_id: UUID,
    payload: InstructorReviewRequest,
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> AdminInstructorInfoResponse:
    """Record the admin's final review and queue the instructor email."""

    admin_id = _authenticated_admin_id(request)
    result = await session.exec(
        select(InstructorInfo)
        .where(
            col(InstructorInfo.id) == instructor_info_id,
            col(InstructorInfo.assigned_to) == admin_id,
        )
        .with_for_update()
    )
    info = result.first()
    if info is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=INSTRUCTOR_INFO_NOT_FOUND,
        )

    if (
        info.verification_status
        is not InstructorVerificationStatus.UNDER_REVIEW
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=INSTRUCTOR_INFO_NOT_UNDER_REVIEW,
        )

    instructor_result = await session.exec(
        select(Instructor).where(
            col(Instructor.instructor_id) == info.instructor_id
        )
    )
    instructor = instructor_result.first()
    if instructor is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=INSTRUCTOR_NOT_FOUND,
        )

    admin_result = await session.exec(
        select(Admin)
        .where(col(Admin.admin_id) == admin_id)
        .with_for_update()
    )
    admin = admin_result.first()
    if admin is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=INVALID_AUTH_SESSION,
        )
    if admin.pending_verification_num > 0:
        admin.pending_verification_num -= 1

    info.verification_status = payload.status.to_model_status()
    info.rejection_reason = (
        payload.reason_for_rejection
        if payload.status is InstructorReviewStatus.FAILED
        else None
    )

    if payload.status is InstructorReviewStatus.VERIFIED:
        template_type = TemplateType.INSTRUCTOR_PROFILE_VERIFIED.value
        content = {"full_name": instructor_full_name(info)}
    else:
        template_type = TemplateType.INSTRUCTOR_PROFILE_REJECTED.value
        content = {
            "full_name": instructor_full_name(info),
            "reason_for_rejection": payload.reason_for_rejection,
        }

    notification, outbox = _build_email_notification(
        instructor,
        template_type,
        content,
    )
    session.add(notification)
    session.add(outbox)

    try:
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    return AdminInstructorInfoResponse.model_validate(info)


__all__ = [
    "INSTRUCTOR_INFO_NOT_FOUND",
    "INSTRUCTOR_INFO_NOT_UNDER_REVIEW",
    "INVALID_CURSOR",
    "VERIFICATION_SUBMITTED",
    "admin_router",
    "get_assigned_verification",
    "list_assigned_verifications",
    "review_instructor_info",
    "router",
    "stream_assigned_verifications",
    "submit_verification",
]
