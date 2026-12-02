"""Instructor education routes."""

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
    InstructorEducationForm,
    InstructorEducationUpdateForm,
    InstructorInfoResponse,
)
from app.services.instructor.utils import (
    INSTRUCTOR_NOT_FOUND,
    _authenticated_instructor_id,
    _delete_uploaded_picture,
)
from app.services.storage.minio import (
    build_certificate_url,
    upload_profile_picture,
)

router = APIRouter(prefix="/instructor/api/v1", tags=["instructors"])
logger = logging.getLogger("instructor_service.router")

EDUCATION_ALREADY_EXISTS = "Education already exists"
EDUCATION_NOT_FOUND = "Education not found"
EDUCATION_UNDER_REVIEW = (
    "Education cannot be updated while verification is under review"
)
EDUCATION_CERTIFICATE_UNAVAILABLE = (
    "Education certificate service unavailable"
)
INSTRUCTOR_INFO_NOT_FOUND = "Instructor info not found"
ONBOARD_NOT_FOUND = "Onboard record not found"

EDUCATION_STATUS_PRIORITY = (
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
    require_education: bool = False,
) -> InstructorInfo | None:
    """Return the latest instructor info with the requested status."""

    statement = select(InstructorInfo).where(
        col(InstructorInfo.instructor_id) == instructor_id,
        col(InstructorInfo.verification_status) == verification_status,
    )
    if require_education:
        statement = statement.where(
            col(InstructorInfo.education).is_not(None)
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


async def _select_info_with_education(
    session: AsyncSession,
    instructor_id: UUID,
) -> InstructorInfo | None:
    """Return the highest-priority info record that has education set."""

    for verification_status in EDUCATION_STATUS_PRIORITY:
        info = await _get_latest_info_by_status(
            session,
            instructor_id,
            verification_status,
            require_education=True,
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


def _apply_education_updates(
    info: InstructorInfo,
    payload: InstructorEducationUpdateForm,
) -> None:
    """Apply supplied, non-null education fields to the info JSON."""

    education = dict(info.education or {})
    if payload.institution_name is not None:
        education["institution_name"] = payload.institution_name
    if payload.degree_type is not None:
        education["degree_type"] = payload.degree_type.value
    if payload.field_of_study is not None:
        education["field_of_study"] = payload.field_of_study

    info.education = education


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


async def _upload_certificate(
    session: AsyncSession,
    settings: Settings,
    minio_client: Minio,
    upload: UploadFile,
    content_type: str,
) -> tuple[str, str]:
    """Upload a certificate and return its object key and URL."""

    upload_data = await upload.read()
    object_key = str(uuid4())
    certificate_url = build_certificate_url(settings, object_key)

    try:
        await run_in_threadpool(
            upload_profile_picture,
            minio_client,
            settings.minio_certificate_bucket,
            object_key,
            upload_data,
            content_type,
        )
    except Exception as exc:
        await session.rollback()
        logger.exception("Failed to upload an education certificate")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=EDUCATION_CERTIFICATE_UNAVAILABLE,
        ) from exc

    return object_key, certificate_url


@router.post(
    "/education",
    response_model=InstructorInfoResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_education(
    request: Request,
    education_form: Annotated[InstructorEducationForm, Form()],
    session: AsyncSession = Depends(get_session),
) -> InstructorInfoResponse:
    """Store education details on the instructor's latest info record."""

    settings: Settings = request.app.state.settings
    minio_client: Minio = request.app.state.minio

    instructor = await _load_instructor(session, request)
    info = await _load_info(session, instructor)

    if info.education is not None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=EDUCATION_ALREADY_EXISTS,
        )

    object_key, certificate_url = await _upload_certificate(
        session,
        settings,
        minio_client,
        education_form.certificate_image,
        education_form.certificate_content_type,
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
            settings.minio_certificate_bucket,
            object_key,
        )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ONBOARD_NOT_FOUND,
        )

    info.education = {
        "institution_name": education_form.institution_name,
        "degree_type": education_form.degree_type.value,
        "field_of_study": education_form.field_of_study,
        "certificate_url": certificate_url,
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
            settings.minio_certificate_bucket,
            object_key,
        )
        raise

    return _to_info_response(info)


@router.get(
    "/education",
    response_model=InstructorInfoResponse,
    status_code=status.HTTP_200_OK,
)
async def get_education(
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> InstructorInfoResponse:
    """Return the highest-priority instructor info with education set."""

    instructor = await _load_instructor(session, request)
    info = await _select_info_with_education(
        session,
        instructor.instructor_id,
    )
    if info is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=EDUCATION_NOT_FOUND,
        )

    return _to_info_response(info)


@router.patch(
    "/education",
    response_model=InstructorInfoResponse,
    status_code=status.HTTP_200_OK,
)
async def update_education(
    request: Request,
    education_form: Annotated[InstructorEducationUpdateForm, Form()],
    session: AsyncSession = Depends(get_session),
) -> InstructorInfoResponse:
    """Update education or create a new info version for the instructor."""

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
            detail=EDUCATION_UNDER_REVIEW,
        )

    if (
        latest.verification_status
        is InstructorVerificationStatus.PENDING_REVIEW
    ):
        if latest.education is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=EDUCATION_NOT_FOUND,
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

    _apply_education_updates(info, education_form)

    uploaded_object_key: str | None = None
    if education_form.certificate_image is not None:
        uploaded_object_key, certificate_url = await _upload_certificate(
            session,
            settings,
            minio_client,
            education_form.certificate_image,
            education_form.certificate_content_type,
        )
        education = dict(info.education or {})
        education["certificate_url"] = certificate_url
        info.education = education

    try:
        await session.commit()
    except Exception:
        await session.rollback()
        if uploaded_object_key is not None:
            await _delete_uploaded_picture(
                minio_client,
                settings.minio_certificate_bucket,
                uploaded_object_key,
            )
        raise

    return _to_info_response(info)


__all__ = [
    "EDUCATION_ALREADY_EXISTS",
    "EDUCATION_CERTIFICATE_UNAVAILABLE",
    "EDUCATION_NOT_FOUND",
    "EDUCATION_UNDER_REVIEW",
    "INSTRUCTOR_INFO_NOT_FOUND",
    "ONBOARD_NOT_FOUND",
    "router",
]
