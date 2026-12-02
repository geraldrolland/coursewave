"""Tests for instructor education creation."""

from uuid import UUID, uuid4

from app.middleware.auth import MISSING_AUTHORIZATION
from app.services.instructor.model import (
    Instructor,
    InstructorInfo,
    InstructorVerificationStatus,
    Onboard,
    OnboardingStatus,
)
from app.services.instructor.router.education import (
    EDUCATION_ALREADY_EXISTS,
    EDUCATION_CERTIFICATE_UNAVAILABLE,
    EDUCATION_NOT_FOUND,
    EDUCATION_UNDER_REVIEW,
    INSTRUCTOR_INFO_NOT_FOUND,
    ONBOARD_NOT_FOUND,
)
from app.services.instructor.schema import (
    EDUCATION_CERTIFICATE_MAX_BYTES,
)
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

EDUCATION_PATH = "/instructor/api/v1/education"
BUCKET = "certificate"
PUBLIC_URL = "http://localhost:9000"
CERTIFICATE_BYTES = b"education-certificate"


def education_headers() -> dict[str, str]:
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


def education_data(**overrides: str) -> dict[str, str]:
    """Build the text fields of an education multipart form."""

    data = {
        "institution_name": "University of London",
        "degree_type": "bachelors",
        "field_of_study": "Computer Science",
    }
    data.update(overrides)
    return data


def certificate_files(
    filename: str = "certificate.jpg",
    data: bytes = CERTIFICATE_BYTES,
) -> dict[str, tuple[str, bytes, str]]:
    """Build the certificate image multipart upload."""

    content_type = (
        "image/png" if filename.lower().endswith(".png") else "image/jpeg"
    )
    return {"certificate_image": (filename, data, content_type)}


def education_payload(**overrides: str) -> dict[str, str]:
    """Build an education JSON payload."""

    payload = {
        "institution_name": "Existing University",
        "degree_type": "masters",
        "field_of_study": "Data Science",
        "certificate_url": f"{PUBLIC_URL}/{BUCKET}/existing",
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
    education: dict[str, str] | None = None,
    professional_info: dict[str, object] | None = None,
    payment_info: dict[str, object] | None = None,
    identification: dict[str, object] | None = None,
) -> InstructorInfo:
    """Build an instructor info record for education tests."""

    return InstructorInfo(
        instructor_id=instructor_id,
        version=version,
        verification_status=status,
        education=education,
        professional_info=professional_info,
        payment_info=payment_info,
        identification=identification,
    )


def test_create_education_stores_json_and_returns_instructor_info() -> None:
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
            EDUCATION_PATH,
            headers=education_headers(),
            data=education_data(),
            files=certificate_files(),
        )

    assert response.status_code == 201
    payload = response.json()
    assert set(payload) == {
        "id",
        "instructor_id",
        "verification_status",
        "rejection_reason",
        "version",
        "professional_info",
        "education",
        "payment_info",
        "identification",
        "created_at",
        "updated_at",
    }
    assert payload["id"] == str(info.id)
    assert payload["instructor_id"] == str(instructor.instructor_id)
    assert payload["verification_status"] == "pending_review"
    assert payload["version"] == 1
    assert payload["professional_info"] is None
    assert payload["payment_info"] is None
    assert payload["identification"] is None

    education = payload["education"]
    assert set(education) == {
        "institution_name",
        "degree_type",
        "field_of_study",
        "certificate_url",
    }
    assert education["institution_name"] == "University of London"
    assert education["degree_type"] == "bachelors"
    assert education["field_of_study"] == "Computer Science"

    object_key = education["certificate_url"].rsplit("/", 1)[-1]
    UUID(object_key)
    assert education["certificate_url"] == (
        f"{PUBLIC_URL}/{BUCKET}/{object_key}"
    )

    assert len(minio.uploads) == 1
    upload = minio.uploads[0]
    assert upload["bucket"] == BUCKET
    assert upload["object_key"] == object_key
    assert upload["data"] == CERTIFICATE_BYTES
    assert upload["length"] == len(CERTIFICATE_BYTES)
    assert upload["content_type"] == "image/jpeg"

    assert info.education == education
    assert session.added == []
    assert onboard.onboarding_step == 1
    assert onboard.onboarding_status is OnboardingStatus.IN_PROGRESS
    assert session.commits == 1


