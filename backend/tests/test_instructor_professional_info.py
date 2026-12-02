"""Tests for instructor professional-info storage and versioning."""

import json
from uuid import UUID, uuid4

import pytest

from app.middleware.auth import MISSING_AUTHORIZATION
from app.services.instructor.model import (
    Instructor,
    InstructorInfo,
    InstructorVerificationStatus,
    Onboard,
    OnboardingStatus,
)
from app.services.instructor.router.professional_info import (
    INSTRUCTOR_INFO_NOT_FOUND,
    ONBOARD_NOT_FOUND,
    PROFESSIONAL_INFO_ALREADY_EXISTS,
    PROFESSIONAL_INFO_NOT_FOUND,
    PROFESSIONAL_INFO_UNDER_REVIEW,
    PROFESSIONAL_PHOTO_UNAVAILABLE,
)
from app.services.instructor.schema import PROFESSIONAL_PHOTO_MAX_BYTES
from app.services.instructor.utils import (
    INSTRUCTOR_NOT_FOUND,
    INVALID_AUTH_SESSION,
)
from tests.fakes import FakeRedis
from tests.helpers import access_token, auth_headers, seed_session
from tests.instructor_fakes import (
    FakeInstructorSession,
    FakeMinio,
    instructor_client,
    make_instructor,
)

PROFILE_PATH = "/instructor/api/v1/professional_info"
BUCKET = "professional-photo"
PUBLIC_URL = "http://localhost:9000"
PHOTO_BYTES = b"professional-photo"


def profile_headers() -> dict[str, str]:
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


def profile_payload(**overrides: object) -> dict[str, object]:
    """Build a valid professional-info payload."""

    payload: dict[str, object] = {
        "first_name": "Ada",
        "last_name": "Lovelace",
        "gender": "female",
        "country_of_residence": "United Kingdom",
        "state": "England",
        "city": "London",
        "bio": "Mathematician and writer.",
        "headline": "Software engineer",
        "expertise": ["tech", "science"],
        "years_of_exp": 10,
        "current_occupation": "Engineer",
        "social_links": [
            {"linkedin": "https://www.linkedin.com/in/ada"},
        ],
    }
    payload.update(overrides)
    return payload


def profile_form(**overrides: object) -> dict[str, object]:
    """Build multipart form fields from the profile payload."""

    payload = profile_payload()
    form: dict[str, object] = dict(payload)
    form["expertise"] = json.dumps(payload["expertise"])
    form["social_links"] = json.dumps(payload["social_links"])
    form.update(overrides)
    return form


def professional_files(
    filename: str = "photo.jpg",
    data: bytes = PHOTO_BYTES,
) -> dict[str, tuple[str, bytes, str]]:
    """Build the professional photo multipart upload."""

    content_type = (
        "image/png" if filename.lower().endswith(".png") else "image/jpeg"
    )
    return {"professional_photo": (filename, data, content_type)}


def make_info(
    instructor_id: UUID,
    *,
    version: int = 1,
    status: InstructorVerificationStatus = (
        InstructorVerificationStatus.PENDING_REVIEW
    ),
    professional_info: dict[str, object] | None = None,
    education: dict[str, object] | None = None,
    payment_info: dict[str, object] | None = None,
    identification: dict[str, object] | None = None,
) -> InstructorInfo:
    """Build an instructor info record for professional-info tests."""

    return InstructorInfo(
        instructor_id=instructor_id,
        version=version,
        verification_status=status,
        professional_info=professional_info,
        education=education,
        payment_info=payment_info,
        identification=identification,
    )


def professional_info_payload(**overrides: object) -> dict[str, object]:
    """Build the expected stored professional-info JSON."""

    payload = profile_payload()
    payload.update(overrides)
    return payload


