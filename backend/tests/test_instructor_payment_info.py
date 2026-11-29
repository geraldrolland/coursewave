"""Tests for instructor payment-information storage and versioning."""

from uuid import UUID

import pytest

from app.middleware.auth import MISSING_AUTHORIZATION
from app.services.instructor.model import (
    Instructor,
    InstructorInfo,
    InstructorVerificationStatus,
    Onboard,
    OnboardingStatus,
)
from app.services.instructor.router.payment_info import (
    INSTRUCTOR_INFO_NOT_FOUND,
    ONBOARD_NOT_FOUND,
    PAYMENT_INFO_ALREADY_EXISTS,
    PAYMENT_INFO_NOT_FOUND,
    PAYMENT_INFO_UNDER_REVIEW,
)
from app.services.instructor.schema import NIG_BANKS
from app.services.instructor.utils import (
    INSTRUCTOR_NOT_FOUND,
    INVALID_AUTH_SESSION,
)
from tests.fakes import FakeRedis
from tests.helpers import access_token, auth_headers, seed_session
from tests.instructor_fakes import (
    FakeInstructorSession,
    instructor_client,
    make_instructor,
)

PAYMENT_PATH = "/instructor/api/v1/payment_info"


def payment_headers() -> dict[str, str]:
    """Return authentication headers for the instructor session."""

    return auth_headers(access_token())


def seed_instructor_session(
    redis: FakeRedis,
    instructor: Instructor,
) -> None:
    """Store an instructor session document."""

    seed_session(
        redis,
        user={
            "id": str(instructor.instructor_id),
            "email": instructor.email,
            "role": "instructor",
        },
    )


def payment_payload(**overrides: object) -> dict[str, object]:
    """Build a valid payment-info payload."""

    payload: dict[str, object] = {
        "full_name": "Ada Lovelace",
        "account_number": "0123456789",
        "bank": "Access Bank",
    }
    payload.update(overrides)
    return payload


def make_info(
    instructor_id: UUID,
    *,
    version: int = 1,
    status: InstructorVerificationStatus = (
        InstructorVerificationStatus.PENDING_REVIEW
    ),
    payment_info: dict[str, object] | None = None,
    professional_info: dict[str, object] | None = None,
    education: dict[str, object] | None = None,
    identification: dict[str, object] | None = None,
) -> InstructorInfo:
    """Build an instructor info record for payment tests."""

    return InstructorInfo(
        instructor_id=instructor_id,
        version=version,
        verification_status=status,
        payment_info=payment_info,
        professional_info=professional_info,
        education=education,
        identification=identification,
    )


def test_nig_banks_contains_standard_and_mobile_banks() -> None:
    assert isinstance(NIG_BANKS, tuple)
    assert "Access Bank" in NIG_BANKS
    assert "Zenith Bank" in NIG_BANKS
    assert "Opay Digital Services" in NIG_BANKS
    assert "Moniepoint MFB" in NIG_BANKS
    assert "MTN MoMo PSB" in NIG_BANKS


def test_create_payment_info_stores_json_and_returns_info() -> None:
    instructor = make_instructor(password=None)
    info = InstructorInfo(instructor_id=instructor.instructor_id)
    onboard = Onboard(instructor_id=instructor.instructor_id)
    session = FakeInstructorSession(
        instructor,
        detail=info,
        onboard=onboard,
    )
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.post(
            PAYMENT_PATH,
            headers=payment_headers(),
            json=payment_payload(),
        )

    assert response.status_code == 201
    payload = response.json()
    assert payload["id"] == str(info.id)
    assert payload["payment_info"] == payment_payload()
    assert info.payment_info == payment_payload()
    assert session.added == []
    assert onboard.onboarding_step == 1
    assert onboard.onboarding_status is OnboardingStatus.IN_PROGRESS
    assert session.commits == 1


def test_create_payment_info_canonicalizes_bank_case() -> None:
    instructor = make_instructor(password=None)
    info = InstructorInfo(instructor_id=instructor.instructor_id)
    onboard = Onboard(instructor_id=instructor.instructor_id)
    session = FakeInstructorSession(
        instructor,
        detail=info,
        onboard=onboard,
    )
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.post(
            PAYMENT_PATH,
            headers=payment_headers(),
            json=payment_payload(bank="  access bank  "),
        )

    assert response.status_code == 201
    assert response.json()["payment_info"]["bank"] == "Access Bank"