def test_create_education_accepts_png_certificate() -> None:
    instructor = make_instructor(password=None)
    detail = InstructorInfo(instructor_id=instructor.instructor_id)
    onboard = Onboard(instructor_id=instructor.instructor_id)
    session = FakeInstructorSession(
        instructor,
        detail=detail,
        onboard=onboard,
    )
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            EDUCATION_PATH,
            headers=education_headers(),
            data=education_data(degree_type="masters"),
            files=certificate_files("certificate.PNG"),
        )

    assert response.status_code == 201
    assert response.json()["education"]["degree_type"] == "masters"
    assert minio.uploads[0]["content_type"] == "image/png"
    assert session.commits == 1


def test_create_education_completes_onboarding_at_max_steps() -> None:
    instructor = make_instructor(password=None)
    detail = InstructorInfo(instructor_id=instructor.instructor_id)
    onboard = Onboard(
        instructor_id=instructor.instructor_id,
        onboarding_step=3,
    )
    session = FakeInstructorSession(
        instructor,
        detail=detail,
        onboard=onboard,
    )
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            EDUCATION_PATH,
            headers=education_headers(),
            data=education_data(),
            files=certificate_files(),
        )

    assert response.status_code == 201
    assert onboard.onboarding_step == 4
    assert onboard.onboarding_status is OnboardingStatus.COMPLETED
    assert onboard.is_onboarded is True
    assert session.commits == 1


def test_create_education_uses_configured_onboarding_max_steps() -> None:
    instructor = make_instructor(password=None)
    detail = InstructorInfo(instructor_id=instructor.instructor_id)
    onboard = Onboard(
        instructor_id=instructor.instructor_id,
        onboarding_step=1,
    )
    session = FakeInstructorSession(
        instructor,
        detail=detail,
        onboard=onboard,
    )
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(
        session,
        redis,
        minio_client=minio,
        onboarding_max_steps=2,
    ) as client:
        response = client.post(
            EDUCATION_PATH,
            headers=education_headers(),
            data=education_data(),
            files=certificate_files(),
        )

    assert response.status_code == 201
    assert onboard.onboarding_step == 2
    assert onboard.onboarding_status is OnboardingStatus.COMPLETED
    assert onboard.is_onboarded is True


def test_create_education_preserves_in_progress_onboarding_status() -> None:
    instructor = make_instructor(password=None)
    detail = InstructorInfo(instructor_id=instructor.instructor_id)
    onboard = Onboard(
        instructor_id=instructor.instructor_id,
        onboarding_step=2,
        onboarding_status=OnboardingStatus.IN_PROGRESS,
    )
    session = FakeInstructorSession(
        instructor,
        detail=detail,
        onboard=onboard,
    )
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            EDUCATION_PATH,
            headers=education_headers(),
            data=education_data(),
            files=certificate_files(),
        )

    assert response.status_code == 201
    assert onboard.onboarding_step == 3
    assert onboard.onboarding_status is OnboardingStatus.IN_PROGRESS


def test_create_education_rejects_existing_education() -> None:
    instructor = make_instructor(password=None)
    detail = InstructorInfo(
        instructor_id=instructor.instructor_id,
        education={
            "institution_name": "Existing University",
            "degree_type": "masters",
            "field_of_study": "Data Science",
            "certificate_url": f"{PUBLIC_URL}/{BUCKET}/existing",
        },
    )
    onboard = Onboard(instructor_id=instructor.instructor_id)
    session = FakeInstructorSession(
        instructor,
        detail=detail,
        onboard=onboard,
    )
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            EDUCATION_PATH,
            headers=education_headers(),
            data=education_data(),
            files=certificate_files(),
        )

    assert response.status_code == 403
    assert response.json() == {"detail": EDUCATION_ALREADY_EXISTS}
    assert minio.uploads == []
    assert session.added == []
    assert session.commits == 0
    assert onboard.onboarding_step == 0


