"""Tests for instructor identification storage and versioning."""

from uuid import UUID, uuid4

from app.middleware.auth import MISSING_AUTHORIZATION
from app.services.instructor.model import (
    Instructor,
    InstructorInfo,
    InstructorVerificationStatus,
    Onboard,
    OnboardingStatus,
)
from app.services.instructor.router.identification import (
    IDENTIFICATION_ALREADY_EXISTS,
    IDENTIFICATION_IMAGE_UNAVAILABLE,
    IDENTIFICATION_NOT_FOUND,
    IDENTIFICATION_UNDER_REVIEW,
    INSTRUCTOR_INFO_NOT_FOUND,
    ONBOARD_NOT_FOUND,
)
from app.services.instructor.schema import IDENTIFICATION_IMAGE_MAX_BYTES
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

IDENTIFICATION_PATH = "/instructor/api/v1/identification"
BUCKET = "identification"
PUBLIC_URL = "http://localhost:9000"
IMAGE_BYTES = b"identification-image"


def identification_headers() -> dict[str, str]:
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


def identification_data(
    identification_type: str = "NATIONAL_ID",
) -> dict[str, str]:
    """Build the text field of an identification multipart form."""

    return {"identification_type": identification_type}


def id_files(
    filename: str = "id.jpg",
    data: bytes = IMAGE_BYTES,
) -> dict[str, tuple[str, bytes, str]]:
    """Build the identification image multipart upload."""

    content_type = (
        "image/png" if filename.lower().endswith(".png") else "image/jpeg"
    )
    return {"id_image": (filename, data, content_type)}


def identification_payload(
    identification_type: str = "NATIONAL_ID",
    image_url: str | None = None,
) -> dict[str, str]:
    """Build an identification JSON payload."""

    return {
        "identification_type": identification_type,
        "id_image_url": image_url or f"{PUBLIC_URL}/{BUCKET}/existing",
    }


def make_info(
    instructor_id: UUID,
    *,
    version: int = 1,
    status: InstructorVerificationStatus = (
        InstructorVerificationStatus.PENDING_REVIEW
    ),
    identification: dict[str, str] | None = None,
    professional_info: dict[str, object] | None = None,
    education: dict[str, object] | None = None,
    payment_info: dict[str, object] | None = None,
) -> InstructorInfo:
    """Build an instructor info record for identification tests."""

    return InstructorInfo(
        instructor_id=instructor_id,
        version=version,
        verification_status=status,
        identification=identification,
        professional_info=professional_info,
        education=education,
        payment_info=payment_info,
    )


def test_create_identification_stores_json_and_returns_info() -> None:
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
            IDENTIFICATION_PATH,
            headers=identification_headers(),
            data=identification_data(),
            files=id_files(),
        )

    assert response.status_code == 201
    payload = response.json()
    assert payload["id"] == str(info.id)
    identification = payload["identification"]
    assert identification["identification_type"] == "NATIONAL_ID"
    image_url = identification["id_image_url"]
    object_key = image_url.rsplit("/", 1)[-1]
    UUID(object_key)
    assert image_url == f"{PUBLIC_URL}/{BUCKET}/{object_key}"

    assert len(minio.uploads) == 1
    upload = minio.uploads[0]
    assert upload["bucket"] == BUCKET
    assert upload["object_key"] == object_key
    assert upload["data"] == IMAGE_BYTES
    assert upload["content_type"] == "image/jpeg"

    assert info.identification == identification
    assert session.added == []
    assert onboard.onboarding_step == 1
    assert onboard.onboarding_status is OnboardingStatus.IN_PROGRESS
    assert session.commits == 1


def test_create_identification_accepts_png_and_passport() -> None:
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
            IDENTIFICATION_PATH,
            headers=identification_headers(),
            data=identification_data("INTERNATIONAL_PASSPORT"),
            files=id_files("passport.PNG"),
        )

    assert response.status_code == 201
    assert (
        response.json()["identification"]["identification_type"]
        == "INTERNATIONAL_PASSPORT"
    )
    assert minio.uploads[0]["content_type"] == "image/png"


def test_create_identification_rejects_existing_identification() -> None:
    instructor = make_instructor(password=None)
    info = InstructorInfo(
        instructor_id=instructor.instructor_id,
        identification=identification_payload(),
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
            IDENTIFICATION_PATH,
            headers=identification_headers(),
            data=identification_data(),
            files=id_files(),
        )

    assert response.status_code == 403
    assert response.json() == {
        "detail": IDENTIFICATION_ALREADY_EXISTS,
    }
    assert minio.uploads == []
    assert session.commits == 0
    assert onboard.onboarding_step == 0