def test_create_professional_info_uploads_photo_and_returns_info() -> None:
    instructor = make_instructor(password=None)
    info = InstructorInfo(instructor_id=instructor.instructor_id)
    onboard = Onboard(instructor_id=instructor.instructor_id)
    session = FakeInstructorSession(
        instructor,
        detail=info,
        onboard=onboard,
    )
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            PROFILE_PATH,
            headers=profile_headers(),
            data=profile_form(),
            files=professional_files(),
        )

    assert response.status_code == 201
    payload = response.json()
    profile = payload["professional_info"]
    assert profile["first_name"] == "Ada"
    assert profile["last_name"] == "Lovelace"
    assert profile["gender"] == "female"
    assert profile["expertise"] == ["tech", "science"]
    assert profile["years_of_exp"] == 10
    assert profile["social_links"][0]["linkedin"].startswith(
        "https://www.linkedin.com/in/ada"
    )

    photo_url = profile["professional_photo_url"]
    object_key = photo_url.rsplit("/", 1)[-1]
    UUID(object_key)
    assert photo_url == f"{PUBLIC_URL}/{BUCKET}/{object_key}"

    assert len(minio.uploads) == 1
    upload = minio.uploads[0]
    assert upload["bucket"] == BUCKET
    assert upload["object_key"] == object_key
    assert upload["data"] == PHOTO_BYTES
    assert upload["content_type"] == "image/jpeg"

    assert info.professional_info == profile
    assert session.added == []
    assert onboard.onboarding_step == 1
    assert onboard.onboarding_status is OnboardingStatus.IN_PROGRESS
    assert session.commits == 1


def test_create_professional_info_treats_blank_optionals_as_none() -> None:
    instructor = make_instructor(password=None)
    info = InstructorInfo(instructor_id=instructor.instructor_id)
    onboard = Onboard(instructor_id=instructor.instructor_id)
    session = FakeInstructorSession(
        instructor,
        detail=info,
        onboard=onboard,
    )
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            PROFILE_PATH,
            headers=profile_headers(),
            data=profile_form(middle_name="", company=""),
            files=professional_files(),
        )

    assert response.status_code == 201
    profile = response.json()["professional_info"]
    assert "middle_name" not in profile
    assert "company" not in profile


def test_create_professional_info_rejects_existing_info() -> None:
    instructor = make_instructor(password=None)
    info = InstructorInfo(
        instructor_id=instructor.instructor_id,
        professional_info=professional_info_payload(),
    )
    onboard = Onboard(instructor_id=instructor.instructor_id)
    session = FakeInstructorSession(
        instructor,
        detail=info,
        onboard=onboard,
    )
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            PROFILE_PATH,
            headers=profile_headers(),
            data=profile_form(),
            files=professional_files(),
        )

    assert response.status_code == 403
    assert response.json() == {
        "detail": PROFESSIONAL_INFO_ALREADY_EXISTS,
    }
    assert minio.uploads == []
    assert session.commits == 0
    assert onboard.onboarding_step == 0


def test_create_professional_info_completes_onboarding_at_max_steps() -> None:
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
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            PROFILE_PATH,
            headers=profile_headers(),
            data=profile_form(),
            files=professional_files(),
        )

    assert response.status_code == 201
    assert onboard.onboarding_step == 4
    assert onboard.onboarding_status is OnboardingStatus.COMPLETED
    assert onboard.is_onboarded is True


def test_create_professional_info_preserves_in_progress_status() -> None:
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
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            PROFILE_PATH,
            headers=profile_headers(),
            data=profile_form(),
            files=professional_files(),
        )

    assert response.status_code == 201
    assert onboard.onboarding_step == 3
    assert onboard.onboarding_status is OnboardingStatus.IN_PROGRESS


def test_create_professional_info_missing_instructor_returns_404() -> None:
    instructor = make_instructor(password=None)
    session = FakeInstructorSession(instructor)
    session.instructor = None
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            PROFILE_PATH,
            headers=profile_headers(),
            data=profile_form(),
            files=professional_files(),
        )

    assert response.status_code == 404
    assert response.json() == {"detail": INSTRUCTOR_NOT_FOUND}
    assert minio.uploads == []


