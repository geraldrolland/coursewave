"""Instructor identification routes."""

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
    InstructorIdentificationForm,
    InstructorInfoResponse,
)
from app.services.instructor.utils import (
    INSTRUCTOR_NOT_FOUND,
    _authenticated_instructor_id,
    _delete_uploaded_picture,
)
from app.services.storage.minio import (
    build_identification_url,
    upload_profile_picture,
)

router = APIRouter(prefix="/instructor/api/v1", tags=["instructors"])
logger = logging.getLogger("instructor_service.router")

IDENTIFICATION_ALREADY_EXISTS = "Identification already exists"
IDENTIFICATION_NOT_FOUND = "Identification not found"
IDENTIFICATION_UNDER_REVIEW = (
    "Identification cannot be updated while verification is under review"
)
IDENTIFICATION_IMAGE_UNAVAILABLE = (
    "Identification image service unavailable"
)
INSTRUCTOR_INFO_NOT_FOUND = "Instructor info not found"
ONBOARD_NOT_FOUND = "Onboard record not found"

IDENTIFICATION_STATUS_PRIORITY = (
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
    require_identification: bool = False,
) -> InstructorInfo | None:
    """Return the latest instructor info with the requested status."""

    statement = select(InstructorInfo).where(
        col(InstructorInfo.instructor_id) == instructor_id,
        col(InstructorInfo.verification_status) == verification_status,
    )
    if require_identification:
        statement = statement.where(
            col(InstructorInfo.identification).is_not(None)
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


async def _select_info_with_identification(
    session: AsyncSession,
    instructor_id: UUID,
) -> InstructorInfo | None:
    """Return the highest-priority info with identification set."""

    for verification_status in IDENTIFICATION_STATUS_PRIORITY:
        info = await _get_latest_info_by_status(
            session,
            instructor_id,
            verification_status,
            require_identification=True,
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


async def _upload_identification_image(
    session: AsyncSession,
    settings: Settings,
    minio_client: Minio,
    upload: UploadFile,
    content_type: str,
) -> tuple[str, str]:
    """Upload an identification image and return its key and URL."""

    upload_data = await upload.read()
    object_key = str(uuid4())
    image_url = build_identification_url(settings, object_key)

    try:
        await run_in_threadpool(
            upload_profile_picture,
            minio_client,
            settings.minio_identification_bucket,
            object_key,
            upload_data,
            content_type,
        )
    except Exception as exc:
        await session.rollback()
        logger.exception("Failed to upload an identification image")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=IDENTIFICATION_IMAGE_UNAVAILABLE,
        ) from exc

    return object_key, image_url


@router.post(
    "/identification",
    response_model=InstructorInfoResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_identification(
    request: Request,
    identification_form: Annotated[InstructorIdentificationForm, Form()],
    session: AsyncSession = Depends(get_session),
) -> InstructorInfoResponse:
    """Store identification details on the latest instructor info."""

    settings: Settings = request.app.state.settings
    minio_client: Minio = request.app.state.minio

    instructor = await _load_instructor(session, request)
    info = await _load_info(session, instructor)

    if info.identification is not None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=IDENTIFICATION_ALREADY_EXISTS,
        )

    object_key, image_url = await _upload_identification_image(
        session,
        settings,
        minio_client,
        identification_form.id_image,
        identification_form.id_image_content_type,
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
            settings.minio_identification_bucket,
            object_key,
        )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ONBOARD_NOT_FOUND,
        )

    info.identification = {
        "identification_type": identification_form.identification_type,
        "id_image_url": image_url,
    }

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
            settings.minio_identification_bucket,
            object_key,
        )
        raise

    return _to_info_response(info)


@router.get(
    "/identification",
    response_model=InstructorInfoResponse,
    status_code=status.HTTP_200_OK,
)
async def get_identification(
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> InstructorInfoResponse:
    """Return the highest-priority info with identification set."""

    instructor = await _load_instructor(session, request)
    info = await _select_info_with_identification(
        session,
        instructor.instructor_id,
    )
    if info is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=IDENTIFICATION_NOT_FOUND,
        )

    return _to_info_response(info)


@router.patch(
    "/identification",
    response_model=InstructorInfoResponse,
    status_code=status.HTTP_200_OK,
)
async def update_identification(
    request: Request,
    identification_form: Annotated[InstructorIdentificationForm, Form()],
    session: AsyncSession = Depends(get_session),
) -> InstructorInfoResponse:
    """Replace identification details on the latest instructor info."""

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
            detail=IDENTIFICATION_UNDER_REVIEW,
        )

    if (
        latest.verification_status
        is InstructorVerificationStatus.PENDING_REVIEW
    ):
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

    object_key, image_url = await _upload_identification_image(
        session,
        settings,
        minio_client,
        identification_form.id_image,
        identification_form.id_image_content_type,
    )
    info.identification = {
        "identification_type": identification_form.identification_type,
        "id_image_url": image_url,
    }

    try:
        await session.commit()
    except Exception:
        await session.rollback()
        await _delete_uploaded_picture(
            minio_client,
            settings.minio_identification_bucket,
            object_key,
        )
        raise

    return _to_info_response(info)


__all__ = [
    "IDENTIFICATION_ALREADY_EXISTS",
    "IDENTIFICATION_IMAGE_UNAVAILABLE",
    "IDENTIFICATION_NOT_FOUND",
    "IDENTIFICATION_UNDER_REVIEW",
    "INSTRUCTOR_INFO_NOT_FOUND",
    "ONBOARD_NOT_FOUND",
    "router",
]