def test_create_payment_info_accepts_mobile_bank() -> None:
    instructor = make_instructor(password=None)
    info = InstructorInfo(instructor_id=instructor.instructor_id)
    onboard = Onboard(instructor_id=instructor.instructor_id)
    session = FakeInstructorSession(
        instructor,
        detail=info,
        onboard=onboard,
    )
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.post(
            PAYMENT_PATH,
            headers=payment_headers(),
            json=payment_payload(bank="moniepoint mfb"),
        )

    assert response.status_code == 201
    assert response.json()["payment_info"]["bank"] == "Moniepoint MFB"


def test_create_payment_info_rejects_existing_info() -> None:
    instructor = make_instructor(password=None)
    info = InstructorInfo(
        instructor_id=instructor.instructor_id,
        payment_info=payment_payload(),
    )
    onboard = Onboard(instructor_id=instructor.instructor_id)
    session = FakeInstructorSession(
        instructor,
        detail=info,
        onboard=onboard,
    )
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.post(
            PAYMENT_PATH,
            headers=payment_headers(),
            json=payment_payload(),
        )

    assert response.status_code == 403
    assert response.json() == {"detail": PAYMENT_INFO_ALREADY_EXISTS}
    assert session.commits == 0
    assert onboard.onboarding_step == 0


def test_create_payment_info_completes_onboarding_at_max_steps() -> None:
    instructor = make_instructor(password=None)
    info = InstructorInfo(instructor_id=instructor.instructor_id)
    onboard = Onboard(
        instructor_id=instructor.instructor_id,
        onboarding_step=3,
    )
    session = FakeInstructorSession(
        instructor,
        detail=info,
        onboard=onboard,
    )
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.post(
            PAYMENT_PATH,
            headers=payment_headers(),
            json=payment_payload(),
        )

    assert response.status_code == 201
    assert onboard.onboarding_step == 4
    assert onboard.onboarding_status is OnboardingStatus.COMPLETED
    assert onboard.is_onboarded is True


def test_create_payment_info_preserves_in_progress_status() -> None:
    instructor = make_instructor(password=None)
    info = InstructorInfo(instructor_id=instructor.instructor_id)
    onboard = Onboard(
        instructor_id=instructor.instructor_id,
        onboarding_step=2,
        onboarding_status=OnboardingStatus.IN_PROGRESS,
    )
    session = FakeInstructorSession(
        instructor,
        detail=info,
        onboard=onboard,
    )
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.post(
            PAYMENT_PATH,
            headers=payment_headers(),
            json=payment_payload(),
        )

    assert response.status_code == 201
    assert onboard.onboarding_step == 3
    assert onboard.onboarding_status is OnboardingStatus.IN_PROGRESS


def test_create_payment_info_missing_instructor_returns_404() -> None:
    instructor = make_instructor(password=None)
    session = FakeInstructorSession(instructor)
    session.instructor = None
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.post(
            PAYMENT_PATH,
            headers=payment_headers(),
            json=payment_payload(),
        )

    assert response.status_code == 404
    assert response.json() == {"detail": INSTRUCTOR_NOT_FOUND}


def test_create_payment_info_missing_info_returns_404() -> None:
    instructor = make_instructor(password=None)
    session = FakeInstructorSession(instructor, details=[])
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.post(
            PAYMENT_PATH,
            headers=payment_headers(),
            json=payment_payload(),
        )

    assert response.status_code == 404
    assert response.json() == {"detail": INSTRUCTOR_INFO_NOT_FOUND}