def test_create_professional_info_missing_info_returns_404() -> None:
    instructor = make_instructor(password=None)
    session = FakeInstructorSession(instructor, details=[])
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            PROFILE_PATH,
            headers=profile_headers(),
            data=profile_form(),
            files=professional_files(),
        )

    assert response.status_code == 404
    assert response.json() == {"detail": INSTRUCTOR_INFO_NOT_FOUND}
    assert minio.uploads == []


def test_create_professional_info_missing_onboard_cleans_up_photo() -> None:
    instructor = make_instructor(password=None)
    info = InstructorInfo(instructor_id=instructor.instructor_id)
    session = FakeInstructorSession(
        instructor,
        detail=info,
        onboard=None,
    )
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            PROFILE_PATH,
            headers=profile_headers(),
            data=profile_form(),
            files=professional_files(),
        )

    assert response.status_code == 404
    assert response.json() == {"detail": ONBOARD_NOT_FOUND}
    assert len(minio.uploads) == 1
    object_key = minio.uploads[0]["object_key"]
    assert (BUCKET, object_key) in minio.deleted
    assert info.professional_info is None
    assert session.commits == 0


def test_create_professional_info_requires_photo() -> None:
    instructor = make_instructor(password=None)
    info = InstructorInfo(instructor_id=instructor.instructor_id)
    onboard = Onboard(instructor_id=instructor.instructor_id)
    session = FakeInstructorSession(
        instructor,
        detail=info,
        onboard=onboard,
    )
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            PROFILE_PATH,
            headers=profile_headers(),
            data=profile_form(),
        )

    assert response.status_code == 422
    assert minio.uploads == []
    assert session.commits == 0


def test_create_professional_info_rejects_invalid_photo_extension() -> None:
    instructor = make_instructor(password=None)
    info = InstructorInfo(instructor_id=instructor.instructor_id)
    onboard = Onboard(instructor_id=instructor.instructor_id)
    session = FakeInstructorSession(
        instructor,
        detail=info,
        onboard=onboard,
    )
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            PROFILE_PATH,
            headers=profile_headers(),
            data=profile_form(),
            files=professional_files("photo.pdf"),
        )

    assert response.status_code == 422
    assert minio.uploads == []
    assert session.commits == 0


def test_create_professional_info_rejects_empty_photo() -> None:
    instructor = make_instructor(password=None)
    info = InstructorInfo(instructor_id=instructor.instructor_id)
    onboard = Onboard(instructor_id=instructor.instructor_id)
    session = FakeInstructorSession(
        instructor,
        detail=info,
        onboard=onboard,
    )
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            PROFILE_PATH,
            headers=profile_headers(),
            data=profile_form(),
            files=professional_files(data=b""),
        )

    assert response.status_code == 422
    assert minio.uploads == []
    assert session.commits == 0


def test_create_professional_info_accepts_exactly_five_megabytes() -> None:
    instructor = make_instructor(password=None)
    info = InstructorInfo(instructor_id=instructor.instructor_id)
    onboard = Onboard(instructor_id=instructor.instructor_id)
    session = FakeInstructorSession(
        instructor,
        detail=info,
        onboard=onboard,
    )
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            PROFILE_PATH,
            headers=profile_headers(),
            data=profile_form(),
            files=professional_files(
                data=b"x" * PROFESSIONAL_PHOTO_MAX_BYTES
            ),
        )

    assert response.status_code == 201
    assert len(minio.uploads) == 1


def test_create_professional_info_rejects_over_five_megabytes() -> None:
    instructor = make_instructor(password=None)
    info = InstructorInfo(instructor_id=instructor.instructor_id)
    onboard = Onboard(instructor_id=instructor.instructor_id)
    session = FakeInstructorSession(
        instructor,
        detail=info,
        onboard=onboard,
    )
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            PROFILE_PATH,
            headers=profile_headers(),
            data=profile_form(),
            files=professional_files(
                data=b"x" * (PROFESSIONAL_PHOTO_MAX_BYTES + 1)
            ),
        )

    assert response.status_code == 422
    assert minio.uploads == []
    assert session.commits == 0


