"""Instructor info database model."""

from datetime import datetime
from enum import Enum
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    Column,
    DateTime,
    JSON,
    Enum as SAEnum,
    Text,
    func,
)
from sqlmodel import Field, SQLModel

from app.base_utils import utc_now


class DegreeType(str, Enum):
    """Supported education degree types."""

    HIGH_SCHOOL = "high_school"
    DIPLOMA = "diploma"
    ASSOCIATE = "associate"
    BACHELORS = "bachelors"
    POSTGRADUATE_DIPLOMA = "postgraduate_diploma"
    MASTERS = "masters"
    DOCTORATE = "doctorate"
    PROFESSIONAL_CERTIFICATION = "professional_certification"
    OTHER = "other"


class InstructorVerificationStatus(str, Enum):
    """Supported instructor info verification states."""

    PENDING_REVIEW = "pending_review"
    UNDER_REVIEW = "under_review"
    REJECTED = "rejected"
    VERIFIED = "verified"


def _enum_values(enum_cls: type[Enum]) -> list[str]:
    """Return the stored values for a database enum."""

    return [str(member.value) for member in enum_cls]


class InstructorInfo(SQLModel, table=True):
    """Verification and version details for an instructor."""

    __tablename__ = "instructor_info"

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    instructor_id: UUID = Field(
        foreign_key="instructor.instructor_id",
        index=True,
    )
    assigned_to: UUID | None = Field(
        default=None,
        foreign_key="admin.admin_id",
        index=True,
    )
    assign_date: datetime | None = Field(
        default=None,
        sa_column=Column(
            DateTime(timezone=True),
            nullable=True,
            index=True,
        ),
    )
    verification_status: InstructorVerificationStatus = Field(
        default=InstructorVerificationStatus.PENDING_REVIEW,
        sa_column=Column(
            SAEnum(
                InstructorVerificationStatus,
                name="instructor_info_verification_status",
                values_callable=_enum_values,
            ),
            nullable=False,
            default=InstructorVerificationStatus.PENDING_REVIEW,
        ),
    )
    rejection_reason: str | None = Field(
        default=None,
        sa_column=Column(Text, nullable=True),
    )
    version: int = Field(default=1)
    professional_info: dict[str, Any] | None = Field(
        default=None,
        sa_column=Column(JSON, nullable=True),
    )
    education: dict[str, Any] | None = Field(
        default=None,
        sa_column=Column(JSON, nullable=True),
    )
    payment_info: dict[str, Any] | None = Field(
        default=None,
        sa_column=Column(JSON, nullable=True),
    )
    identification: dict[str, Any] | None = Field(
        default=None,
        sa_column=Column(JSON, nullable=True),
    )
    created_at: datetime = Field(
        default_factory=utc_now,
        sa_column=Column(
            DateTime(timezone=True),
            nullable=False,
            server_default=func.now(),
        ),
    )
    updated_at: datetime = Field(
        default_factory=utc_now,
        sa_column=Column(
            DateTime(timezone=True),
            nullable=False,
            server_default=func.now(),
            onupdate=func.now(),
        ),
    )


__all__ = [
    "DegreeType",
    "InstructorInfo",
    "InstructorVerificationStatus",
]