def test_create_payment_info_missing_onboard_returns_404() -> None:
    instructor = make_instructor(password=None)
    info = InstructorInfo(instructor_id=instructor.instructor_id)
    session = FakeInstructorSession(
        instructor,
        detail=info,
        onboard=None,
    )
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.post(
            PAYMENT_PATH,
            headers=payment_headers(),
            json=payment_payload(),
        )

    assert response.status_code == 404
    assert response.json() == {"detail": ONBOARD_NOT_FOUND}
    assert info.payment_info is None
    assert session.commits == 0


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"full_name": "Ada"},
        payment_payload(bank="Unknown Bank"),
        payment_payload(account_number="123456789"),
        payment_payload(account_number="12345abcde"),
        payment_payload(full_name=""),
        {**payment_payload(), "extra": "field"},
    ],
)
def test_create_payment_info_rejects_invalid_payloads(
    payload: dict[str, object],
) -> None:
    instructor = make_instructor(password=None)
    info = InstructorInfo(instructor_id=instructor.instructor_id)
    onboard = Onboard(instructor_id=instructor.instructor_id)
    session = FakeInstructorSession(
        instructor,
        detail=info,
        onboard=onboard,
    )
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.post(
            PAYMENT_PATH,
            headers=payment_headers(),
            json=payload,
        )

    assert response.status_code == 422
    assert info.payment_info is None
    assert session.commits == 0


def test_create_payment_info_requires_authentication() -> None:
    instructor = make_instructor(password=None)
    session = FakeInstructorSession(instructor)
    redis = FakeRedis()

    with instructor_client(session, redis) as client:
        response = client.post(PAYMENT_PATH, json=payment_payload())

    assert response.status_code == 401
    assert response.json() == {"detail": MISSING_AUTHORIZATION}


def test_create_payment_info_rejects_incomplete_session() -> None:
    instructor = make_instructor(password=None)
    session = FakeInstructorSession(instructor)
    redis = FakeRedis()
    seed_session(
        redis,
        user={"id": "", "email": instructor.email, "role": "instructor"},
    )

    with instructor_client(session, redis) as client:
        response = client.post(
            PAYMENT_PATH,
            headers=payment_headers(),
            json=payment_payload(),
        )

    assert response.status_code == 401
    assert response.json() == {"detail": INVALID_AUTH_SESSION}


def test_create_payment_info_commit_failure_rolls_back() -> None:
    instructor = make_instructor(password=None)
    info = InstructorInfo(instructor_id=instructor.instructor_id)
    onboard = Onboard(instructor_id=instructor.instructor_id)
    session = FakeInstructorSession(
        instructor,
        detail=info,
        onboard=onboard,
    )
    session.commit_error = RuntimeError("database unavailable")
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.post(
            PAYMENT_PATH,
            headers=payment_headers(),
            json=payment_payload(),
        )

    assert response.status_code == 500
    assert session.rollbacks == 1


def test_get_payment_info_uses_status_priority() -> None:
    instructor = make_instructor(password=None)
    under_review = make_info(
        instructor.instructor_id,
        version=1,
        status=InstructorVerificationStatus.UNDER_REVIEW,
        payment_info=payment_payload(full_name="Under"),
    )
    pending = make_info(
        instructor.instructor_id,
        version=7,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        payment_info=payment_payload(full_name="Pending"),
    )
    verified = make_info(
        instructor.instructor_id,
        version=9,
        status=InstructorVerificationStatus.VERIFIED,
        payment_info=payment_payload(full_name="Verified"),
    )
    session = FakeInstructorSession(
        instructor,
        details=[under_review, pending, verified],
    )
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.get(
            PAYMENT_PATH,
            headers=payment_headers(),
        )

    assert response.status_code == 200
    assert response.json()["id"] == str(under_review.id)
    assert response.json()["payment_info"]["full_name"] == "Under"


def test_get_payment_info_prefers_pending_and_latest_version() -> None:
    instructor = make_instructor(password=None)
    pending_old = make_info(
        instructor.instructor_id,
        version=3,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        payment_info=payment_payload(full_name="Pending Old"),
    )
    pending_new = make_info(
        instructor.instructor_id,
        version=6,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        payment_info=payment_payload(full_name="Pending New"),
    )
    session = FakeInstructorSession(
        instructor,
        details=[pending_old, pending_new],
    )
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.get(
            PAYMENT_PATH,
            headers=payment_headers(),
        )

    assert response.status_code == 200
    assert response.json()["id"] == str(pending_new.id)