def test_create_identification_completes_onboarding_at_max_steps() -> None:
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
            IDENTIFICATION_PATH,
            headers=identification_headers(),
            data=identification_data(),
            files=id_files(),
        )

    assert response.status_code == 201
    assert onboard.onboarding_step == 4
    assert onboard.onboarding_status is OnboardingStatus.COMPLETED
    assert onboard.is_onboarded is True


def test_create_identification_missing_onboard_cleans_up_image() -> None:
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
            IDENTIFICATION_PATH,
            headers=identification_headers(),
            data=identification_data(),
            files=id_files(),
        )

    assert response.status_code == 404
    assert response.json() == {"detail": ONBOARD_NOT_FOUND}
    assert len(minio.uploads) == 1
    object_key = minio.uploads[0]["object_key"]
    assert (BUCKET, object_key) in minio.deleted
    assert info.identification is None
    assert session.commits == 0


def test_create_identification_minio_failure_returns_503() -> None:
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
            IDENTIFICATION_PATH,
            headers=identification_headers(),
            data=identification_data(),
            files=id_files(),
        )

    assert response.status_code == 503
    assert response.json() == {
        "detail": IDENTIFICATION_IMAGE_UNAVAILABLE,
    }
    assert session.rollbacks == 1
    assert session.commits == 0


def test_create_identification_commit_failure_cleans_up_image() -> None:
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
            IDENTIFICATION_PATH,
            headers=identification_headers(),
            data=identification_data(),
            files=id_files(),
        )

    assert response.status_code == 500
    assert session.rollbacks == 1
    assert len(minio.uploads) == 1
    object_key = minio.uploads[0]["object_key"]
    assert (BUCKET, object_key) in minio.deleted


def test_create_identification_missing_info_returns_404() -> None:
    instructor = make_instructor(password=None)
    session = FakeInstructorSession(instructor, details=[])
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            IDENTIFICATION_PATH,
            headers=identification_headers(),
            data=identification_data(),
            files=id_files(),
        )

    assert response.status_code == 404
    assert response.json() == {"detail": INSTRUCTOR_INFO_NOT_FOUND}
    assert minio.uploads == []


def test_create_identification_missing_instructor_returns_404() -> None:
    instructor = make_instructor(password=None)
    session = FakeInstructorSession(instructor)
    session.instructor = None
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            IDENTIFICATION_PATH,
            headers=identification_headers(),
            data=identification_data(),
            files=id_files(),
        )

    assert response.status_code == 404
    assert response.json() == {"detail": INSTRUCTOR_NOT_FOUND}
    assert minio.uploads == []


def test_create_identification_rejects_invalid_type() -> None:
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
            IDENTIFICATION_PATH,
            headers=identification_headers(),
            data=identification_data("PASSPORT"),
            files=id_files(),
        )

    assert response.status_code == 422
    assert minio.uploads == []
    assert session.commits == 0


def test_create_identification_rejects_extra_form_fields() -> None:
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
            IDENTIFICATION_PATH,
            headers=identification_headers(),
            data={**identification_data(), "extra": "field"},
            files=id_files(),
        )

    assert response.status_code == 422
    assert minio.uploads == []
    assert session.commits == 0


def test_create_identification_requires_a_file() -> None:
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
            IDENTIFICATION_PATH,
            headers=identification_headers(),
            data=identification_data(),
        )

    assert response.status_code == 422
    assert minio.uploads == []
    assert session.commits == 0


def test_create_identification_rejects_invalid_extension() -> None:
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
            IDENTIFICATION_PATH,
            headers=identification_headers(),
            data=identification_data(),
            files=id_files("id.pdf"),
        )

    assert response.status_code == 422
    assert minio.uploads == []
    assert session.commits == 0


def test_create_identification_rejects_empty_file() -> None:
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
            IDENTIFICATION_PATH,
            headers=identification_headers(),
            data=identification_data(),
            files=id_files(data=b""),
        )

    assert response.status_code == 422
    assert minio.uploads == []
    assert session.commits == 0


def test_create_identification_accepts_exactly_five_megabytes() -> None:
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
            IDENTIFICATION_PATH,
            headers=identification_headers(),
            data=identification_data(),
            files=id_files(
                data=b"x" * IDENTIFICATION_IMAGE_MAX_BYTES
            ),
        )

    assert response.status_code == 201
    assert len(minio.uploads) == 1


def test_create_identification_rejects_over_five_megabytes() -> None:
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
            IDENTIFICATION_PATH,
            headers=identification_headers(),
            data=identification_data(),
            files=id_files(
                data=b"x" * (IDENTIFICATION_IMAGE_MAX_BYTES + 1)
            ),
        )

    assert response.status_code == 422
    assert minio.uploads == []
    assert session.commits == 0