def test_create_education_missing_instructor_returns_404() -> None:
    instructor = make_instructor(password=None)
    session = FakeInstructorSession(instructor)
    session.instructor = None
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            EDUCATION_PATH,
            headers=education_headers(),
            data=education_data(),
            files=certificate_files(),
        )

    assert response.status_code == 404
    assert response.json() == {"detail": INSTRUCTOR_NOT_FOUND}
    assert minio.uploads == []
    assert session.commits == 0


def test_create_education_missing_detail_returns_404() -> None:
    instructor = make_instructor(password=None)
    session = FakeInstructorSession(instructor, details=[])
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            EDUCATION_PATH,
            headers=education_headers(),
            data=education_data(),
            files=certificate_files(),
        )

    assert response.status_code == 404
    assert response.json() == {"detail": INSTRUCTOR_INFO_NOT_FOUND}
    assert minio.uploads == []
    assert session.commits == 0


def test_create_education_missing_onboard_cleans_up_certificate() -> None:
    instructor = make_instructor(password=None)
    detail = InstructorInfo(instructor_id=instructor.instructor_id)
    session = FakeInstructorSession(
        instructor,
        detail=detail,
        onboard=None,
    )
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            EDUCATION_PATH,
            headers=education_headers(),
            data=education_data(),
            files=certificate_files(),
        )

    assert response.status_code == 404
    assert response.json() == {"detail": ONBOARD_NOT_FOUND}
    assert len(minio.uploads) == 1
    object_key = minio.uploads[0]["object_key"]
    assert (BUCKET, object_key) in minio.deleted
    assert session.added == []
    assert session.commits == 0


def test_create_education_minio_failure_returns_503() -> None:
    instructor = make_instructor(password=None)
    detail = InstructorInfo(instructor_id=instructor.instructor_id)
    onboard = Onboard(instructor_id=instructor.instructor_id)
    session = FakeInstructorSession(
        instructor,
        detail=detail,
        onboard=onboard,
    )
    redis = FakeRedis()
    minio = FakeMinio()
    minio.upload_error = RuntimeError("minio unavailable")
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            EDUCATION_PATH,
            headers=education_headers(),
            data=education_data(),
            files=certificate_files(),
        )

    assert response.status_code == 503
    assert response.json() == {
        "detail": EDUCATION_CERTIFICATE_UNAVAILABLE,
    }
    assert session.added == []
    assert session.rollbacks == 1
    assert session.commits == 0
    assert onboard.onboarding_step == 0


def test_create_education_commit_failure_cleans_up_certificate() -> None:
    instructor = make_instructor(password=None)
    detail = InstructorInfo(instructor_id=instructor.instructor_id)
    onboard = Onboard(instructor_id=instructor.instructor_id)
    session = FakeInstructorSession(
        instructor,
        detail=detail,
        onboard=onboard,
    )
    session.commit_error = RuntimeError("database unavailable")
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            EDUCATION_PATH,
            headers=education_headers(),
            data=education_data(),
            files=certificate_files(),
        )

    assert response.status_code == 500
    assert session.rollbacks == 1
    assert len(minio.uploads) == 1
    object_key = minio.uploads[0]["object_key"]
    assert (BUCKET, object_key) in minio.deleted


def test_create_education_requires_authentication() -> None:
    instructor = make_instructor(password=None)
    session = FakeInstructorSession(instructor)
    redis = FakeRedis()
    minio = FakeMinio()

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            EDUCATION_PATH,
            data=education_data(),
            files=certificate_files(),
        )

    assert response.status_code == 401
    assert response.json() == {"detail": MISSING_AUTHORIZATION}
    assert minio.uploads == []


