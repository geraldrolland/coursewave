"""Instructor professional information routes."""

import logging
from copy import deepcopy
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import (
    APIRouter,
    Depends,
    Form,
    HTTPException,
    Request,
    UploadFile,
    status,
)
from fastapi.concurrency import run_in_threadpool
from minio import Minio
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.base_config import Settings
from app.base_dependencies import get_session
from app.services.instructor.model import (
    Instructor,
    InstructorInfo,
    InstructorVerificationStatus,
    Onboard,
    OnboardingStatus,
)
from app.services.instructor.schema import (
    InstructorInfoResponse,
    InstructorProfileCreateRequest,
    InstructorProfileUpdateRequest,
)
from app.services.instructor.utils import (
    INSTRUCTOR_NOT_FOUND,
    _authenticated_instructor_id,
    _delete_uploaded_picture,
)
from app.services.storage.minio import (
    build_professional_photo_url,
    upload_profile_picture,
)

router = APIRouter(prefix="/instructor/api/v1", tags=["instructors"])
logger = logging.getLogger("instructor_service.router")

PROFESSIONAL_INFO_ALREADY_EXISTS = "Professional info already exists"
PROFESSIONAL_INFO_NOT_FOUND = "Professional info not found"
PROFESSIONAL_INFO_UNDER_REVIEW = (
    "Professional info cannot be updated while verification is under review"
)
INSTRUCTOR_INFO_NOT_FOUND = "Instructor info not found"
ONBOARD_NOT_FOUND = "Onboard record not found"
PROFESSIONAL_PHOTO_UNAVAILABLE = (
    "Professional photo service unavailable"
)

PROFESSIONAL_INFO_STATUS_PRIORITY = (
    InstructorVerificationStatus.UNDER_REVIEW,
    InstructorVerificationStatus.PENDING_REVIEW,
    InstructorVerificationStatus.VERIFIED,
    InstructorVerificationStatus.REJECTED,
)


async def _load_instructor(
    session: AsyncSession,
    request: Request,
) -> Instructor:
    """Load the authenticated instructor."""

    instructor_id = _authenticated_instructor_id(request)
    instructor = await session.get(Instructor, instructor_id)
    if instructor is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=INSTRUCTOR_NOT_FOUND,
        )

    return instructor


async def _get_latest_instructor_info(
    session: AsyncSession,
    instructor_id: UUID,
) -> InstructorInfo | None:
    """Return the instructor's highest-version info record."""

    result = await session.exec(
        select(InstructorInfo)
        .where(
            col(InstructorInfo.instructor_id) == instructor_id
        )
        .order_by(
            col(InstructorInfo.version).desc(),
            col(InstructorInfo.created_at).desc(),
        )
        .limit(1)
    )
    return result.first()


async def _load_info(
    session: AsyncSession,
    instructor: Instructor,
) -> InstructorInfo:
    """Load the instructor's latest info record."""

    info = await _get_latest_instructor_info(
        session,
        instructor.instructor_id,
    )
    if info is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=INSTRUCTOR_INFO_NOT_FOUND,
        )

    return info


async def _get_latest_info_by_status(
    session: AsyncSession,
    instructor_id: UUID,
    verification_status: InstructorVerificationStatus,
    *,
    require_professional_info: bool = False,
) -> InstructorInfo | None:
    """Return the latest instructor info with the requested status."""

    statement = select(InstructorInfo).where(
        col(InstructorInfo.instructor_id) == instructor_id,
        col(InstructorInfo.verification_status) == verification_status,
    )
    if require_professional_info:
        statement = statement.where(
            col(InstructorInfo.professional_info).is_not(None)
        )

    result = await session.exec(
        statement
        .order_by(
            col(InstructorInfo.version).desc(),
            col(InstructorInfo.created_at).desc(),
        )
        .limit(1)
    )
    return result.first()


async def _select_info_with_professional_info(
    session: AsyncSession,
    instructor_id: UUID,
) -> InstructorInfo | None:
    """Return the highest-priority info with professional info set."""

    for verification_status in PROFESSIONAL_INFO_STATUS_PRIORITY:
        info = await _get_latest_info_by_status(
            session,
            instructor_id,
            verification_status,
            require_professional_info=True,
        )
        if info is not None:
            return info

    return None


def _copy_info(
    source: InstructorInfo,
    version: int,
) -> InstructorInfo:
    """Build a new pending-review info record from an existing one."""

    return InstructorInfo(
        instructor_id=source.instructor_id,
        verification_status=InstructorVerificationStatus.PENDING_REVIEW,
        version=version,
        professional_info=deepcopy(source.professional_info),
        education=deepcopy(source.education),
        payment_info=deepcopy(source.payment_info),
        identification=deepcopy(source.identification),
    )


def _apply_updates(
    info: InstructorInfo,
    payload: InstructorProfileUpdateRequest,
) -> None:
    """Merge supplied JSON profile fields into the info record."""

    professional_info = dict(info.professional_info or {})
    professional_info.update(
        payload.model_dump(
            mode="json",
            exclude_none=True,
            exclude_unset=True,
            exclude={"professional_photo"},
        )
    )
    info.professional_info = professional_info


def _to_info_response(
    info: InstructorInfo,
) -> InstructorInfoResponse:
    """Convert an instructor info row to its full response model."""

    return InstructorInfoResponse(
        id=info.id,
        instructor_id=info.instructor_id,
        verification_status=info.verification_status,
        rejection_reason=info.rejection_reason,
        version=info.version,
        professional_info=info.professional_info,
        education=info.education,
        payment_info=info.payment_info,
        identification=info.identification,
        created_at=info.created_at,
        updated_at=info.updated_at,
    )


