"""Tests for the admin verification review endpoints."""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from app.base_dependencies import get_session
from app.main import create_app
from app.middleware.auth import MISSING_AUTHORIZATION
from app.services.admin.model import Admin, AdminStatus
from app.services.instructor.model import (
    Instructor,
    InstructorInfo,
    InstructorVerificationStatus,
)
from app.services.instructor.utils import INSTRUCTOR_NOT_FOUND
from app.services.notification.model import (
    Notification,
    NotificationAudience,
    NotificationType,
)
from app.services.outbox.model import Outbox, OutboxStatus
from app.services.permisson import (
    INSUFFICIENT_PERMISSIONS,
    RequireRolePermission,
    RoleEnum,
)
from app.services.verification import VERIFICATION_NOTIFICATION_CHANNEL
from app.services.verification.router import (
    INSTRUCTOR_INFO_NOT_FOUND,
    INSTRUCTOR_INFO_NOT_UNDER_REVIEW,
    INVALID_CURSOR,
    admin_router,
    router,
)
from tests.fakes import FakeRedis
from tests.helpers import (
    access_token,
    auth_headers,
    build_settings,
    seed_session,
)

LIST_PATH = "/verification/api/v1/"
NOTIFY_PATH = "/verification/api/v1/notify"
REVIEW_PATH = "/verification/api/v1/{instructor_info_id}/instructor-reviewed"


class FakeResult:
    """Minimal scalar result double for ``AsyncSession.exec``."""

    def __init__(self, values: list[Any]) -> None:
        self.values = list(values)

    def all(self) -> list[Any]:
        return list(self.values)

    def first(self) -> Any:
        return self.values[0] if self.values else None


class FakeVerificationSession:
    """In-memory session double for admin verification queries."""

    def __init__(
        self,
        details: list[InstructorInfo],
        *,
        instructor: Instructor | None = None,
        admin: Admin | None = None,
    ) -> None:
        self.details = list(details)
        self.instructor = instructor
        self.admin = admin
        self.added: list[Any] = []
        self.executed: list[Any] = []
        self.commits = 0
        self.rollbacks = 0
        self.commit_error: Exception | None = None

    async def exec(self, statement: Any) -> FakeResult:
        self.executed.append(statement)
        entity = statement.column_descriptions[0].get("entity")
        if entity is Instructor:
            return FakeResult(
                [self.instructor] if self.instructor is not None else []
            )
        if entity is Admin:
            return FakeResult([self.admin] if self.admin is not None else [])

        sql = str(statement).upper()
        params = statement.compile().params
        items = list(self.details)

        if "ASSIGN_DATE IS NOT NULL" in sql:
            items = [item for item in items if item.assign_date is not None]

        assigned_to = params.get("assigned_to_1")
        if assigned_to is not None:
            items = [
                item
                for item in items
                if item.assigned_to == assigned_to
            ]

        status = params.get("verification_status_1")
        if status is not None:
            items = [
                item
                for item in items
                if item.verification_status is status
            ]

        cursor_date = params.get("assign_date_1")
        cursor_date_match = params.get("assign_date_2")
        cursor_id = params.get("id_1")
        if (
            cursor_date is not None
            and cursor_date_match is not None
            and cursor_id is not None
        ):
            items = [
                item
                for item in items
                if item.assign_date > cursor_date
                or (
                    item.assign_date == cursor_date_match
                    and item.id > cursor_id
                )
            ]
        elif cursor_id is not None:
            items = [item for item in items if item.id == cursor_id]

        if "ORDER BY INSTRUCTOR_INFO.ASSIGN_DATE" in sql:
            items.sort(key=lambda item: (item.assign_date, item.id))
        else:
            items.sort(
                key=lambda item: (item.version, item.created_at),
                reverse=True,
            )

        limit = params.get("param_1")
        if limit is not None:
            items = items[:limit]

        return FakeResult(items)

    def add(self, model: Any) -> None:
        self.added.append(model)

    async def commit(self) -> None:
        if self.commit_error is not None:
            raise self.commit_error
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1


