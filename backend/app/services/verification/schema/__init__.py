"""Request and response schemas for the verification service."""

from datetime import datetime
from enum import Enum
from typing import Any, Literal, Self
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from app.services.instructor.model import InstructorVerificationStatus


class VerificationSubmitResponse(BaseModel):
    """Response returned after a verification request is submitted."""

    message: str


class VerificationListStatus(str, Enum):
    """Statuses accepted by the admin verification list endpoint."""

    UNDER_REVIEW = "UNDER_REVIEW"
    VERIFIED = "VERIFIED"
    FAILED = "FAILED"

    def to_model_status(self) -> InstructorVerificationStatus:
        """Return the stored verification status for this filter."""

        if self is VerificationListStatus.VERIFIED:
            return InstructorVerificationStatus.VERIFIED
        if self is VerificationListStatus.FAILED:
            return InstructorVerificationStatus.REJECTED
        return InstructorVerificationStatus.UNDER_REVIEW


class InstructorReviewStatus(str, Enum):
    """Final statuses accepted by the admin review endpoint."""

    VERIFIED = "VERIFIED"
    FAILED = "FAILED"

    def to_model_status(self) -> InstructorVerificationStatus:
        """Return the stored verification status for this review."""

        if self is InstructorReviewStatus.VERIFIED:
            return InstructorVerificationStatus.VERIFIED
        return InstructorVerificationStatus.REJECTED


class InstructorReviewRequest(BaseModel):
    """Strict payload accepted when an admin reviews instructor info."""

    model_config = ConfigDict(extra="forbid")

    status: InstructorReviewStatus
    i_confirm: Literal["confirm"]
    reason_for_rejection: str | None = Field(
        default=None,
        max_length=2000,
    )

    @field_validator("reason_for_rejection")
    @classmethod
    def normalize_reason(cls, value: str | None) -> str | None:
        """Trim the rejection reason and treat blank values as absent."""

        if value is None:
            return None
        value = value.strip()
        return value or None

    @model_validator(mode="after")
    def validate_reason(self) -> Self:
        """Allow a rejection reason only when the review fails."""

        if (
            self.status is not InstructorReviewStatus.FAILED
            and self.reason_for_rejection is not None
        ):
            raise ValueError(
                "reason_for_rejection can only be set when status is FAILED"
            )
        return self


class VerificationListQuery(BaseModel):
    """Strict query parameters accepted by the admin verification list."""

    model_config = ConfigDict(extra="forbid")

    status: VerificationListStatus
    cursor: str | None = None


class AdminInstructorInfoResponse(BaseModel):
    """Full instructor info returned to the assigned admin."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    instructor_id: UUID
    assigned_to: UUID | None
    assign_date: datetime | None
    verification_status: InstructorVerificationStatus
    rejection_reason: str | None
    version: int
    professional_info: dict[str, Any] | None
    education: dict[str, Any] | None
    payment_info: dict[str, Any] | None
    identification: dict[str, Any] | None
    created_at: datetime
    updated_at: datetime


class VerificationListResponse(BaseModel):
    """Cursor-paginated admin verification list response."""

    items: list[AdminInstructorInfoResponse]
    next_cursor: str | None = None


__all__ = [
    "AdminInstructorInfoResponse",
    "InstructorReviewRequest",
    "InstructorReviewStatus",
    "VerificationListQuery",
    "VerificationListResponse",
    "VerificationListStatus",
    "VerificationSubmitResponse",
]
