"""Tests for the instructor database models."""

from uuid import UUID

from sqlalchemy import JSON

from app.services.instructor.model import (
    AuthMethod,
    Instructor,
    InstructorInfo,
    InstructorVerificationStatus,
    Onboard,
    OnboardingStatus,
    PaymentInfo,
)


def test_instructor_defaults_and_constraints() -> None:
    instructor = Instructor(
        email="ada@example.com",
        password_hash="hashed-password",
    )
    table = Instructor.__table__

    assert isinstance(instructor.instructor_id, UUID)
    assert instructor.is_email_verified is False
    assert instructor.is_2fa_enabled is False
    assert instructor.auth_method is AuthMethod.EMAIL
    assert instructor.role == "instructor"
    assert instructor.profile_pic_url is None
    assert instructor.cover_image_url is None
    assert not hasattr(instructor, "profile")
    assert table.c.role.nullable is False
    assert table.c.email.nullable is False
    assert table.c.email.unique is True
    assert table.c.password_hash.nullable is True
    assert table.c.profile_pic_url.nullable is True
    assert table.c.profile_pic_url.type.length == 2048
    assert table.c.cover_image_url.nullable is True
    assert table.c.cover_image_url.type.length == 2048
    assert "profile" not in table.c
    assert table.c.auth_method.nullable is False
    assert table.c.auth_method.type.name == "instructor_auth_method"


def make_onboard(instructor_id: UUID) -> Onboard:
    """Build an onboarding record with its default fields."""

    return Onboard(instructor_id=instructor_id)


def make_instructor_info(
    instructor_id: UUID,
) -> InstructorInfo:
    """Build an instructor info record with its default fields."""

    return InstructorInfo(instructor_id=instructor_id)


def make_payment_info(instructor_id: UUID) -> PaymentInfo:
    """Build payment information with all required fields."""

    return PaymentInfo(
        instructor_id=instructor_id,
        full_name="Ada Lovelace",
        account_number="0123456789",
        bank="Example Bank",
    )


def test_onboard_defaults_and_constraints() -> None:
    instructor = Instructor(email="ada@example.com")
    onboard = make_onboard(instructor.instructor_id)
    table = Onboard.__table__

    assert isinstance(onboard.id, UUID)
    assert onboard.is_onboarded is False
    assert onboard.onboarding_status is OnboardingStatus.NOT_STARTED
    assert onboard.onboarding_step == 0
    assert onboard.onboarding_started_at is None
    assert onboard.onboarding_completed_at is None
    assert OnboardingStatus.NOT_STARTED.value == "not_started"
    assert OnboardingStatus.IN_PROGRESS.value == "in_progress"
    assert OnboardingStatus.COMPLETED.value == "completed"

    assert table.c.id.primary_key is True
    assert table.c.instructor_id.unique is True
    assert table.c.instructor_id.nullable is False
    assert table.c.instructor_id.index is True
    assert table.c.is_onboarded.nullable is False
    assert table.c.onboarding_status.nullable is False
    assert table.c.onboarding_status.type.name == "onboarding_status"
    assert table.c.onboarding_step.nullable is False
    assert table.c.onboarding_started_at.nullable is True
    assert table.c.onboarding_completed_at.nullable is True
    assert not hasattr(Instructor, "onboard")

    foreign_key = next(iter(table.c.instructor_id.foreign_keys))
    assert foreign_key.target_fullname == "instructor.instructor_id"


def test_instructor_info_defaults_and_constraints() -> None:
    instructor = Instructor(email="ada@example.com")
    detail = make_instructor_info(instructor.instructor_id)
    table = InstructorInfo.__table__

    assert InstructorInfo.__tablename__ == "instructor_info"
    assert isinstance(detail.id, UUID)
    assert detail.version == 1
    assert detail.professional_info is None
    assert detail.education is None
    assert detail.payment_info is None
    assert detail.identification is None
    assert (
        detail.verification_status
        is InstructorVerificationStatus.PENDING_REVIEW
    )
    assert (
        InstructorVerificationStatus.PENDING_REVIEW.value
        == "pending_review"
    )
    assert (
        InstructorVerificationStatus.UNDER_REVIEW.value
        == "under_review"
    )
    assert InstructorVerificationStatus.REJECTED.value == "rejected"
    assert InstructorVerificationStatus.VERIFIED.value == "verified"

    assert table.c.id.primary_key is True
    assert table.c.instructor_id.unique is not True
    assert table.c.instructor_id.nullable is False
    assert table.c.instructor_id.index is True
    assert table.c.verification_status.nullable is False
    assert (
        table.c.verification_status.type.name
        == "instructor_info_verification_status"
    )
    assert table.c.version.nullable is False

    for column_name in (
        "professional_info",
        "education",
        "payment_info",
        "identification",
    ):
        assert isinstance(table.c[column_name].type, JSON)
        assert table.c[column_name].nullable is True

    for column_name in ("created_at", "updated_at"):
        assert table.c[column_name].nullable is False

    foreign_key = next(iter(table.c.instructor_id.foreign_keys))
    assert foreign_key.target_fullname == "instructor.instructor_id"


def test_payment_info_defaults_and_constraints() -> None:
    instructor = Instructor(email="ada@example.com")
    payment_info = make_payment_info(instructor.instructor_id)
    table = PaymentInfo.__table__

    assert isinstance(payment_info.payment_info_id, UUID)
    assert payment_info.version_num == 1
    assert table.c.payment_info_id.primary_key is True
    assert table.c.instructor_id.unique is True
    assert table.c.instructor_id.nullable is False
    assert table.c.version_num.nullable is False
    for column_name in ("full_name", "account_number", "bank", "version_num"):
        assert table.c[column_name].nullable is False

    foreign_key = next(iter(table.c.instructor_id.foreign_keys))
    assert foreign_key.target_fullname == "instructor.instructor_id"