class FakePubSub:
    """Async pub/sub double that returns queued messages."""

    def __init__(self, messages: list[dict[str, Any]]) -> None:
        self.messages = list(messages)
        self.subscribed: str | None = None
        self.unsubscribed: str | None = None
        self.closed = False

    async def subscribe(self, channel: str) -> None:
        self.subscribed = channel

    async def unsubscribe(self, channel: str) -> None:
        self.unsubscribed = channel

    async def get_message(
        self,
        *,
        ignore_subscribe_messages: bool = False,
        timeout: float | None = None,
    ) -> dict[str, Any] | None:
        if self.messages:
            return self.messages.pop(0)
        return None

    async def aclose(self) -> None:
        self.closed = True


class FakeNotificationRedis(FakeRedis):
    """Fake Redis client with a pub/sub factory."""

    def __init__(self, messages: list[dict[str, Any]]) -> None:
        super().__init__()
        self.pubsub_instance = FakePubSub(messages)

    def pubsub(self) -> FakePubSub:
        return self.pubsub_instance


@contextmanager
def admin_client(
    session: FakeVerificationSession,
    redis: FakeRedis,
) -> Iterator[TestClient]:
    """Create an app with fake database and Redis dependencies."""

    settings = build_settings(
        auto_create_tables=False,
        cache_enabled=False,
        rate_limit_enabled=False,
    )
    app = create_app(settings, redis_client=redis)  # type: ignore[arg-type]

    async def override_get_session() -> Any:
        yield session

    app.dependency_overrides[get_session] = override_get_session

    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


def seed_admin_session(
    redis: FakeRedis,
    admin_id: UUID,
    role: str = "admin",
) -> None:
    """Store an admin session document in fake Redis."""

    seed_session(
        redis,
        user={
            "id": str(admin_id),
            "email": "admin@example.com",
            "role": role,
        },
    )


def admin_headers() -> dict[str, str]:
    """Return authentication headers for the seeded admin session."""

    return auth_headers(access_token())


def make_info(
    *,
    assigned_to: UUID | None = None,
    assign_date: datetime | None = None,
    status: InstructorVerificationStatus = (
        InstructorVerificationStatus.UNDER_REVIEW
    ),
    version: int = 1,
) -> InstructorInfo:
    """Build an instructor info row with admin assignment fields."""

    return InstructorInfo(
        instructor_id=uuid4(),
        assigned_to=assigned_to,
        assign_date=assign_date,
        verification_status=status,
        version=version,
        professional_info={"first_name": "Ada", "last_name": "Lovelace"},
    )


def make_admin(pending: int = 1) -> Admin:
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
    """Build the instructor account receiving review emails."""

    return Instructor(
        instructor_id=instructor_id,
        email="ada@example.com",
    )


def read_first_data_event(response: Any) -> str:
    """Read SSE lines until the first data event arrives."""

    for line in response.iter_lines():
        if line.startswith("data: "):
            return line
    raise AssertionError("No SSE data event received")


def test_admin_router_uses_admin_role_dependency() -> None:
    assert admin_router.prefix == "/verification/api/v1"
    assert len(admin_router.dependencies) == 1
    permission = admin_router.dependencies[0].dependency
    assert isinstance(permission, RequireRolePermission)
    assert permission.roles == {RoleEnum.ADMIN.value}

    assert len(router.dependencies) == 1
    instructor_permission = router.dependencies[0].dependency
    assert isinstance(instructor_permission, RequireRolePermission)
    assert instructor_permission.roles == {RoleEnum.INSTRUCTOR.value}