def test_create_professional_info_rejects_invalid_json_fields() -> None:
    instructor = make_instructor(password=None)
    info = InstructorInfo(instructor_id=instructor.instructor_id)
    onboard = Onboard(instructor_id=instructor.instructor_id)
    session = FakeInstructorSession(
        instructor,
        detail=info,
        onboard=onboard,
    )
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            PROFILE_PATH,
            headers=profile_headers(),
            data=profile_form(expertise="not-json"),
            files=professional_files(),
        )

    assert response.status_code == 422
    assert minio.uploads == []
    assert session.commits == 0


@pytest.mark.parametrize(
    "overrides",
    [
        {"first_name": ""},
        {"gender": "invalid"},
        {"expertise": "[]"},
        {"years_of_exp": 0},
    ],
)
def test_create_professional_info_rejects_invalid_payloads(
    overrides: dict[str, object],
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
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            PROFILE_PATH,
            headers=profile_headers(),
            data=profile_form(**overrides),
            files=professional_files(),
        )

    assert response.status_code == 422
    assert info.professional_info is None
    assert session.commits == 0


def test_create_professional_info_rejects_extra_form_fields() -> None:
    instructor = make_instructor(password=None)
    info = InstructorInfo(instructor_id=instructor.instructor_id)
    onboard = Onboard(instructor_id=instructor.instructor_id)
    session = FakeInstructorSession(
        instructor,
        detail=info,
        onboard=onboard,
    )
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            PROFILE_PATH,
            headers=profile_headers(),
            data={**profile_form(), "extra": "field"},
            files=professional_files(),
        )

    assert response.status_code == 422
    assert minio.uploads == []
    assert session.commits == 0


def test_create_professional_info_requires_authentication() -> None:
    instructor = make_instructor(password=None)
    session = FakeInstructorSession(instructor)
    redis = FakeRedis()
    minio = FakeMinio()

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            PROFILE_PATH,
            data=profile_form(),
            files=professional_files(),
        )

    assert response.status_code == 401
    assert response.json() == {"detail": MISSING_AUTHORIZATION}
    assert minio.uploads == []


def test_create_professional_info_rejects_incomplete_session() -> None:
    instructor = make_instructor(password=None)
    session = FakeInstructorSession(instructor)
    redis = FakeRedis()
    minio = FakeMinio()
    seed_session(
        redis,
        user={"id": "", "email": instructor.email, "role": "instructor"},
    )

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            PROFILE_PATH,
            headers=profile_headers(),
            data=profile_form(),
            files=professional_files(),
        )

    assert response.status_code == 401
    assert response.json() == {"detail": INVALID_AUTH_SESSION}
    assert minio.uploads == []


def test_create_professional_info_minio_failure_returns_503() -> None:
    instructor = make_instructor(password=None)
    info = InstructorInfo(instructor_id=instructor.instructor_id)
    onboard = Onboard(instructor_id=instructor.instructor_id)
    session = FakeInstructorSession(
        instructor,
        detail=info,
        onboard=onboard,
    )
    redis = FakeRedis()
    minio = FakeMinio()
    minio.upload_error = RuntimeError("minio unavailable")
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            PROFILE_PATH,
            headers=profile_headers(),
            data=profile_form(),
            files=professional_files(),
        )

    assert response.status_code == 503
    assert response.json() == {
        "detail": PROFESSIONAL_PHOTO_UNAVAILABLE,
    }
    assert session.rollbacks == 1
    assert session.commits == 0


def test_create_professional_info_commit_failure_cleans_up_photo() -> None:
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
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            PROFILE_PATH,
            headers=profile_headers(),
            data=profile_form(),
            files=professional_files(),
        )

    assert response.status_code == 500
    assert session.rollbacks == 1
    assert len(minio.uploads) == 1
    object_key = minio.uploads[0]["object_key"]
    assert (BUCKET, object_key) in minio.deleted