async def _upload_professional_photo(
    session: AsyncSession,
    settings: Settings,
    minio_client: Minio,
    upload: UploadFile,
    content_type: str,
) -> tuple[str, str]:
    """Upload a professional photo and return its key and URL."""

    upload_data = await upload.read()
    object_key = str(uuid4())
    photo_url = build_professional_photo_url(settings, object_key)

    try:
        await run_in_threadpool(
            upload_profile_picture,
            minio_client,
            settings.minio_professional_photo_bucket,
            object_key,
            upload_data,
            content_type,
        )
    except Exception as exc:
        await session.rollback()
        logger.exception("Failed to upload a professional photo")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=PROFESSIONAL_PHOTO_UNAVAILABLE,
        ) from exc

    return object_key, photo_url


@router.post(
    "/professional_info",
    response_model=InstructorInfoResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_professional_info(
    payload: Annotated[InstructorProfileCreateRequest, Form()],
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> InstructorInfoResponse:
    """Store professional info on the instructor's latest info record."""

    settings: Settings = request.app.state.settings
    minio_client: Minio = request.app.state.minio

    instructor = await _load_instructor(session, request)
    info = await _load_info(session, instructor)

    if info.professional_info is not None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=PROFESSIONAL_INFO_ALREADY_EXISTS,
        )

    object_key, photo_url = await _upload_professional_photo(
        session,
        settings,
        minio_client,
        payload.professional_photo,
        payload.professional_photo_content_type,
    )

    onboard_result = await session.exec(
        select(Onboard)
        .where(col(Onboard.instructor_id) == instructor.instructor_id)
        .with_for_update()
    )
    onboard = onboard_result.first()
    if onboard is None:
        await session.rollback()
        await _delete_uploaded_picture(
            minio_client,
            settings.minio_professional_photo_bucket,
            object_key,
        )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ONBOARD_NOT_FOUND,
        )

    professional_info = payload.model_dump(
        mode="json",
        exclude_none=True,
        exclude={"professional_photo"},
    )
    professional_info["professional_photo_url"] = photo_url
    info.professional_info = professional_info

    onboard.onboarding_step += 1
    if onboard.onboarding_step >= settings.onboarding_max_steps:
        onboard.onboarding_status = OnboardingStatus.COMPLETED
        onboard.is_onboarded = True
    elif onboard.onboarding_status is OnboardingStatus.NOT_STARTED:
        onboard.onboarding_status = OnboardingStatus.IN_PROGRESS

    try:
        await session.commit()
    except Exception:
        await session.rollback()
        await _delete_uploaded_picture(
            minio_client,
            settings.minio_professional_photo_bucket,
            object_key,
        )
        raise

    return _to_info_response(info)


@router.get(
    "/professional_info",
    response_model=InstructorInfoResponse,
    status_code=status.HTTP_200_OK,
)
async def get_professional_info(
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> InstructorInfoResponse:
    """Return the highest-priority info with professional info set."""

    instructor = await _load_instructor(session, request)
    info = await _select_info_with_professional_info(
        session,
        instructor.instructor_id,
    )
    if info is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=PROFESSIONAL_INFO_NOT_FOUND,
        )

    return _to_info_response(info)


@router.patch(
    "/professional_info",
    response_model=InstructorInfoResponse,
    status_code=status.HTTP_200_OK,
)
async def update_professional_info(
    payload: Annotated[InstructorProfileUpdateRequest, Form()],
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> InstructorInfoResponse:
    """Update professional info or create a new info version."""

    settings: Settings = request.app.state.settings
    minio_client: Minio = request.app.state.minio

    instructor = await _load_instructor(session, request)
    latest = await _get_latest_instructor_info(
        session,
        instructor.instructor_id,
    )
    if latest is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=INSTRUCTOR_INFO_NOT_FOUND,
        )

    if (
        latest.verification_status
        is InstructorVerificationStatus.UNDER_REVIEW
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=PROFESSIONAL_INFO_UNDER_REVIEW,
        )

    if (
        latest.verification_status
        is InstructorVerificationStatus.PENDING_REVIEW
    ):
        if latest.professional_info is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=PROFESSIONAL_INFO_NOT_FOUND,
            )
        info = latest
    else:
        source = await _get_latest_info_by_status(
            session,
            instructor.instructor_id,
            InstructorVerificationStatus.VERIFIED,
        )
        if source is None:
            source = await _get_latest_info_by_status(
                session,
                instructor.instructor_id,
                InstructorVerificationStatus.REJECTED,
            )
        if source is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=INSTRUCTOR_INFO_NOT_FOUND,
            )

        info = _copy_info(source, latest.version + 1)
        session.add(info)

    _apply_updates(info, payload)

    uploaded_object_key: str | None = None
    if payload.professional_photo is not None:
        uploaded_object_key, photo_url = await _upload_professional_photo(
            session,
            settings,
            minio_client,
            payload.professional_photo,
            payload.professional_photo_content_type or "image/jpeg",
        )
        professional_info = dict(info.professional_info or {})
        professional_info["professional_photo_url"] = photo_url
        info.professional_info = professional_info

    try:
        await session.commit()
    except Exception:
        await session.rollback()
        if uploaded_object_key is not None:
            await _delete_uploaded_picture(
                minio_client,
                settings.minio_professional_photo_bucket,
                uploaded_object_key,
            )
        raise

    return _to_info_response(info)


__all__ = [
    "INSTRUCTOR_INFO_NOT_FOUND",
    "ONBOARD_NOT_FOUND",
    "PROFESSIONAL_INFO_ALREADY_EXISTS",
    "PROFESSIONAL_INFO_NOT_FOUND",
    "PROFESSIONAL_INFO_UNDER_REVIEW",
    "PROFESSIONAL_PHOTO_UNAVAILABLE",
    "router",
]