def test_list_filters_by_admin_and_status_in_assign_date_order() -> None:
    admin_id = uuid4()
    other_admin_id = uuid4()
    base = datetime(2026, 12, 2, tzinfo=timezone.utc)
    newest = make_info(
        assigned_to=admin_id,
        assign_date=base + timedelta(hours=2),
    )
    oldest = make_info(
        assigned_to=admin_id,
        assign_date=base,
    )
    verified = make_info(
        assigned_to=admin_id,
        assign_date=base + timedelta(hours=1),
        status=InstructorVerificationStatus.VERIFIED,
    )
    failed = make_info(
        assigned_to=admin_id,
        assign_date=base + timedelta(hours=3),
        status=InstructorVerificationStatus.REJECTED,
    )
    unassigned = make_info(
        assigned_to=other_admin_id,
        assign_date=base,
    )
    missing_date = make_info(assigned_to=admin_id)
    session = FakeVerificationSession(
        [newest, oldest, verified, failed, unassigned, missing_date]
    )
    redis = FakeRedis()
    seed_admin_session(redis, admin_id)

    with admin_client(session, redis) as client:
        response = client.get(
            LIST_PATH,
            params={"status": "UNDER_REVIEW"},
            headers=admin_headers(),
        )

    assert response.status_code == 200
    payload = response.json()
    assert [item["id"] for item in payload["items"]] == [
        str(oldest.id),
        str(newest.id),
    ]
    assert payload["next_cursor"] is None
    assert payload["items"][0]["assigned_to"] == str(admin_id)
    assert payload["items"][0]["assign_date"] is not None

    with admin_client(session, redis) as client:
        verified_response = client.get(
            LIST_PATH,
            params={"status": "VERIFIED"},
            headers=admin_headers(),
        )
        failed_response = client.get(
            LIST_PATH,
            params={"status": "FAILED"},
            headers=admin_headers(),
        )

    assert [item["id"] for item in verified_response.json()["items"]] == [
        str(verified.id)
    ]
    assert [item["id"] for item in failed_response.json()["items"]] == [
        str(failed.id)
    ]


def test_list_paginates_with_cursor_and_fixed_page_size() -> None:
    admin_id = uuid4()
    base = datetime(2026, 12, 2, tzinfo=timezone.utc)
    details = [
        make_info(
            assigned_to=admin_id,
            assign_date=base + timedelta(minutes=index),
        )
        for index in range(26)
    ]
    session = FakeVerificationSession(details)
    redis = FakeRedis()
    seed_admin_session(redis, admin_id)

    with admin_client(session, redis) as client:
        first = client.get(
            LIST_PATH,
            params={"status": "UNDER_REVIEW"},
            headers=admin_headers(),
        )
        assert first.status_code == 200
        first_payload = first.json()
        assert len(first_payload["items"]) == 25
        assert first_payload["next_cursor"] is not None

        second = client.get(
            LIST_PATH,
            params={
                "status": "UNDER_REVIEW",
                "cursor": first_payload["next_cursor"],
            },
            headers=admin_headers(),
        )

    assert second.status_code == 200
    second_payload = second.json()
    assert len(second_payload["items"]) == 1
    assert second_payload["next_cursor"] is None
    assert second_payload["items"][0]["id"] == str(details[-1].id)


def test_list_rejects_invalid_cursor() -> None:
    admin_id = uuid4()
    session = FakeVerificationSession([])
    redis = FakeRedis()
    seed_admin_session(redis, admin_id)

    with admin_client(session, redis) as client:
        response = client.get(
            LIST_PATH,
            params={"status": "UNDER_REVIEW", "cursor": "not-a-cursor"},
            headers=admin_headers(),
        )

    assert response.status_code == 400
    assert response.json() == {"detail": INVALID_CURSOR}


def test_list_validates_status_and_query_fields() -> None:
    admin_id = uuid4()
    session = FakeVerificationSession([])
    redis = FakeRedis()
    seed_admin_session(redis, admin_id)

    with admin_client(session, redis) as client:
        missing = client.get(LIST_PATH, headers=admin_headers())
        invalid = client.get(
            LIST_PATH,
            params={"status": "PENDING_REVIEW"},
            headers=admin_headers(),
        )
        extra = client.get(
            LIST_PATH,
            params={"status": "UNDER_REVIEW", "extra": "value"},
            headers=admin_headers(),
        )

    assert missing.status_code == 422
    assert invalid.status_code == 422
    assert extra.status_code == 422


def test_admin_routes_require_admin_role_and_authentication() -> None:
    admin_id = uuid4()
    session = FakeVerificationSession([])
    redis = FakeRedis()
    seed_admin_session(redis, admin_id, role="instructor")

    with admin_client(session, redis) as client:
        forbidden = client.get(
            LIST_PATH,
            params={"status": "UNDER_REVIEW"},
            headers=admin_headers(),
        )

    assert forbidden.status_code == 403
    assert forbidden.json() == {"detail": INSUFFICIENT_PERMISSIONS}

    redis = FakeRedis()
    with admin_client(session, redis) as client:
        unauthenticated = client.get(
            LIST_PATH,
            params={"status": "UNDER_REVIEW"},
        )

    assert unauthenticated.status_code == 401
    assert unauthenticated.json() == {"detail": MISSING_AUTHORIZATION}