def test_create_identification_requires_authentication() -> None:
    instructor = make_instructor(password=None)
    session = FakeInstructorSession(instructor)
    redis = FakeRedis()
    minio = FakeMinio()

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.post(
            IDENTIFICATION_PATH,
            data=identification_data(),
            files=id_files(),
        )

    assert response.status_code == 401
    assert response.json() == {"detail": MISSING_AUTHORIZATION}
    assert minio.uploads == []


def test_create_identification_rejects_incomplete_session() -> None:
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
            IDENTIFICATION_PATH,
            headers=identification_headers(),
            data=identification_data(),
            files=id_files(),
        )

    assert response.status_code == 401
    assert response.json() == {"detail": INVALID_AUTH_SESSION}
    assert minio.uploads == []


def test_get_identification_uses_status_priority() -> None:
    instructor = make_instructor(password=None)
    under_review = make_info(
        instructor.instructor_id,
        version=1,
        status=InstructorVerificationStatus.UNDER_REVIEW,
        identification=identification_payload("NATIONAL_ID"),
    )
    pending = make_info(
        instructor.instructor_id,
        version=7,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        identification=identification_payload("DRIVERS_LICENCE"),
    )
    verified = make_info(
        instructor.instructor_id,
        version=9,
        status=InstructorVerificationStatus.VERIFIED,
        identification=identification_payload(
            "INTERNATIONAL_PASSPORT"
        ),
    )
    session = FakeInstructorSession(
        instructor,
        details=[under_review, pending, verified],
    )
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.get(
            IDENTIFICATION_PATH,
            headers=identification_headers(),
        )

    assert response.status_code == 200
    assert response.json()["id"] == str(under_review.id)
    assert (
        response.json()["identification"]["identification_type"]
        == "NATIONAL_ID"
    )


def test_get_identification_prefers_pending_and_latest_version() -> None:
    instructor = make_instructor(password=None)
    pending_old = make_info(
        instructor.instructor_id,
        version=3,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        identification=identification_payload("NATIONAL_ID"),
    )
    pending_new = make_info(
        instructor.instructor_id,
        version=6,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        identification=identification_payload("DRIVERS_LICENCE"),
    )
    verified = make_info(
        instructor.instructor_id,
        version=9,
        status=InstructorVerificationStatus.VERIFIED,
        identification=identification_payload(
            "INTERNATIONAL_PASSPORT"
        ),
    )
    session = FakeInstructorSession(
        instructor,
        details=[pending_old, pending_new, verified],
    )
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.get(
            IDENTIFICATION_PATH,
            headers=identification_headers(),
        )

    assert response.status_code == 200
    assert response.json()["id"] == str(pending_new.id)
    assert (
        response.json()["identification"]["identification_type"]
        == "DRIVERS_LICENCE"
    )


def test_get_identification_skips_infos_without_identification() -> None:
    instructor = make_instructor(password=None)
    under_review = make_info(
        instructor.instructor_id,
        version=8,
        status=InstructorVerificationStatus.UNDER_REVIEW,
        identification=None,
    )
    pending = make_info(
        instructor.instructor_id,
        version=6,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        identification=identification_payload("NATIONAL_ID"),
    )
    session = FakeInstructorSession(
        instructor,
        details=[under_review, pending],
    )
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.get(
            IDENTIFICATION_PATH,
            headers=identification_headers(),
        )

    assert response.status_code == 200
    assert response.json()["id"] == str(pending.id)


def test_get_identification_missing_returns_404() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        status=InstructorVerificationStatus.VERIFIED,
        identification=None,
    )
    session = FakeInstructorSession(instructor, details=[info])
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.get(
            IDENTIFICATION_PATH,
            headers=identification_headers(),
        )

    assert response.status_code == 404
    assert response.json() == {"detail": IDENTIFICATION_NOT_FOUND}


def test_get_identification_requires_authentication() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        identification=identification_payload(),
    )
    session = FakeInstructorSession(instructor, details=[info])
    redis = FakeRedis()

    with instructor_client(session, redis) as client:
        response = client.get(IDENTIFICATION_PATH)

    assert response.status_code == 401
    assert response.json() == {"detail": MISSING_AUTHORIZATION}


