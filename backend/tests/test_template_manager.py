"""Tests for the email template manager."""

from dataclasses import FrozenInstanceError, is_dataclass
from pathlib import Path

import pytest

from app.services.notification.template_manager import (
    TemplateManager,
    TemplateType,
    template,
    template_registery,
)


def test_template_registry_covers_supported_types() -> None:
    assert set(template_registery) == {
        TemplateType.OTP,
        TemplateType.EMAIL_VERIFICATION,
        TemplateType.FORGOT_PASSWORD,
        TemplateType.INSTRUCTOR_PROFILE_VERIFICATION_REQUEST,
        TemplateType.PROFILE_REVIEW_SUBMITTED,
        TemplateType.INSTRUCTOR_PROFILE_VERIFIED,
        TemplateType.INSTRUCTOR_PROFILE_REJECTED,
    }
    for config in template_registery.values():
        assert set(config) == {"template_dir", "template"}


def test_get_template_renders_forgot_password_link() -> None:
    manager = TemplateManager(
        "forgot_password",
        {"link": "https://example.com/forgot-password?token=abc"},
    )

    result = manager.get_template()

    assert result.version_number == 1
    assert result.template_path == (
        "templates/email/forgot_password/v1.html"
    )
    assert (
        '<a href="https://example.com/forgot-password?token=abc">'
        "Reset password</a>"
        in result.body
    )
    assert "<!DOCTYPE html>" in result.body


def test_get_template_renders_email_verification_link() -> None:
    manager = TemplateManager(
        "email_verification",
        {"link": "https://example.com/verify?token=abc"},
    )

    result = manager.get_template()

    assert is_dataclass(result)
    assert isinstance(result, template)
    assert result.version_number == 1
    assert result.template_path == (
        "templates/email/email_verification/v1.html"
    )
    assert (
        '<a href="https://example.com/verify?token=abc">Verify email</a>'
        in result.body
    )
    assert "<!DOCTYPE html>" in result.body


def test_get_template_accepts_enum_and_renders_otp() -> None:
    manager = TemplateManager(TemplateType.OTP, {"otp_code": "123456"})

    result = manager.get_template()

    assert result.version_number == 1
    assert result.template_path == "templates/email/otp/v1.html"
    assert "<strong>123456</strong>" in result.body


def test_get_template_renders_instructor_profile_verification_request() -> None:
    manager = TemplateManager(
        "instructor profile verification request",
        {
            "full_name": "Ada Lovelace",
            "link": "https://example.com/verify-profile/instructor-1",
        },
    )

    result = manager.get_template()

    assert result.version_number == 1
    assert result.template_path == (
        "templates/email/instructor_profile_verification_request/v1.html"
    )
    assert "Ada Lovelace submitted their profile" in result.body
    assert (
        '<a href="https://example.com/verify-profile/instructor-1">'
        "Review instructor profile</a>"
        in result.body
    )


def test_get_template_renders_profile_review_submitted() -> None:
    manager = TemplateManager(
        "profile_review_submitted",
        {
            "full_name": "Ada Lovelace",
            "submitted_at": "December 02, 2026",
        },
    )

    result = manager.get_template()

    assert result.version_number == 1
    assert result.template_path == (
        "templates/email/profile_review_submitted/v1.html"
    )
    assert "Thank you, Ada Lovelace" in result.body
    assert "48 to 72 days" in result.body
    assert "December 02, 2026" in result.body


def test_get_template_renders_instructor_profile_verified() -> None:
    manager = TemplateManager(
        "instructor_profile_verified",
        {"full_name": "Ada Lovelace"},
    )

    result = manager.get_template()

    assert result.version_number == 1
    assert result.template_path == (
        "templates/email/instructor_profile_verified/v1.html"
    )
    assert "Congratulations, Ada Lovelace" in result.body
    assert "verified and is now published" in result.body


def test_get_template_renders_instructor_profile_rejected() -> None:
    manager = TemplateManager(
        "instructor_profile_rejected",
        {
            "full_name": "Ada Lovelace",
            "reason_for_rejection": "Identification image was unreadable.",
        },
    )

    result = manager.get_template()

    assert result.version_number == 1
    assert result.template_path == (
        "templates/email/instructor_profile_rejected/v1.html"
    )
    assert "Hi Ada Lovelace" in result.body
    assert "has not been published" in result.body
    assert "Identification image was unreadable." in result.body


def test_template_build_returns_rendered_html() -> None:
    body = TemplateManager.template_build(
        "templates/email/email_verification/v1.html",
        {"link": "https://example.com/verify"},
    )

    assert 'href="https://example.com/verify"' in body
    assert "{{ link }}" not in body


def test_template_is_frozen() -> None:
    result = TemplateManager("otp", {"otp_code": "123456"}).get_template()

    with pytest.raises(FrozenInstanceError):
        result.body = "Changed"


def test_unknown_template_type_raises_value_error() -> None:
    with pytest.raises(ValueError):
        TemplateManager("unknown", {})


def test_missing_template_file_raises_file_not_found(tmp_path: Path) -> None:
    missing = tmp_path / "missing.html"

    with pytest.raises(FileNotFoundError):
        TemplateManager.template_build(missing, {})
