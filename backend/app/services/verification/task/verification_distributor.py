"""Celery task that distributes instructor verification requests."""

import asyncio
import logging
from uuid import UUID

from celery import Task
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.base_config import get_settings
from app.base_utils import utc_now
from app.db_config import create_postgresql_engine
from app.services.admin.model import Admin, AdminStatus
from app.services.instructor.model import (
    Instructor,
    InstructorInfo,
    InstructorVerificationStatus,
)
from app.services.instructor.utils import instructor_full_name
from app.services.notification.model import (
    Notification,
    NotificationAudience,
    NotificationType,
)
from app.services.notification.template_manager import TemplateType
from app.services.outbox.model import Outbox, OutboxStatus
from app.services.verification import VERIFICATION_NOTIFICATION_CHANNEL
from celery_app import TASK_MAX_RETRIES, celery_app

logger = logging.getLogger(
    "verification_service.task.verification_distributor"
)

VERIFICATION_DISTRIBUTOR_TASK_NAME = (
    "verification.verification_distributor"
)


class VerificationDistributionError(RuntimeError):
    """Raised when a verification request cannot be distributed."""


class NoActiveAdminError(VerificationDistributionError):
    """Raised when no active admin is available for verification work."""


def build_profile_verification_link(
    app_host: str,
    instructor_id: UUID,
) -> str:
    """Build the admin-facing profile verification URL."""

    base_url = app_host.rstrip("/")
    if not base_url.startswith(("http://", "https://")):
        base_url = f"http://{base_url}"

    return f"{base_url}/verify-profile/{instructor_id}"


def _build_notification_outbox(notification: Notification) -> Outbox:
    """Build the outbox row that dispatches one notification."""

    return Outbox(
        status=OutboxStatus.PENDING,
        payload={
            "task_name": "process_notification",
            "argument": {
                "notification_id": str(notification.notification_id),
            },
        },
        table="notification",
        ref_id=str(notification.notification_id),
    )


async def _get_under_review_info(
    session: AsyncSession,
    instructor_id: UUID,
) -> InstructorInfo | None:
    """Return the instructor's newest info currently under review."""

    result = await session.exec(
        select(InstructorInfo)
        .where(
            col(InstructorInfo.instructor_id) == instructor_id,
            col(InstructorInfo.verification_status)
            == InstructorVerificationStatus.UNDER_REVIEW,
        )
        .order_by(
            col(InstructorInfo.version).desc(),
            col(InstructorInfo.created_at).desc(),
        )
        .with_for_update()
        .limit(1)
    )
    return result.first()


async def _get_least_loaded_admin(
    session: AsyncSession,
) -> Admin | None:
    """Return the active admin with the fewest pending verifications."""

    result = await session.exec(
        select(Admin)
        .where(col(Admin.status) == AdminStatus.ACTIVE)
        .order_by(
            col(Admin.pending_verification_num).asc(),
            col(Admin.created_at).asc(),
            col(Admin.admin_id).asc(),
        )
        .with_for_update()
        .limit(1)
    )
    return result.first()


async def _get_instructor(
    session: AsyncSession,
    instructor_id: UUID,
) -> Instructor | None:
    """Return the instructor account receiving submission updates."""

    result = await session.exec(
        select(Instructor).where(
            col(Instructor.instructor_id) == instructor_id
        )
    )
    return result.first()


async def _distribute_verification(
    task: Task,
    instructor_id: UUID,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Assign under-review instructor info to the least-loaded admin."""

    async with session_factory() as session:
        info = await _get_under_review_info(session, instructor_id)
        if info is None:
            logger.info(
                "No under-review instructor info found for %s",
                instructor_id,
            )
            return

        if info.assigned_to is not None:
            logger.info(
                "Instructor info %s is already assigned to %s",
                info.id,
                info.assigned_to,
            )
            return

        admin = await _get_least_loaded_admin(session)
        if admin is None:
            logger.warning(
                "No active admin is available to review instructor %s",
                instructor_id,
            )
            raise task.retry(exc=NoActiveAdminError())

        admin.pending_verification_num += 1
        submitted_at = utc_now()
        info.assigned_to = admin.admin_id
        info.assign_date = submitted_at

        settings = get_settings()
        admin_email_notification = Notification(
            type=NotificationType.EMAIL,
            payload={
                "template_type": (
                    TemplateType.INSTRUCTOR_PROFILE_VERIFICATION_REQUEST.value
                ),
                "content": {
                    "full_name": instructor_full_name(info),
                    "link": build_profile_verification_link(
                        settings.app_host,
                        instructor_id,
                    ),
                },
                "to_email": admin.email,
            },
            belongs_to=NotificationAudience.ADMIN,
            user_id=admin.admin_id,
        )
        push_notification = Notification(
            type=NotificationType.PUSH,
            payload={
                "channel": VERIFICATION_NOTIFICATION_CHANNEL,
                "message": {
                    **info.model_dump(mode="json"),
                    "recipient_id": str(admin.admin_id),
                },
            },
            belongs_to=NotificationAudience.ADMIN,
            user_id=admin.admin_id,
        )

        session.add(admin_email_notification)
        session.add(push_notification)
        session.add(_build_notification_outbox(admin_email_notification))
        session.add(_build_notification_outbox(push_notification))

        instructor = await _get_instructor(session, instructor_id)
        if instructor is None:
            logger.warning(
                "No instructor account found for verification confirmation %s",
                instructor_id,
            )
        else:
            instructor_email_notification = Notification(
                type=NotificationType.EMAIL,
                payload={
                    "template_type": (
                        TemplateType.PROFILE_REVIEW_SUBMITTED.value
                    ),
                    "content": {
                        "full_name": instructor_full_name(info),
                        "submitted_at": submitted_at.strftime("%B %d, %Y"),
                    },
                    "to_email": instructor.email,
                },
                belongs_to=NotificationAudience.INSTRUCTOR,
                user_id=instructor.instructor_id,
            )
            session.add(instructor_email_notification)
            session.add(
                _build_notification_outbox(instructor_email_notification)
            )

        try:
            await session.commit()
        except Exception:
            await session.rollback()
            raise

        logger.info(
            "Assigned instructor %s to admin %s",
            instructor_id,
            admin.admin_id,
        )


@celery_app.task(
    bind=True,
    name=VERIFICATION_DISTRIBUTOR_TASK_NAME,
    max_retries=TASK_MAX_RETRIES,
    default_retry_delay=10,
    acks_late=True,
    reject_on_worker_lost=True,
    acks_on_failure_or_timeout=False,
)
def verification_distributor(self: Task, instructor_id: str) -> None:
    """Distribute one instructor verification request to an admin."""

    try:
        parsed_instructor_id = UUID(instructor_id)
    except (TypeError, ValueError):
        logger.warning(
            "Skipping verification distribution for invalid instructor ID %r",
            instructor_id,
        )
        return

    async def run() -> None:
        engine = create_postgresql_engine()
        session_factory = async_sessionmaker(
            bind=engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )

        try:
            await _distribute_verification(
                self,
                parsed_instructor_id,
                session_factory,
            )
        finally:
            await engine.dispose()
            create_postgresql_engine.cache_clear()

    asyncio.run(run())


__all__ = [
    "NoActiveAdminError",
    "VERIFICATION_DISTRIBUTOR_TASK_NAME",
    "VerificationDistributionError",
    "build_profile_verification_link",
    "_get_instructor",
    "verification_distributor",
]