def test_update_identification_under_review_returns_403() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        status=InstructorVerificationStatus.UNDER_REVIEW,
        identification=identification_payload(),
    )
    session = FakeInstructorSession(instructor, details=[info])
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.patch(
            IDENTIFICATION_PATH,
            headers=identification_headers(),
            data=identification_data("DRIVERS_LICENCE"),
            files=id_files(),
        )

    assert response.status_code == 403
    assert response.json() == {"detail": IDENTIFICATION_UNDER_REVIEW}
    assert minio.uploads == []
    assert session.added == []
    assert session.commits == 0


def test_update_identification_pending_replaces_image() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        identification=identification_payload("NATIONAL_ID"),
    )
    old_url = info.identification["id_image_url"]
    session = FakeInstructorSession(instructor, details=[info])
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.patch(
            IDENTIFICATION_PATH,
            headers=identification_headers(),
            data=identification_data("DRIVERS_LICENCE"),
            files=id_files("new.png"),
        )

    assert response.status_code == 200
    identification = response.json()["identification"]
    assert identification["identification_type"] == "DRIVERS_LICENCE"
    image_url = identification["id_image_url"]
    assert image_url != old_url
    object_key = image_url.rsplit("/", 1)[-1]
    UUID(object_key)
    assert image_url == f"{PUBLIC_URL}/{BUCKET}/{object_key}"
    assert len(minio.uploads) == 1
    assert minio.uploads[0]["bucket"] == BUCKET
    assert minio.uploads[0]["content_type"] == "image/png"
    assert minio.deleted == []
    assert info.identification == identification
    assert session.added == []
    assert session.commits == 1


def test_update_identification_pending_without_identification_creates_it() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        identification=None,
    )
    session = FakeInstructorSession(instructor, details=[info])
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.patch(
            IDENTIFICATION_PATH,
            headers=identification_headers(),
            data=identification_data(),
            files=id_files(),
        )

    assert response.status_code == 200
    assert info.identification is not None
    assert (
        info.identification["identification_type"] == "NATIONAL_ID"
    )
    assert session.added == []
    assert session.commits == 1


def test_update_identification_verified_creates_new_info() -> None:
    instructor = make_instructor(password=None)
    latest = make_info(
        instructor.instructor_id,
        version=3,
        status=InstructorVerificationStatus.VERIFIED,
        identification=identification_payload("NATIONAL_ID"),
        professional_info={"first_name": "Ada"},
        education={"institution_name": "University"},
        payment_info={"bank": "Example Bank"},
    )
    session = FakeInstructorSession(instructor, details=[latest])
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.patch(
            IDENTIFICATION_PATH,
            headers=identification_headers(),
            data=identification_data("INTERNATIONAL_PASSPORT"),
            files=id_files("new.jpg"),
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
    assert (
        new_info.identification["identification_type"]
        == "INTERNATIONAL_PASSPORT"
    )
    assert new_info.professional_info == latest.professional_info
    assert new_info.education == latest.education
    assert new_info.payment_info == latest.payment_info
    assert response.json()["id"] == str(new_info.id)
    assert session.commits == 1


def test_update_identification_rejected_copies_verified_source() -> None:
    instructor = make_instructor(password=None)
    verified = make_info(
        instructor.instructor_id,
        version=4,
        status=InstructorVerificationStatus.VERIFIED,
        identification=identification_payload(
            "NATIONAL_ID",
            f"{PUBLIC_URL}/{BUCKET}/verified",
        ),
        education={"institution_name": "Verified University"},
        professional_info={"first_name": "Verified"},
        payment_info={"bank": "Verified Bank"},
    )
    rejected = make_info(
        instructor.instructor_id,
        version=5,
        status=InstructorVerificationStatus.REJECTED,
        identification=identification_payload(
            "DRIVERS_LICENCE",
            f"{PUBLIC_URL}/{BUCKET}/rejected",
        ),
        education={"institution_name": "Rejected University"},
        professional_info={"first_name": "Rejected"},
        payment_info={"bank": "Rejected Bank"},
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
            IDENTIFICATION_PATH,
            headers=identification_headers(),
            data=identification_data("INTERNATIONAL_PASSPORT"),
            files=id_files("new.jpg"),
        )

    assert response.status_code == 200
    new_info = next(
        item for item in session.added if isinstance(item, InstructorInfo)
    )
    assert new_info.version == 6
    assert new_info.education == verified.education
    assert new_info.professional_info == verified.professional_info
    assert new_info.payment_info == verified.payment_info
    assert (
        new_info.identification["identification_type"]
        == "INTERNATIONAL_PASSPORT"
    )
    assert session.commits == 1


def test_update_identification_rejected_falls_back_to_rejected() -> None:
    instructor = make_instructor(password=None)
    rejected = make_info(
        instructor.instructor_id,
        version=5,
        status=InstructorVerificationStatus.REJECTED,
        identification=identification_payload(
            "DRIVERS_LICENCE",
            f"{PUBLIC_URL}/{BUCKET}/rejected",
        ),
        education={"institution_name": "Rejected University"},
    )
    session = FakeInstructorSession(instructor, details=[rejected])
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.patch(
            IDENTIFICATION_PATH,
            headers=identification_headers(),
            data=identification_data("NATIONAL_ID"),
            files=id_files(),
        )

    assert response.status_code == 200
    new_info = next(
        item for item in session.added if isinstance(item, InstructorInfo)
    )
    assert new_info.version == 6
    assert new_info.education == rejected.education
    assert (
        new_info.identification["identification_type"] == "NATIONAL_ID"
    )
    assert session.commits == 1


def test_update_identification_requires_both_fields() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        identification=identification_payload(),
    )
    session = FakeInstructorSession(instructor, details=[info])
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.patch(
            IDENTIFICATION_PATH,
            headers=identification_headers(),
            data=identification_data(),
        )

    assert response.status_code == 422
    assert minio.uploads == []
    assert session.commits == 0