def test_detail_returns_only_info_assigned_to_the_admin() -> None:
    admin_id = uuid4()
    other_admin_id = uuid4()
    base = datetime(2026, 12, 2, tzinfo=timezone.utc)
    assigned = make_info(assigned_to=admin_id, assign_date=base)
    other = make_info(assigned_to=other_admin_id, assign_date=base)
    session = FakeVerificationSession([assigned, other])
    redis = FakeRedis()
    seed_admin_session(redis, admin_id)

    with admin_client(session, redis) as client:
        own_response = client.get(
            f"{LIST_PATH}{assigned.id}",
            headers=admin_headers(),
        )
        other_response = client.get(
            f"{LIST_PATH}{other.id}",
            headers=admin_headers(),
        )
        missing_response = client.get(
            f"{LIST_PATH}{uuid4()}",
            headers=admin_headers(),
        )

    assert own_response.status_code == 200
    assert own_response.json()["id"] == str(assigned.id)
    assert own_response.json()["assigned_to"] == str(admin_id)

    assert other_response.status_code == 404
    assert other_response.json() == {"detail": INSTRUCTOR_INFO_NOT_FOUND}
    assert missing_response.status_code == 404


def test_notify_streams_only_messages_for_the_authenticated_admin() -> None:
    admin_id = uuid4()
    settings = build_settings(
        auto_create_tables=False,
        cache_enabled=False,
        rate_limit_enabled=False,
    )
    redis = FakeNotificationRedis(
        [
            {
                "type": "message",
                "data": json.dumps(
                    {
                        "channel": VERIFICATION_NOTIFICATION_CHANNEL,
                        "message": {
                            "recipient_id": str(uuid4()),
                            "id": str(uuid4()),
                        },
                    }
                ),
            },
            {
                "type": "message",
                "data": json.dumps(
                    {
                        "channel": VERIFICATION_NOTIFICATION_CHANNEL,
                        "message": {
                            "recipient_id": str(admin_id),
                            "id": str(uuid4()),
                        },
                    }
                ),
            },
        ]
    )
    seed_admin_session(redis, admin_id)
    app = create_app(settings, redis_client=redis)  # type: ignore[arg-type]

    with TestClient(app) as client:
        with client.stream(
            "GET",
            NOTIFY_PATH,
            headers=admin_headers(),
        ) as response:
            assert response.status_code == 200
            assert response.headers["content-type"].startswith(
                "text/event-stream"
            )
            event = read_first_data_event(response)

    payload = json.loads(event[len("data: "):])
    assert payload["recipient_id"] == str(admin_id)
    assert redis.pubsub_instance.subscribed == (
        VERIFICATION_NOTIFICATION_CHANNEL
    )
    assert redis.pubsub_instance.unsubscribed == (
        VERIFICATION_NOTIFICATION_CHANNEL
    )
    assert redis.pubsub_instance.closed is True


def test_notify_requires_admin_role() -> None:
    admin_id = uuid4()
    settings = build_settings(
        auto_create_tables=False,
        cache_enabled=False,
        rate_limit_enabled=False,
    )
    redis = FakeNotificationRedis([])
    seed_admin_session(redis, admin_id, role="instructor")
    app = create_app(settings, redis_client=redis)  # type: ignore[arg-type]

    with TestClient(app) as client:
        response = client.get(
            NOTIFY_PATH,
            headers=admin_headers(),
        )

    assert response.status_code == 403
    assert response.json() == {"detail": INSUFFICIENT_PERMISSIONS}


def review_url(instructor_info_id: UUID) -> str:
    """Build the admin review URL for one instructor info record."""

    return REVIEW_PATH.format(instructor_info_id=instructor_info_id)


def review_payload(**overrides: Any) -> dict[str, Any]:
    """Build a valid review payload with optional overrides."""

    payload: dict[str, Any] = {
        "status": "VERIFIED",
        "i_confirm": "confirm",
    }
    payload.update(overrides)
    return payload