def test_create_education_rejects_incomplete_session() -> None:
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
            EDUCATION_PATH,
            headers=education_headers(),
            data=education_data(),
            files=certificate_files(),
        )

    assert response.status_code == 401
    assert response.json() == {"detail": INVALID_AUTH_SESSION}
    assert minio.uploads == []


def test_create_education_rejects_extra_form_fields() -> None:
    instructor = make_instructor(password=None)
    detail = InstructorInfo(instructor_id=instructor.instructor_id)
    onboard = Onboard(instructor_id=instructor.instructor_id)
    session = FakeInstructorSession(
        instructor,
        detail=detail,
        onboard=onboard,
    )
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            EDUCATION_PATH,
            headers=education_headers(),
            data=education_data(extra="field"),
            files=certificate_files(),
        )

    assert response.status_code == 422
    assert minio.uploads == []
    assert session.commits == 0


def test_create_education_requires_a_certificate() -> None:
    instructor = make_instructor(password=None)
    detail = InstructorInfo(instructor_id=instructor.instructor_id)
    onboard = Onboard(instructor_id=instructor.instructor_id)
    session = FakeInstructorSession(
        instructor,
        detail=detail,
        onboard=onboard,
    )
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            EDUCATION_PATH,
            headers=education_headers(),
            data=education_data(),
        )

    assert response.status_code == 422
    assert minio.uploads == []
    assert session.commits == 0


def test_create_education_rejects_invalid_extension() -> None:
    instructor = make_instructor(password=None)
    detail = InstructorInfo(instructor_id=instructor.instructor_id)
    onboard = Onboard(instructor_id=instructor.instructor_id)
    session = FakeInstructorSession(
        instructor,
        detail=detail,
        onboard=onboard,
    )
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            EDUCATION_PATH,
            headers=education_headers(),
            data=education_data(),
            files=certificate_files("certificate.pdf"),
        )

    assert response.status_code == 422
    assert minio.uploads == []
    assert session.commits == 0


def test_create_education_rejects_empty_certificate() -> None:
    instructor = make_instructor(password=None)
    detail = InstructorInfo(instructor_id=instructor.instructor_id)
    onboard = Onboard(instructor_id=instructor.instructor_id)
    session = FakeInstructorSession(
        instructor,
        detail=detail,
        onboard=onboard,
    )
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            EDUCATION_PATH,
            headers=education_headers(),
            data=education_data(),
            files=certificate_files(data=b""),
        )

    assert response.status_code == 422
    assert minio.uploads == []
    assert session.commits == 0


def test_create_education_rejects_file_at_five_megabytes() -> None:
    instructor = make_instructor(password=None)
    detail = InstructorInfo(instructor_id=instructor.instructor_id)
    onboard = Onboard(instructor_id=instructor.instructor_id)
    session = FakeInstructorSession(
        instructor,
        detail=detail,
        onboard=onboard,
    )
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            EDUCATION_PATH,
            headers=education_headers(),
            data=education_data(),
            files=certificate_files(
                data=b"x" * EDUCATION_CERTIFICATE_MAX_BYTES
            ),
        )

    assert response.status_code == 422
    assert minio.uploads == []
    assert session.commits == 0


def test_create_education_rejects_invalid_degree_type() -> None:
    instructor = make_instructor(password=None)
    detail = InstructorInfo(instructor_id=instructor.instructor_id)
    onboard = Onboard(instructor_id=instructor.instructor_id)
    session = FakeInstructorSession(
        instructor,
        detail=detail,
        onboard=onboard,
    )
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            EDUCATION_PATH,
            headers=education_headers(),
            data=education_data(degree_type="invalid"),
            files=certificate_files(),
        )

    assert response.status_code == 422
    assert minio.uploads == []
    assert session.commits == 0