def test_update_identification_rejects_invalid_certificate_extension() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        identification=identification_payload(),
    )
    session = FakeInstructorSession(instructor, details=[info])
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.patch(
            IDENTIFICATION_PATH,
            headers=identification_headers(),
            data=identification_data(),
            files=id_files("id.pdf"),
        )

    assert response.status_code == 422
    assert minio.uploads == []
    assert session.commits == 0


def test_update_identification_minio_failure_returns_503() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        identification=identification_payload(),
    )
    session = FakeInstructorSession(instructor, details=[info])
    redis = FakeRedis()
    minio = FakeMinio()
    minio.upload_error = RuntimeError("minio unavailable")
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.patch(
            IDENTIFICATION_PATH,
            headers=identification_headers(),
            data=identification_data(),
            files=id_files(),
        )

    assert response.status_code == 503
    assert response.json() == {
        "detail": IDENTIFICATION_IMAGE_UNAVAILABLE,
    }
    assert session.rollbacks == 1
    assert session.commits == 0


def test_update_identification_commit_failure_cleans_up_image() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        identification=identification_payload(),
    )
    session = FakeInstructorSession(instructor, details=[info])
    session.commit_error = RuntimeError("database unavailable")
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.patch(
            IDENTIFICATION_PATH,
            headers=identification_headers(),
            data=identification_data(),
            files=id_files(),
        )

    assert response.status_code == 500
    assert session.rollbacks == 1
    assert len(minio.uploads) == 1
    object_key = minio.uploads[0]["object_key"]
    assert (BUCKET, object_key) in minio.deleted


def test_update_identification_missing_info_returns_404() -> None:
    instructor = make_instructor(password=None)
    session = FakeInstructorSession(instructor, details=[])
    redis = FakeRedis()
    minio = FakeMinio()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis, minio_client=minio) as client:
        response = client.patch(
            IDENTIFICATION_PATH,
            headers=identification_headers(),
            data=identification_data(),
            files=id_files(),
        )

    assert response.status_code == 404
    assert response.json() == {"detail": INSTRUCTOR_INFO_NOT_FOUND}
    assert minio.uploads == []


def test_update_identification_requires_authentication() -> None:
    instructor = make_instructor(password=None)
    info = make_info(
        instructor.instructor_id,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        identification=identification_payload(),
    )
    session = FakeInstructorSession(instructor, details=[info])
    redis = FakeRedis()

    with instructor_client(session, redis) as client:
        response = client.patch(
            IDENTIFICATION_PATH,
            data=identification_data(),
            files=id_files(),
        )

    assert response.status_code == 401
    assert response.json() == {"detail": MISSING_AUTHORIZATION}


def test_identification_latest_info_selection() -> None:
    instructor = make_instructor(password=None)
    older = make_info(
        instructor.instructor_id,
        version=1,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        identification=identification_payload("NATIONAL_ID"),
    )
    latest = make_info(
        instructor.instructor_id,
        version=2,
        status=InstructorVerificationStatus.PENDING_REVIEW,
        identification=identification_payload("DRIVERS_LICENCE"),
    )
    session = FakeInstructorSession(
        instructor,
        details=[older, latest],
    )
    redis = FakeRedis()
    seed_instructor_session(redis, instructor)

    with instructor_client(session, redis) as client:
        response = client.get(
            IDENTIFICATION_PATH,
            headers=identification_headers(),
        )

    assert response.status_code == 200
    assert response.json()["id"] == str(latest.id)
    assert isinstance(uuid4(), UUID)