def test_get_payment_info_skips_infos_without_payment_info() -> None:
    instructor = make_instructor(password=None)
    under_review = make_info(
        instructor.instructor_id,
        version=8,
        status=InstructorVerificationStatus.UNDER_REVIEW,
        payment_info=None,
    )
    pending = make_info(
        instructor.instructor_id,
        version=6,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        payment_info=payment_payload(),
    )
    session = FakeInstructorSession(
        instructor,
        details=[under_review, pending],
    )
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.get(
            PAYMENT_PATH,
            headers=payment_headers(),
        )

    assert response.status_code == 200
    assert response.json()["id"] == str(pending.id)


def test_get_payment_info_missing_returns_404() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        status=InstructorVerificationStatus.VERIFIED,
        payment_info=None,
    )
    session = FakeInstructorSession(instructor, details=[info])
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.get(
            PAYMENT_PATH,
            headers=payment_headers(),
        )

    assert response.status_code == 404
    assert response.json() == {"detail": PAYMENT_INFO_NOT_FOUND}


def test_get_payment_info_requires_authentication() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        payment_info=payment_payload(),
    )
    session = FakeInstructorSession(instructor, details=[info])
    redis = FakeRedis()

    with instructor_client(session, redis) as client:
        response = client.get(PAYMENT_PATH)

    assert response.status_code == 401
    assert response.json() == {"detail": MISSING_AUTHORIZATION}


def test_update_payment_info_pending_updates_json() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        payment_info=payment_payload(),
    )
    session = FakeInstructorSession(instructor, details=[info])
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.patch(
            PAYMENT_PATH,
            headers=payment_headers(),
            json={
                "full_name": "Grace Hopper",
                "bank": "zenith bank",
            },
        )

    assert response.status_code == 200
    payment_info = response.json()["payment_info"]
    assert payment_info["full_name"] == "Grace Hopper"
    assert payment_info["bank"] == "Zenith Bank"
    assert payment_info["account_number"] == "0123456789"
    assert info.payment_info == payment_info
    assert session.added == []
    assert session.commits == 1


def test_update_payment_info_pending_without_info_returns_404() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        payment_info=None,
    )
    session = FakeInstructorSession(instructor, details=[info])
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.patch(
            PAYMENT_PATH,
            headers=payment_headers(),
            json={"full_name": "Grace Hopper"},
        )

    assert response.status_code == 404
    assert response.json() == {"detail": PAYMENT_INFO_NOT_FOUND}
    assert session.commits == 0


def test_update_payment_info_under_review_returns_403() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        status=InstructorVerificationStatus.UNDER_REVIEW,
        payment_info=payment_payload(),
    )
    session = FakeInstructorSession(instructor, details=[info])
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.patch(
            PAYMENT_PATH,
            headers=payment_headers(),
            json={"full_name": "Grace Hopper"},
        )

    assert response.status_code == 403
    assert response.json() == {"detail": PAYMENT_INFO_UNDER_REVIEW}
    assert session.added == []
    assert session.commits == 0


def test_update_payment_info_verified_creates_new_info() -> None:
    instructor = make_instructor(password=None)
    latest = make_info(
        instructor.instructor_id,
        version=3,
        status=InstructorVerificationStatus.VERIFIED,
        payment_info=payment_payload(),
        professional_info={"first_name": "Ada"},
        education={"institution_name": "University"},
        identification={"identification_type": "NATIONAL_ID"},
    )
    session = FakeInstructorSession(instructor, details=[latest])
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.patch(
            PAYMENT_PATH,
            headers=payment_headers(),
            json={"bank": "Opay Digital Services"},
        )

    assert response.status_code == 200
    new_info = next(
        item for item in session.added if isinstance(item, InstructorInfo)
    )
    assert new_info.version == 4
    assert (
        new_info.verification_status
        is InstructorVerificationStatus.PENDING_REVIEW
    )
    assert new_info.payment_info["bank"] == "Opay Digital Services"
    assert new_info.payment_info["full_name"] == "Ada Lovelace"
    assert new_info.professional_info == latest.professional_info
    assert new_info.education == latest.education
    assert new_info.identification == latest.identification
    assert response.json()["id"] == str(new_info.id)
    assert session.commits == 1


