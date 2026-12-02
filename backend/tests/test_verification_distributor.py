"""Tests for the instructor verification distributor task."""

import asyncio
import importlib
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

import pytest

from app.services.admin.model import Admin, AdminStatus
from app.services.instructor.model import (
    Instructor,
    InstructorInfo,
    InstructorVerificationStatus,
)
from app.services.notification.model import (
    Notification,
    NotificationAudience,
    NotificationType,
)
from app.services.outbox.model import Outbox, OutboxStatus
from app.services.verification import VERIFICATION_NOTIFICATION_CHANNEL
from app.services.verification.task import verification_distributor
from app.services.verification.task.verification_distributor import (
    VERIFICATION_DISTRIBUTOR_TASK_NAME,
    NoActiveAdminError,
    _distribute_verification,
    _get_instructor,
    _get_least_loaded_admin,
    _get_under_review_info,
    build_profile_verification_link,
)
from celery_app import celery_app
from tests.helpers import build_settings

distributor_module = importlib.import_module(
    "app.services.verification.task.verification_distributor"
)


class RetryCalled(Exception):
    """Raised by the fake Celery task when retry is requested."""

    def __init__(self, exc: Exception | None) -> None:
        super().__init__("retry requested")
        self.exc = exc


class FakeTask:
    """Minimal bound Celery task double."""

    def __init__(self) -> None:
        self.retry_calls: list[Exception | None] = []

    def retry(self, exc: Exception | None = None, **_: Any) -> None:
        self.retry_calls.append(exc)
        raise RetryCalled(exc)


class FakeScalarResult:
    """Minimal scalar result double for ``AsyncSession.exec``."""

    def __init__(self, value: Any) -> None:
        self.value = value

    def first(self) -> Any:
        return self.value


class FakeSession:
    """Minimal async SQLModel session double for distribution queries."""

    def __init__(
        self,
        info: InstructorInfo | None,
        admin: Admin | None,
        instructor: Instructor | None = None,
    ) -> None:
        self.info = info
        self.admin = admin
        self.instructor = instructor
        self.added: list[Any] = []
        self.executed: list[Any] = []
        self.commits = 0
        self.rollbacks = 0
        self.commit_error: Exception | None = None

    async def __aenter__(self) -> "FakeSession":
        return self

    async def __aexit__(self, *_: Any) -> bool:
        return False

    async def exec(self, statement: Any) -> FakeScalarResult:
        self.executed.append(statement)
        entity = statement.column_descriptions[0].get("entity")
        if entity is InstructorInfo:
            return FakeScalarResult(self.info)
        if entity is Admin:
            return FakeScalarResult(self.admin)
        if entity is Instructor:
            return FakeScalarResult(self.instructor)
        raise AssertionError(f"Unexpected query entity: {entity}")

    def add(self, model: Any) -> None:
        self.added.append(model)

    async def commit(self) -> None:
        if self.commit_error is not None:
            raise self.commit_error
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1


class FakeSessionFactory:
    """Build sessions backed by the same in-memory state."""

    def __init__(self, session: FakeSession) -> None:
        self.session = session

    def __call__(self) -> FakeSession:
        return self.session


def make_under_review_info() -> InstructorInfo:
    """Build an instructor info row ready for distribution."""

    return InstructorInfo(
        instructor_id=uuid4(),
        verification_status=InstructorVerificationStatus.UNDER_REVIEW,
        professional_info={
            "first_name": "Ada",
            "last_name": "Lovelace",
        },
    )


def make_admin(pending: int = 0) -> Admin:
    """Build an active admin with the supplied pending count."""

    return Admin(
        email="admin@example.com",
        first_name="Ada",
        last_name="Lovelace",
        hashed_password="hashed-password",
        status=AdminStatus.ACTIVE,
        pending_verification_num=pending,
    )


def make_instructor(instructor_id: UUID) -> Instructor:
    """Build the instructor account receiving submission updates."""

    return Instructor(
        instructor_id=instructor_id,
        email="ada@example.com",
    )