def test_review_verified_updates_info_and_queues_email() -> None:
    admin_id = uuid4()
    base = datetime(2026, 12, 2, tzinfo=timezone.utc)
    info = make_info(assigned_to=admin_id, assign_date=base)
    instructor = make_instructor(info.instructor_id)
    admin = make_admin(pending=1)
    session = FakeVerificationSession(
        [info],
        instructor=instructor,
        admin=admin,
    )
    redis = FakeRedis()
    seed_admin_session(redis, admin_id)

    with admin_client(session, redis) as client:
        response = client.patch(
            review_url(info.id),
            json=review_payload(),
            headers=admin_headers(),
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["verification_status"] == "verified"
    assert payload["rejection_reason"] is None
    assert info.verification_status is InstructorVerificationStatus.VERIFIED
    assert info.rejection_reason is None
    assert admin.pending_verification_num == 0
    assert session.commits == 1
    assert session.executed[0]._for_update_arg is not None
    assert session.executed[2]._for_update_arg is not None

    notifications = [
        item for item in session.added if isinstance(item, Notification)
    ]
    outboxes = [item for item in session.added if isinstance(item, Outbox)]
    assert len(notifications) == 1
    assert len(outboxes) == 1

    email = notifications[0]
    assert email.type is NotificationType.EMAIL
    assert email.belongs_to is NotificationAudience.INSTRUCTOR
    assert email.user_id == instructor.instructor_id
    assert email.payload == {
        "template_type": "instructor_profile_verified",
        "content": {"full_name": "Ada Lovelace"},
        "to_email": instructor.email,
    }

    outbox = outboxes[0]
    assert outbox.status is OutboxStatus.PENDING
    assert outbox.table == "notification"
    assert outbox.ref_id == str(email.notification_id)
    assert outbox.payload == {
        "task_name": "process_notification",
        "argument": {"notification_id": str(email.notification_id)},
    }


def test_review_failed_persists_reason_and_queues_rejection_email() -> None:
    admin_id = uuid4()
    base = datetime(2026, 12, 2, tzinfo=timezone.utc)
    info = make_info(assigned_to=admin_id, assign_date=base)
    instructor = make_instructor(info.instructor_id)
    admin = make_admin(pending=1)
    session = FakeVerificationSession(
        [info],
        instructor=instructor,
        admin=admin,
    )
    redis = FakeRedis()
    seed_admin_session(redis, admin_id)

    with admin_client(session, redis) as client:
        response = client.patch(
            review_url(info.id),
            json=review_payload(
                status="FAILED",
                reason_for_rejection="  Blurry identification image.  ",
            ),
            headers=admin_headers(),
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["verification_status"] == "rejected"
    assert payload["rejection_reason"] == "Blurry identification image."
    assert info.verification_status is InstructorVerificationStatus.REJECTED
    assert info.rejection_reason == "Blurry identification image."
    assert admin.pending_verification_num == 0
    assert session.commits == 1

    email = next(
        item for item in session.added if isinstance(item, Notification)
    )
    assert email.payload == {
        "template_type": "instructor_profile_rejected",
        "content": {
            "full_name": "Ada Lovelace",
            "reason_for_rejection": "Blurry identification image.",
        },
        "to_email": instructor.email,
    }


@pytest.mark.parametrize(
    "payload",
    [
        {"i_confirm": "confirm"},
        {"status": "VERIFIED"},
        {"status": "VERIFIED", "i_confirm": "yes"},
        {"status": "PENDING_REVIEW", "i_confirm": "confirm"},
        {
            "status": "VERIFIED",
            "i_confirm": "confirm",
            "reason_for_rejection": "Not allowed",
        },
        {
            "status": "VERIFIED",
            "i_confirm": "confirm",
            "extra": "value",
        },
    ],
)
def test_review_validates_payload(payload: dict[str, Any]) -> None:
    admin_id = uuid4()
    info = make_info(
        assigned_to=admin_id,
        assign_date=datetime(2026, 12, 2, tzinfo=timezone.utc),
    )
    session = FakeVerificationSession(
        [info],
        instructor=make_instructor(info.instructor_id),
        admin=make_admin(),
    )
    redis = FakeRedis()
    seed_admin_session(redis, admin_id)

    with admin_client(session, redis) as client:
        response = client.patch(
            review_url(info.id),
            json=payload,
            headers=admin_headers(),
        )

    assert response.status_code == 422
    assert session.commits == 0
    assert session.added == []


def test_review_returns_404_for_missing_or_unassigned_info() -> None:
    admin_id = uuid4()
    other_admin_id = uuid4()
    info = make_info(
        assigned_to=other_admin_id,
        assign_date=datetime(2026, 12, 2, tzinfo=timezone.utc),
    )
    session = FakeVerificationSession(
        [info],
        instructor=make_instructor(info.instructor_id),
        admin=make_admin(),
    )
    redis = FakeRedis()
    seed_admin_session(redis, admin_id)

    with admin_client(session, redis) as client:
        unassigned = client.patch(
            review_url(info.id),
            json=review_payload(),
            headers=admin_headers(),
        )
        missing = client.patch(
            review_url(uuid4()),
            json=review_payload(),
            headers=admin_headers(),
        )

    assert unassigned.status_code == 404
    assert unassigned.json() == {"detail": INSTRUCTOR_INFO_NOT_FOUND}
    assert missing.status_code == 404
    assert session.commits == 0
    assert session.added == []


def test_review_returns_409_when_info_is_not_under_review() -> None:
    admin_id = uuid4()
    info = make_info(
        assigned_to=admin_id,
        assign_date=datetime(2026, 12, 2, tzinfo=timezone.utc),
        status=InstructorVerificationStatus.VERIFIED,
    )
    session = FakeVerificationSession(
        [info],
        instructor=make_instructor(info.instructor_id),
        admin=make_admin(),
    )
    redis = FakeRedis()
    seed_admin_session(redis, admin_id)

    with admin_client(session, redis) as client:
        response = client.patch(
            review_url(info.id),
            json=review_payload(),
            headers=admin_headers(),
        )

    assert response.status_code == 409
    assert response.json() == {
        "detail": INSTRUCTOR_INFO_NOT_UNDER_REVIEW
    }
    assert session.commits == 0
    assert session.added == []


def test_review_returns_404_when_instructor_account_is_missing() -> None:
    admin_id = uuid4()
    info = make_info(
        assigned_to=admin_id,
        assign_date=datetime(2026, 12, 2, tzinfo=timezone.utc),
    )
    session = FakeVerificationSession(
        [info],
        instructor=None,
        admin=make_admin(),
    )
    redis = FakeRedis()
    seed_admin_session(redis, admin_id)

    with admin_client(session, redis) as client:
        response = client.patch(
            review_url(info.id),
            json=review_payload(),
            headers=admin_headers(),
        )

    assert response.status_code == 404
    assert response.json() == {"detail": INSTRUCTOR_NOT_FOUND}
    assert session.commits == 0


def test_review_rolls_back_when_commit_fails() -> None:
    admin_id = uuid4()
    info = make_info(
        assigned_to=admin_id,
        assign_date=datetime(2026, 12, 2, tzinfo=timezone.utc),
    )
    session = FakeVerificationSession(
        [info],
        instructor=make_instructor(info.instructor_id),
        admin=make_admin(pending=1),
    )
    session.commit_error = RuntimeError("database unavailable")
    redis = FakeRedis()
    seed_admin_session(redis, admin_id)

    with admin_client(session, redis) as client:
        response = client.patch(
            review_url(info.id),
            json=review_payload(),
            headers=admin_headers(),
        )

    assert response.status_code == 500
    assert session.rollbacks == 1
    assert session.commits == 0


def test_review_requires_admin_role() -> None:
    admin_id = uuid4()
    info = make_info(
        assigned_to=admin_id,
        assign_date=datetime(2026, 12, 2, tzinfo=timezone.utc),
    )
    session = FakeVerificationSession(
        [info],
        instructor=make_instructor(info.instructor_id),
        admin=make_admin(),
    )
    redis = FakeRedis()
    seed_admin_session(redis, admin_id, role="instructor")

    with admin_client(session, redis) as client:
        response = client.patch(
            review_url(info.id),
            json=review_payload(),
            headers=admin_headers(),
        )

    assert response.status_code == 403
    assert response.json() == {"detail": INSUFFICIENT_PERMISSIONS}
    assert session.commits == 0
