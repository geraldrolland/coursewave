"""Email template registration and rendering."""

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

BACKEND_ROOT = Path(__file__).resolve().parents[4]


class TemplateType(str, Enum):
    """Supported email template types."""

    OTP = "otp"
    EMAIL_VERIFICATION = "email_verification"
    FORGOT_PASSWORD = "forgot_password"
    INSTRUCTOR_PROFILE_VERIFICATION_REQUEST = (
        "instructor profile verification request"
    )
    PROFILE_REVIEW_SUBMITTED = "profile_review_submitted"
    INSTRUCTOR_PROFILE_VERIFIED = "instructor_profile_verified"
    INSTRUCTOR_PROFILE_REJECTED = "instructor_profile_rejected"


@dataclass(frozen=True)
class template:
    """A rendered email template."""

    body: str
    version_number: int
    template_path: str


template_registery: dict[TemplateType, dict[str, str]] = {
    TemplateType.OTP: {
        "template_dir": "templates/email/otp",
        "template": "v1.html",
    },
    TemplateType.EMAIL_VERIFICATION: {
        "template_dir": "templates/email/email_verification",
        "template": "v1.html",
    },
    TemplateType.FORGOT_PASSWORD: {
        "template_dir": "templates/email/forgot_password",
        "template": "v1.html",
    },
    TemplateType.INSTRUCTOR_PROFILE_VERIFICATION_REQUEST: {
        "template_dir": (
            "templates/email/instructor_profile_verification_request"
        ),
        "template": "v1.html",
    },
    TemplateType.PROFILE_REVIEW_SUBMITTED: {
        "template_dir": "templates/email/profile_review_submitted",
        "template": "v1.html",
    },
    TemplateType.INSTRUCTOR_PROFILE_VERIFIED: {
        "template_dir": "templates/email/instructor_profile_verified",
        "template": "v1.html",
    },
    TemplateType.INSTRUCTOR_PROFILE_REJECTED: {
        "template_dir": "templates/email/instructor_profile_rejected",
        "template": "v1.html",
    },
}


class TemplateManager:
    """Render a registered email template with the supplied content."""

    def __init__(
        self,
        type: str | TemplateType,
        content: dict[str, Any],
    ) -> None:
        self.type = TemplateType(type)
        self.content = content

    @staticmethod
    def template_build(
        template_path: str | Path,
        content: dict[str, Any],
    ) -> str:
        """Render one template file and return its HTML body."""

        path = Path(template_path)
        if not path.is_absolute():
            path = BACKEND_ROOT / path

        if not path.is_file():
            raise FileNotFoundError(f"Template not found: {template_path}")

        environment = Environment(
            loader=FileSystemLoader(str(path.parent)),
            autoescape=select_autoescape(["html", "xml"]),
        )
        rendered = environment.get_template(path.name).render(**content)
        return rendered

    def get_template(self) -> template:
        """Return the rendered HTML and metadata for this template type."""

        config = template_registery[self.type]
        template_path = Path(config["template_dir"]) / config["template"]
        body = self.template_build(template_path, self.content)
        version_number = int(template_path.stem.removeprefix("v"))
        return template(
            body=body,
            version_number=version_number,
            template_path=template_path.as_posix(),
        )


__all__ = [
    "TemplateManager",
    "TemplateType",
    "template",
    "template_registery",
]