def test_create_education_uses_latest_detail() -> None:
    instructor = make_instructor(password=None)
    latest = InstructorInfo(
        instructor_id=instructor.instructor_id,
        version=2,
    )
    older = InstructorInfo(
        id=uuid4(),
        instructor_id=instructor.instructor_id,
        version=1,
    )
    onboard = Onboard(instructor_id=instructor.instructor_id)
    session = FakeInstructorSession(
        instructor,
        details=[latest, older],
        onboard=onboard,
    )
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            EDUCATION_PATH,
            headers=education_headers(),
            data=education_data(),
            files=certificate_files(),
        )

    assert response.status_code == 201
    assert response.json()["id"] == str(latest.id)
    assert latest.education is not None
    assert older.education is None


def test_get_education_uses_status_priority() -> None:
    instructor = make_instructor(password=None)
    under_review = make_info(
        instructor.instructor_id,
        version=1,
        status=InstructorVerificationStatus.UNDER_REVIEW,
        education=education_payload(institution_name="Under Review"),
    )
    pending = make_info(
        instructor.instructor_id,
        version=7,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        education=education_payload(institution_name="Pending"),
    )
    verified = make_info(
        instructor.instructor_id,
        version=9,
        status=InstructorVerificationStatus.VERIFIED,
        education=education_payload(institution_name="Verified"),
    )
    session = FakeInstructorSession(
        instructor,
        details=[under_review, pending, verified],
    )
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.get(
            EDUCATION_PATH,
            headers=education_headers(),
        )

    assert response.status_code == 200
    assert response.json()["id"] == str(under_review.id)
    assert (
        response.json()["education"]["institution_name"]
        == "Under Review"
    )


def test_get_education_prefers_pending_and_latest_version() -> None:
    instructor = make_instructor(password=None)
    pending_old = make_info(
        instructor.instructor_id,
        version=3,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        education=education_payload(institution_name="Pending Old"),
    )
    pending_new = make_info(
        instructor.instructor_id,
        version=6,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        education=education_payload(institution_name="Pending New"),
    )
    verified = make_info(
        instructor.instructor_id,
        version=9,
        status=InstructorVerificationStatus.VERIFIED,
        education=education_payload(institution_name="Verified"),
    )
    session = FakeInstructorSession(
        instructor,
        details=[pending_old, pending_new, verified],
    )
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.get(
            EDUCATION_PATH,
            headers=education_headers(),
        )

    assert response.status_code == 200
    assert response.json()["id"] == str(pending_new.id)
    assert (
        response.json()["education"]["institution_name"]
        == "Pending New"
    )


def test_get_education_skips_infos_without_education() -> None:
    instructor = make_instructor(password=None)
    under_review = make_info(
        instructor.instructor_id,
        version=8,
        status=InstructorVerificationStatus.UNDER_REVIEW,
        education=None,
    )
    pending = make_info(
        instructor.instructor_id,
        version=6,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        education=education_payload(institution_name="Pending"),
    )
    verified = make_info(
        instructor.instructor_id,
        version=9,
        status=InstructorVerificationStatus.VERIFIED,
        education=education_payload(institution_name="Verified"),
    )
    session = FakeInstructorSession(
        instructor,
        details=[under_review, pending, verified],
    )
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.get(
            EDUCATION_PATH,
            headers=education_headers(),
        )

    assert response.status_code == 200
    assert response.json()["id"] == str(pending.id)


def test_get_education_missing_education_returns_404() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        status=InstructorVerificationStatus.VERIFIED,
        education=None,
    )
    session = FakeInstructorSession(instructor, details=[info])
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.get(
            EDUCATION_PATH,
            headers=education_headers(),
        )

    assert response.status_code == 404
    assert response.json() == {"detail": EDUCATION_NOT_FOUND}


def test_get_education_requires_authentication() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        education=education_payload(),
    )
    session = FakeInstructorSession(instructor, details=[info])
    redis = FakeRedis()

    with instructor_client(session, redis) as client:
        response = client.get(EDUCATION_PATH)

    assert response.status_code == 401
    assert response.json() == {"detail": MISSING_AUTHORIZATION}


