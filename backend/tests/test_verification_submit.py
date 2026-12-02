"""Tests for submitting instructor verification."""

from uuid import UUID

from app.middleware.auth import MISSING_AUTHORIZATION
from app.services.instructor.model import (
    Instructor,
    InstructorInfo,
    InstructorVerificationStatus,
)
from app.services.outbox.model import Outbox, OutboxStatus
from app.services.permisson import (
    INSUFFICIENT_PERMISSIONS,
    RequireRolePermission,
    RoleEnum,
)
from app.services.verification.router import (
    INSTRUCTOR_INFO_NOT_FOUND,
    VERIFICATION_SUBMITTED,
    router,
)
from tests.fakes import FakeRedis
from tests.helpers import access_token, auth_headers, seed_session
from tests.instructor_fakes import (
    FakeInstructorSession,
    instructor_client,
    make_instructor,
)

SUBMIT_PATH = "/verification/api/v1/submit"


def test_router_prefix_and_role_dependency() -> None:
    assert router.prefix == "/verification/api/v1"
    assert len(router.dependencies) == 1
    permission = router.dependencies[0].dependency
    assert isinstance(permission, RequireRolePermission)
    assert permission.roles == {RoleEnum.INSTRUCTOR.value}


def submit_headers() -> dict[str, str]:
    """Return authentication headers for the seeded session."""

    return auth_headers(access_token())


def seed_instructor_session(
    redis: FakeRedis,
    instructor: Instructor,
    role: str = "instructor",
) -> None:
    """Store a session document for the instructor."""

    seed_session(
        redis,
        user={
            "id": str(instructor.instructor_id),
            "email": instructor.email,
            "role": role,
        },
    )


def make_pending_info(instructor: Instructor) -> InstructorInfo:
    """Build an instructor info row awaiting submission."""

    return InstructorInfo(
        instructor_id=instructor.instructor_id,
        professional_info={
            "first_name": "Ada",
            "last_name": "Lovelace",
        },
    )


def test_submit_moves_pending_info_under_review_and_queues_distribution() -> None:
    instructor = make_instructor()
    info = make_pending_info(instructor)
    session = FakeInstructorSession(detail=info)
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.post(SUBMIT_PATH, headers=submit_headers())

    assert response.status_code == 200
    assert response.json() == {"message": VERIFICATION_SUBMITTED}
    assert info.verification_status is InstructorVerificationStatus.UNDER_REVIEW
    assert session.commits == 1

    outboxes = [item for item in session.added if isinstance(item, Outbox)]
    assert len(outboxes) == 1
    outbox = outboxes[0]
    assert outbox.status is OutboxStatus.PENDING
    assert outbox.payload == {
        "task_name": "verification_distributor",
        "argument": {"instructor_id": str(instructor.instructor_id)},
    }
    assert outbox.table == "instructor_info"
    assert outbox.ref_id == str(info.id)


def test_submit_ignores_info_that_is_not_pending_review() -> None:
    instructor = make_instructor()
    info = make_pending_info(instructor)
    info.verification_status = InstructorVerificationStatus.UNDER_REVIEW
    session = FakeInstructorSession(detail=info)
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.post(SUBMIT_PATH, headers=submit_headers())

    assert response.status_code == 404
    assert response.json() == {"detail": INSTRUCTOR_INFO_NOT_FOUND}
    assert session.commits == 0
    assert session.added == []


def test_submit_returns_404_when_no_info_exists() -> None:
    instructor = make_instructor()
    session = FakeInstructorSession()
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.post(SUBMIT_PATH, headers=submit_headers())

    assert response.status_code == 404
    assert response.json() == {"detail": INSTRUCTOR_INFO_NOT_FOUND}
    assert session.commits == 0


def test_submit_requires_instructor_role() -> None:
    instructor = make_instructor()
    info = make_pending_info(instructor)
    session = FakeInstructorSession(detail=info)
    redis = FakeRedis()
    seed_instructor_session(redis, instructor, role="student")

    with instructor_client(session, redis) as client:
        response = client.post(SUBMIT_PATH, headers=submit_headers())

    assert response.status_code == 403
    assert response.json() == {"detail": INSUFFICIENT_PERMISSIONS}
    assert info.verification_status is InstructorVerificationStatus.PENDING_REVIEW
    assert session.commits == 0


def test_submit_requires_authentication() -> None:
    instructor = make_instructor()
    session = FakeInstructorSession(detail=make_pending_info(instructor))
    redis = FakeRedis()

    with instructor_client(session, redis) as client:
        response = client.post(SUBMIT_PATH)

    assert response.status_code == 401
    assert response.json() == {"detail": MISSING_AUTHORIZATION}
    assert session.commits == 0


def test_submit_rolls_back_when_commit_fails() -> None:
    instructor = make_instructor()
    info = make_pending_info(instructor)
    session = FakeInstructorSession(detail=info)
    session.commit_error = RuntimeError("database unavailable")
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.post(SUBMIT_PATH, headers=submit_headers())

    assert response.status_code == 500
    assert session.rollbacks == 1
    assert session.commits == 0


def test_submit_query_locks_the_pending_info() -> None:
    instructor = make_instructor()
    info = make_pending_info(instructor)
    session = FakeInstructorSession(detail=info)
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.post(SUBMIT_PATH, headers=submit_headers())

    assert response.status_code == 200
    statement = session.executed[0]
    assert statement._for_update_arg is not None
    assert isinstance(info.id, UUID)