def test_task_options_and_registration() -> None:
    assert (
        verification_distributor.name
        == VERIFICATION_DISTRIBUTOR_TASK_NAME
        == "verification.verification_distributor"
    )
    assert verification_distributor.max_retries == 5
    assert verification_distributor.default_retry_delay == 10
    assert verification_distributor.acks_late is True
    assert verification_distributor.reject_on_worker_lost is True
    assert verification_distributor.acks_on_failure_or_timeout is False
    assert (
        "app.services.verification.task.verification_distributor"
        in celery_app.conf.imports
    )
    assert celery_app.conf.task_routes[
        "verification.verification_distributor"
    ] == {
        "queue": "task",
        "routing_key": "task",
    }


def test_build_profile_verification_link_adds_http_scheme() -> None:
    instructor_id = uuid4()

    assert build_profile_verification_link(
        "app.example.com/",
        instructor_id,
    ) == f"http://app.example.com/verify-profile/{instructor_id}"
    assert build_profile_verification_link(
        "https://app.example.com",
        instructor_id,
    ) == f"https://app.example.com/verify-profile/{instructor_id}"


def test_distributor_assigns_least_loaded_admin_and_queues_notifications(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    info = make_under_review_info()
    admin = make_admin(pending=2)
    instructor = make_instructor(info.instructor_id)
    session = FakeSession(info, admin, instructor)
    task = FakeTask()
    submitted_at = datetime(2026, 12, 2, 10, 30, tzinfo=timezone.utc)
    monkeypatch.setattr(
        distributor_module,
        "get_settings",
        lambda: build_settings(app_host="app.example.com"),
    )
    monkeypatch.setattr(
        distributor_module,
        "utc_now",
        lambda: submitted_at,
    )

    asyncio.run(
        _distribute_verification(
            task,
            info.instructor_id,
            FakeSessionFactory(session),  # type: ignore[arg-type]
        )
    )

    assert info.assigned_to == admin.admin_id
    assert info.assign_date == submitted_at
    assert admin.pending_verification_num == 3
    assert session.commits == 1
    assert task.retry_calls == []

    notifications = [
        item for item in session.added if isinstance(item, Notification)
    ]
    outboxes = [item for item in session.added if isinstance(item, Outbox)]
    assert len(notifications) == 3
    assert len(outboxes) == 3

    admin_email = next(
        item
        for item in notifications
        if item.type is NotificationType.EMAIL
        and item.belongs_to is NotificationAudience.ADMIN
    )
    assert admin_email.user_id == admin.admin_id
    assert admin_email.payload == {
        "template_type": "instructor profile verification request",
        "content": {
            "full_name": "Ada Lovelace",
            "link": (
                "http://app.example.com/verify-profile/"
                f"{info.instructor_id}"
            ),
        },
        "to_email": admin.email,
    }

    instructor_email = next(
        item
        for item in notifications
        if item.type is NotificationType.EMAIL
        and item.belongs_to is NotificationAudience.INSTRUCTOR
    )
    assert instructor_email.user_id == instructor.instructor_id
    assert instructor_email.payload == {
        "template_type": "profile_review_submitted",
        "content": {
            "full_name": "Ada Lovelace",
            "submitted_at": "December 02, 2026",
        },
        "to_email": instructor.email,
    }

    push = next(
        item
        for item in notifications
        if item.type is NotificationType.PUSH
    )
    assert push.belongs_to is NotificationAudience.ADMIN
    assert push.user_id == admin.admin_id
    assert push.payload == {
        "channel": VERIFICATION_NOTIFICATION_CHANNEL,
        "message": {
            **info.model_dump(mode="json"),
            "recipient_id": str(admin.admin_id),
        },
    }

    notification_ids = {str(item.notification_id) for item in notifications}
    assert {outbox.ref_id for outbox in outboxes} == notification_ids
    for outbox in outboxes:
        assert outbox.status is OutboxStatus.PENDING
        assert outbox.table == "notification"
        assert outbox.payload["task_name"] == "process_notification"
        assert outbox.payload["argument"]["notification_id"] in notification_ids


def test_distributor_uses_instructor_fallback_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    info = make_under_review_info()
    info.professional_info = {}
    session = FakeSession(
        info,
        make_admin(),
        make_instructor(info.instructor_id),
    )
    task = FakeTask()
    monkeypatch.setattr(
        distributor_module,
        "get_settings",
        lambda: build_settings(app_host="app.example.com"),
    )

    asyncio.run(
        _distribute_verification(
            task,
            info.instructor_id,
            FakeSessionFactory(session),  # type: ignore[arg-type]
        )
    )

    email = next(
        item
        for item in session.added
        if isinstance(item, Notification)
        and item.type is NotificationType.EMAIL
        and item.belongs_to is NotificationAudience.ADMIN
    )
    assert email.payload["content"]["full_name"] == "Instructor"


def test_distributor_skips_instructor_email_when_account_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    info = make_under_review_info()
    admin = make_admin()
    session = FakeSession(info, admin, None)
    task = FakeTask()
    monkeypatch.setattr(
        distributor_module,
        "get_settings",
        lambda: build_settings(app_host="app.example.com"),
    )

    asyncio.run(
        _distribute_verification(
            task,
            info.instructor_id,
            FakeSessionFactory(session),  # type: ignore[arg-type]
        )
    )

    notifications = [
        item for item in session.added if isinstance(item, Notification)
    ]
    outboxes = [item for item in session.added if isinstance(item, Outbox)]
    assert info.assigned_to == admin.admin_id
    assert info.assign_date is not None
    assert len(notifications) == 2
    assert len(outboxes) == 2
    assert all(
        item.belongs_to is NotificationAudience.ADMIN
        for item in notifications
    )


def test_distributor_skips_missing_under_review_info() -> None:
    session = FakeSession(None, make_admin())
    task = FakeTask()

    asyncio.run(
        _distribute_verification(
            task,
            uuid4(),
            FakeSessionFactory(session),  # type: ignore[arg-type]
        )
    )

    assert session.commits == 0
    assert session.added == []
    assert task.retry_calls == []


def test_distributor_is_idempotent_for_assigned_info() -> None:
    info = make_under_review_info()
    info.assigned_to = uuid4()
    session = FakeSession(info, make_admin())
    task = FakeTask()

    asyncio.run(
        _distribute_verification(
            task,
            info.instructor_id,
            FakeSessionFactory(session),  # type: ignore[arg-type]
        )
    )

    assert session.commits == 0
    assert session.added == []
    assert len(session.executed) == 1
    assert task.retry_calls == []


def test_distributor_retries_when_no_active_admin_exists() -> None:
    info = make_under_review_info()
    session = FakeSession(info, None)
    task = FakeTask()

    with pytest.raises(RetryCalled) as exc_info:
        asyncio.run(
            _distribute_verification(
                task,
                info.instructor_id,
                FakeSessionFactory(session),  # type: ignore[arg-type]
            )
        )

    assert isinstance(exc_info.value.exc, NoActiveAdminError)
    assert task.retry_calls == [exc_info.value.exc]
    assert session.commits == 0
    assert session.added == []


def test_distributor_rolls_back_when_commit_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    info = make_under_review_info()
    admin = make_admin()
    session = FakeSession(
        info,
        admin,
        make_instructor(info.instructor_id),
    )
    session.commit_error = RuntimeError("database unavailable")
    task = FakeTask()
    monkeypatch.setattr(
        distributor_module,
        "get_settings",
        lambda: build_settings(app_host="app.example.com"),
    )

    with pytest.raises(RuntimeError, match="database unavailable"):
        asyncio.run(
            _distribute_verification(
                task,
                info.instructor_id,
                FakeSessionFactory(session),  # type: ignore[arg-type]
            )
        )

    assert session.rollbacks == 1
    assert session.commits == 0


def test_distribution_queries_lock_rows_and_select_active_admins() -> None:
    info = make_under_review_info()
    admin = make_admin()
    instructor = make_instructor(info.instructor_id)
    session = FakeSession(info, admin, instructor)

    async def run() -> None:
        loaded_info = await _get_under_review_info(
            session,  # type: ignore[arg-type]
            info.instructor_id,
        )
        loaded_admin = await _get_least_loaded_admin(
            session,  # type: ignore[arg-type]
        )
        loaded_instructor = await _get_instructor(
            session,  # type: ignore[arg-type]
            info.instructor_id,
        )
        assert loaded_info is info
        assert loaded_admin is admin
        assert loaded_instructor is instructor

    asyncio.run(run())

    info_query, admin_query, instructor_query = session.executed
    assert info_query._for_update_arg is not None
    assert admin_query._for_update_arg is not None
    assert AdminStatus.ACTIVE in admin_query.compile().params.values()
    assert "PENDING_VERIFICATION_NUM" in str(admin_query).upper()
    assert "INSTRUCTOR_ID" in str(instructor_query).upper()
    assert isinstance(info.instructor_id, UUID)