def test_get_professional_info_uses_status_priority() -> None:
    instructor = make_instructor(password=None)
    under_review = make_info(
        instructor.instructor_id,
        version=1,
        status=InstructorVerificationStatus.UNDER_REVIEW,
        professional_info={"first_name": "Under"},
    )
    pending = make_info(
        instructor.instructor_id,
        version=7,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        professional_info={"first_name": "Pending"},
    )
    verified = make_info(
        instructor.instructor_id,
        version=9,
        status=InstructorVerificationStatus.VERIFIED,
        professional_info={"first_name": "Verified"},
    )
    session = FakeInstructorSession(
        instructor,
        details=[under_review, pending, verified],
    )
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.get(
            PROFILE_PATH,
            headers=profile_headers(),
        )

    assert response.status_code == 200
    assert response.json()["id"] == str(under_review.id)
    assert response.json()["professional_info"]["first_name"] == "Under"


def test_get_professional_info_prefers_pending_and_latest_version() -> None:
    instructor = make_instructor(password=None)
    pending_old = make_info(
        instructor.instructor_id,
        version=3,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        professional_info={"first_name": "Pending Old"},
    )
    pending_new = make_info(
        instructor.instructor_id,
        version=6,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        professional_info={"first_name": "Pending New"},
    )
    verified = make_info(
        instructor.instructor_id,
        version=9,
        status=InstructorVerificationStatus.VERIFIED,
        professional_info={"first_name": "Verified"},
    )
    session = FakeInstructorSession(
        instructor,
        details=[pending_old, pending_new, verified],
    )
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.get(
            PROFILE_PATH,
            headers=profile_headers(),
        )

    assert response.status_code == 200
    assert response.json()["id"] == str(pending_new.id)


def test_get_professional_info_skips_infos_without_professional_info() -> None:
    instructor = make_instructor(password=None)
    under_review = make_info(
        instructor.instructor_id,
        version=8,
        status=InstructorVerificationStatus.UNDER_REVIEW,
        professional_info=None,
    )
    pending = make_info(
        instructor.instructor_id,
        version=6,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        professional_info={"first_name": "Pending"},
    )
    session = FakeInstructorSession(
        instructor,
        details=[under_review, pending],
    )
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.get(
            PROFILE_PATH,
            headers=profile_headers(),
        )

    assert response.status_code == 200
    assert response.json()["id"] == str(pending.id)


def test_get_professional_info_missing_returns_404() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        status=InstructorVerificationStatus.VERIFIED,
        professional_info=None,
    )
    session = FakeInstructorSession(instructor, details=[info])
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.get(
            PROFILE_PATH,
            headers=profile_headers(),
        )

    assert response.status_code == 404
    assert response.json() == {"detail": PROFESSIONAL_INFO_NOT_FOUND}


def test_get_professional_info_requires_authentication() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        professional_info={"first_name": "Ada"},
    )
    session = FakeInstructorSession(instructor, details=[info])
    redis = FakeRedis()

    with instructor_client(session, redis) as client:
        response = client.get(PROFILE_PATH)

    assert response.status_code == 401
    assert response.json() == {"detail": MISSING_AUTHORIZATION}


def test_update_professional_info_pending_updates_json() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        professional_info=professional_info_payload(),
    )
    session = FakeInstructorSession(instructor, details=[info])
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.patch(
            PROFILE_PATH,
            headers=profile_headers(),
            data={"first_name": "Grace", "years_of_exp": 12},
        )

    assert response.status_code == 200
    profile = response.json()["professional_info"]
    assert profile["first_name"] == "Grace"
    assert profile["years_of_exp"] == 12
    assert profile["last_name"] == "Lovelace"
    assert profile["expertise"] == ["tech", "science"]
    assert info.professional_info == profile
    assert session.added == []
    assert session.commits == 1


def test_update_professional_info_pending_without_info_returns_404() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        professional_info=None,
    )
    session = FakeInstructorSession(instructor, details=[info])
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.patch(
            PROFILE_PATH,
            headers=profile_headers(),
            data={"first_name": "Grace"},
        )

    assert response.status_code == 404
    assert response.json() == {"detail": PROFESSIONAL_INFO_NOT_FOUND}
    assert session.commits == 0