def test_patch_education_under_review_returns_403() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        status=InstructorVerificationStatus.UNDER_REVIEW,
        education=education_payload(),
    )
    session = FakeInstructorSession(instructor, details=[info])
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.patch(
            EDUCATION_PATH,
            headers=education_headers(),
            data={"field_of_study": "Physics"},
        )

    assert response.status_code == 403
    assert response.json() == {"detail": EDUCATION_UNDER_REVIEW}
    assert minio.uploads == []
    assert session.added == []
    assert session.commits == 0


def test_patch_education_pending_updates_education() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        education=education_payload(),
    )
    session = FakeInstructorSession(instructor, details=[info])
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.patch(
            EDUCATION_PATH,
            headers=education_headers(),
            data={
                "institution_name": "Updated University",
                "degree_type": "doctorate",
                "field_of_study": "Physics",
            },
        )

    assert response.status_code == 200
    education = response.json()["education"]
    assert education == {
        "institution_name": "Updated University",
        "degree_type": "doctorate",
        "field_of_study": "Physics",
        "certificate_url": f"{PUBLIC_URL}/{BUCKET}/existing",
    }
    assert info.education == education
    assert session.added == []
    assert session.commits == 1


def test_patch_education_pending_without_education_returns_404() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        education=None,
    )
    session = FakeInstructorSession(instructor, details=[info])
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.patch(
            EDUCATION_PATH,
            headers=education_headers(),
            data={"institution_name": "Updated University"},
        )

    assert response.status_code == 404
    assert response.json() == {"detail": EDUCATION_NOT_FOUND}
    assert minio.uploads == []
    assert session.added == []
    assert session.commits == 0


def test_patch_education_pending_replaces_certificate() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        education=education_payload(),
    )
    session = FakeInstructorSession(instructor, details=[info])
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.patch(
            EDUCATION_PATH,
            headers=education_headers(),
            files=certificate_files("new.png"),
        )

    assert response.status_code == 200
    education = response.json()["education"]
    certificate_url = education["certificate_url"]
    assert certificate_url != f"{PUBLIC_URL}/{BUCKET}/existing"
    object_key = certificate_url.rsplit("/", 1)[-1]
    UUID(object_key)
    assert certificate_url == f"{PUBLIC_URL}/{BUCKET}/{object_key}"
    assert len(minio.uploads) == 1
    assert minio.uploads[0]["bucket"] == BUCKET
    assert minio.uploads[0]["object_key"] == object_key
    assert minio.uploads[0]["content_type"] == "image/png"
    assert minio.deleted == []
    assert education["institution_name"] == "Existing University"
    assert info.education["certificate_url"] == certificate_url
    assert session.commits == 1