def test_update_payment_info_rejected_copies_verified_source() -> None:
    instructor = make_instructor(password=None)
    verified = make_info(
        instructor.instructor_id,
        version=4,
        status=InstructorVerificationStatus.VERIFIED,
        payment_info=payment_payload(
            full_name="Verified Name",
            bank="Access Bank",
        ),
    )
    rejected = make_info(
        instructor.instructor_id,
        version=5,
        status=InstructorVerificationStatus.REJECTED,
        payment_info=payment_payload(
            full_name="Rejected Name",
            bank="Zenith Bank",
        ),
    )
    session = FakeInstructorSession(
        instructor,
        details=[verified, rejected],
    )
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.patch(
            PAYMENT_PATH,
            headers=payment_headers(),
            json={"bank": "Opay Digital Services"},
        )

    assert response.status_code == 200
    new_info = next(
        item for item in session.added if isinstance(item, InstructorInfo)
    )
    assert new_info.version == 6
    assert new_info.payment_info["full_name"] == "Verified Name"
    assert new_info.payment_info["bank"] == "Opay Digital Services"
    assert session.commits == 1


def test_update_payment_info_rejected_falls_back_to_rejected() -> None:
    instructor = make_instructor(password=None)
    rejected = make_info(
        instructor.instructor_id,
        version=5,
        status=InstructorVerificationStatus.REJECTED,
        payment_info=payment_payload(
            full_name="Rejected Name",
            bank="Zenith Bank",
        ),
    )
    session = FakeInstructorSession(instructor, details=[rejected])
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.patch(
            PAYMENT_PATH,
            headers=payment_headers(),
            json={"bank": "Opay Digital Services"},
        )

    assert response.status_code == 200
    new_info = next(
        item for item in session.added if isinstance(item, InstructorInfo)
    )
    assert new_info.version == 6
    assert new_info.payment_info["full_name"] == "Rejected Name"
    assert new_info.payment_info["bank"] == "Opay Digital Services"
    assert session.commits == 1


def test_update_payment_info_empty_payload_returns_422() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        payment_info=payment_payload(),
    )
    session = FakeInstructorSession(instructor, details=[info])
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.patch(
            PAYMENT_PATH,
            headers=payment_headers(),
            json={},
        )

    assert response.status_code == 422
    assert session.commits == 0


@pytest.mark.parametrize(
    "payload",
    [
        {"bank": "Unknown Bank"},
        {"account_number": "123456789"},
        {"account_number": "12345abcde"},
        {"full_name": ""},
    ],
)
def test_update_payment_info_rejects_invalid_payloads(
    payload: dict[str, object],
) -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        payment_info=payment_payload(),
    )
    session = FakeInstructorSession(instructor, details=[info])
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.patch(
            PAYMENT_PATH,
            headers=payment_headers(),
            json=payload,
        )

    assert response.status_code == 422
    assert session.commits == 0


def test_update_payment_info_missing_info_returns_404() -> None:
    instructor = make_instructor(password=None)
    session = FakeInstructorSession(instructor, details=[])
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.patch(
            PAYMENT_PATH,
            headers=payment_headers(),
            json={"full_name": "Grace Hopper"},
        )

    assert response.status_code == 404
    assert response.json() == {"detail": INSTRUCTOR_INFO_NOT_FOUND}


def test_update_payment_info_commit_failure_rolls_back() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        payment_info=payment_payload(),
    )
    session = FakeInstructorSession(instructor, details=[info])
    session.commit_error = RuntimeError("database unavailable")
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.patch(
            PAYMENT_PATH,
            headers=payment_headers(),
            json={"full_name": "Grace Hopper"},
        )

    assert response.status_code == 500
    assert session.rollbacks == 1


def test_update_payment_info_requires_authentication() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        payment_info=payment_payload(),
    )
    session = FakeInstructorSession(instructor, details=[info])
    redis = FakeRedis()

    with instructor_client(session, redis) as client:
        response = client.patch(
            PAYMENT_PATH,
            json={"full_name": "Grace Hopper"},
        )

    assert response.status_code == 401
    assert response.json() == {"detail": MISSING_AUTHORIZATION}