def test_update_professional_info_under_review_returns_403() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        status=InstructorVerificationStatus.UNDER_REVIEW,
        professional_info=professional_info_payload(),
    )
    session = FakeInstructorSession(instructor, details=[info])
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.patch(
            PROFILE_PATH,
            headers=profile_headers(),
            data={"first_name": "Grace"},
        )

    assert response.status_code == 403
    assert response.json() == {"detail": PROFESSIONAL_INFO_UNDER_REVIEW}
    assert session.added == []
    assert session.commits == 0


def test_update_professional_info_verified_creates_new_info() -> None:
    instructor = make_instructor(password=None)
    latest = make_info(
        instructor.instructor_id,
        version=3,
        status=InstructorVerificationStatus.VERIFIED,
        professional_info=professional_info_payload(),
        education={"institution_name": "University"},
        payment_info={"bank": "Example Bank"},
        identification={"identification_type": "NATIONAL_ID"},
    )
    session = FakeInstructorSession(instructor, details=[latest])
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.patch(
            PROFILE_PATH,
            headers=profile_headers(),
            data={"headline": "Principal Engineer"},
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
    assert new_info.professional_info["headline"] == "Principal Engineer"
    assert new_info.professional_info["first_name"] == "Ada"
    assert new_info.education == latest.education
    assert new_info.payment_info == latest.payment_info
    assert new_info.identification == latest.identification
    assert response.json()["id"] == str(new_info.id)
    assert session.commits == 1


def test_update_professional_info_rejected_copies_verified_source() -> None:
    instructor = make_instructor(password=None)
    verified = make_info(
        instructor.instructor_id,
        version=4,
        status=InstructorVerificationStatus.VERIFIED,
        professional_info=professional_info_payload(
            first_name="Verified",
            headline="Verified Headline",
        ),
    )
    rejected = make_info(
        instructor.instructor_id,
        version=5,
        status=InstructorVerificationStatus.REJECTED,
        professional_info=professional_info_payload(
            first_name="Rejected",
            headline="Rejected Headline",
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
            PROFILE_PATH,
            headers=profile_headers(),
            data={"city": "Cambridge"},
        )

    assert response.status_code == 200
    new_info = next(
        item for item in session.added if isinstance(item, InstructorInfo)
    )
    assert new_info.version == 6
    assert new_info.professional_info["first_name"] == "Verified"
    assert new_info.professional_info["headline"] == "Verified Headline"
    assert new_info.professional_info["city"] == "Cambridge"
    assert session.commits == 1


def test_update_professional_info_rejected_falls_back_to_rejected() -> None:
    instructor = make_instructor(password=None)
    rejected = make_info(
        instructor.instructor_id,
        version=5,
        status=InstructorVerificationStatus.REJECTED,
        professional_info=professional_info_payload(
            first_name="Rejected",
            headline="Rejected Headline",
        ),
    )
    session = FakeInstructorSession(instructor, details=[rejected])
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.patch(
            PROFILE_PATH,
            headers=profile_headers(),
            data={"city": "Cambridge"},
        )

    assert response.status_code == 200
    new_info = next(
        item for item in session.added if isinstance(item, InstructorInfo)
    )
    assert new_info.version == 6
    assert new_info.professional_info["first_name"] == "Rejected"
    assert new_info.professional_info["city"] == "Cambridge"
    assert session.commits == 1


def test_update_professional_info_empty_form_returns_422() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        professional_info=professional_info_payload(),
    )
    session = FakeInstructorSession(instructor, details=[info])
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.patch(
            PROFILE_PATH,
            headers=profile_headers(),
        )

    assert response.status_code == 422
    assert session.commits == 0


@pytest.mark.parametrize(
    "data",
    [
        {"gender": "invalid"},
        {"first_name": ""},
        {"expertise": "[]"},
        {"years_of_exp": 0},
        {"social_links": "[]"},
    ],
)
def test_update_professional_info_rejects_invalid_payloads(
    data: dict[str, object],
) -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        professional_info=professional_info_payload(),
    )
    session = FakeInstructorSession(instructor, details=[info])
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.patch(
            PROFILE_PATH,
            headers=profile_headers(),
            data=data,
        )

    assert response.status_code == 422
    assert session.commits == 0