def test_patch_education_verified_creates_new_info() -> None:
    instructor = make_instructor(password=None)
    latest = make_info(
        instructor.instructor_id,
        version=3,
        status=InstructorVerificationStatus.VERIFIED,
        education=education_payload(),
        professional_info={"first_name": "Ada"},
        payment_info={"bank": "Example Bank"},
        identification={"type": "passport"},
    )
    session = FakeInstructorSession(instructor, details=[latest])
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.patch(
            EDUCATION_PATH,
            headers=education_headers(),
            data={"field_of_study": "Physics"},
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
    assert new_info.professional_info == latest.professional_info
    assert new_info.payment_info == latest.payment_info
    assert new_info.identification == latest.identification
    assert new_info.education["institution_name"] == "Existing University"
    assert new_info.education["field_of_study"] == "Physics"
    assert response.json()["id"] == str(new_info.id)
    assert session.commits == 1


def test_patch_education_rejected_copies_verified_source() -> None:
    instructor = make_instructor(password=None)
    verified = make_info(
        instructor.instructor_id,
        version=4,
        status=InstructorVerificationStatus.VERIFIED,
        education=education_payload(
            institution_name="Verified University",
            field_of_study="Verified Field",
        ),
    )
    rejected = make_info(
        instructor.instructor_id,
        version=5,
        status=InstructorVerificationStatus.REJECTED,
        education=education_payload(
            institution_name="Rejected University",
            field_of_study="Rejected Field",
        ),
    )
    session = FakeInstructorSession(
        instructor,
        details=[verified, rejected],
    )
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.patch(
            EDUCATION_PATH,
            headers=education_headers(),
            data={"institution_name": "Updated University"},
        )

    assert response.status_code == 200
    new_info = next(
        item for item in session.added if isinstance(item, InstructorInfo)
    )
    assert new_info.version == 6
    assert (
        new_info.education["institution_name"] == "Updated University"
    )
    assert new_info.education["field_of_study"] == "Verified Field"
    assert session.commits == 1


def test_patch_education_rejected_falls_back_to_rejected() -> None:
    instructor = make_instructor(password=None)
    rejected = make_info(
        instructor.instructor_id,
        version=5,
        status=InstructorVerificationStatus.REJECTED,
        education=education_payload(
            institution_name="Rejected University",
            field_of_study="Rejected Field",
        ),
    )
    session = FakeInstructorSession(instructor, details=[rejected])
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.patch(
            EDUCATION_PATH,
            headers=education_headers(),
            data={"institution_name": "Updated University"},
        )

    assert response.status_code == 200
    new_info = next(
        item for item in session.added if isinstance(item, InstructorInfo)
    )
    assert new_info.version == 6
    assert (
        new_info.education["institution_name"] == "Updated University"
    )
    assert new_info.education["field_of_study"] == "Rejected Field"
    assert session.commits == 1


def test_patch_education_empty_form_returns_422() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        education=education_payload(),
    )
    session = FakeInstructorSession(instructor, details=[info])
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.patch(
            EDUCATION_PATH,
            headers=education_headers(),
        )

    assert response.status_code == 422
    assert session.added == []
    assert session.commits == 0


def test_patch_education_rejects_invalid_certificate_extension() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        education=education_payload(),
    )
    session = FakeInstructorSession(instructor, details=[info])
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.patch(
            EDUCATION_PATH,
            headers=education_headers(),
            files=certificate_files("certificate.pdf"),
        )

    assert response.status_code == 422
    assert minio.uploads == []
    assert session.commits == 0


def test_patch_education_minio_failure_returns_503() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        education=education_payload(),
    )
    session = FakeInstructorSession(instructor, details=[info])
    redis = FakeRedis()
    minio = FakeMinio()
    minio.upload_error = RuntimeError("minio unavailable")
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.patch(
            EDUCATION_PATH,
            headers=education_headers(),
            files=certificate_files(),
        )

    assert response.status_code == 503
    assert response.json() == {
        "detail": EDUCATION_CERTIFICATE_UNAVAILABLE,
    }
    assert session.rollbacks == 1
    assert session.commits == 0


def test_patch_education_commit_failure_cleans_up_certificate() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        education=education_payload(),
    )
    session = FakeInstructorSession(instructor, details=[info])
    session.commit_error = RuntimeError("database unavailable")
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.patch(
            EDUCATION_PATH,
            headers=education_headers(),
            files=certificate_files(),
        )

    assert response.status_code == 500
    assert session.rollbacks == 1
    assert len(minio.uploads) == 1
    object_key = minio.uploads[0]["object_key"]
    assert (BUCKET, object_key) in minio.deleted


def test_patch_education_requires_authentication() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        education=education_payload(),
    )
    session = FakeInstructorSession(instructor, details=[info])
    redis = FakeRedis()

    with instructor_client(session, redis) as client:
        response = client.patch(
            EDUCATION_PATH,
            data={"institution_name": "Updated University"},
        )

    assert response.status_code == 401
    assert response.json() == {"detail": MISSING_AUTHORIZATION}