def test_update_professional_info_replaces_photo_and_keeps_old() -> None:
    instructor = make_instructor(password=None)
    old_url = f"{PUBLIC_URL}/{BUCKET}/existing"
    info = make_info(
        instructor.instructor_id,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        professional_info={
            **professional_info_payload(),
            "professional_photo_url": old_url,
        },
    )
    session = FakeInstructorSession(instructor, details=[info])
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.patch(
            PROFILE_PATH,
            headers=profile_headers(),
            files=professional_files("new.png"),
        )

    assert response.status_code == 200
    profile = response.json()["professional_info"]
    photo_url = profile["professional_photo_url"]
    assert photo_url != old_url
    object_key = photo_url.rsplit("/", 1)[-1]
    UUID(object_key)
    assert photo_url == f"{PUBLIC_URL}/{BUCKET}/{object_key}"
    assert profile["first_name"] == "Ada"
    assert len(minio.uploads) == 1
    assert minio.uploads[0]["bucket"] == BUCKET
    assert minio.uploads[0]["content_type"] == "image/png"
    assert minio.deleted == []
    assert session.commits == 1


def test_update_professional_info_minio_failure_returns_503() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        professional_info=professional_info_payload(),
    )
    session = FakeInstructorSession(instructor, details=[info])
    redis = FakeRedis()
    minio = FakeMinio()
    minio.upload_error = RuntimeError("minio unavailable")
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.patch(
            PROFILE_PATH,
            headers=profile_headers(),
            files=professional_files(),
        )

    assert response.status_code == 503
    assert response.json() == {
        "detail": PROFESSIONAL_PHOTO_UNAVAILABLE,
    }
    assert session.rollbacks == 1
    assert session.commits == 0


def test_update_professional_info_commit_failure_cleans_up_photo() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        professional_info=professional_info_payload(),
    )
    session = FakeInstructorSession(instructor, details=[info])
    session.commit_error = RuntimeError("database unavailable")
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.patch(
            PROFILE_PATH,
            headers=profile_headers(),
            files=professional_files(),
        )

    assert response.status_code == 500
    assert session.rollbacks == 1
    assert len(minio.uploads) == 1
    object_key = minio.uploads[0]["object_key"]
    assert (BUCKET, object_key) in minio.deleted


def test_update_professional_info_missing_info_returns_404() -> None:
    instructor = make_instructor(password=None)
    session = FakeInstructorSession(instructor, details=[])
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.patch(
            PROFILE_PATH,
            headers=profile_headers(),
            data={"first_name": "Grace"},
        )

    assert response.status_code == 404
    assert response.json() == {"detail": INSTRUCTOR_INFO_NOT_FOUND}


def test_update_professional_info_requires_authentication() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        professional_info=professional_info_payload(),
    )
    session = FakeInstructorSession(instructor, details=[info])
    redis = FakeRedis()

    with instructor_client(session, redis) as client:
        response = client.patch(
            PROFILE_PATH,
            data={"first_name": "Grace"},
        )

    assert response.status_code == 401
    assert response.json() == {"detail": MISSING_AUTHORIZATION}


def test_professional_info_latest_info_selection() -> None:
    instructor = make_instructor(password=None)
    older = make_info(
        instructor.instructor_id,
        version=1,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        professional_info=professional_info_payload(first_name="Older"),
    )
    latest = make_info(
        instructor.instructor_id,
        version=2,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        professional_info=professional_info_payload(first_name="Latest"),
    )
    session = FakeInstructorSession(
        instructor,
        details=[older, latest],
    )
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.get(
            PROFILE_PATH,
            headers=profile_headers(),
        )

    assert response.status_code == 200
    assert response.json()["id"] == str(latest.id)


def test_professional_info_uuid_type() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        professional_info={"first_name": "Ada"},
    )

    assert isinstance(info.id, UUID)
    assert isinstance(uuid4(), UUID)
