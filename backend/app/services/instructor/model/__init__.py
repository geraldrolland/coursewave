"""Database models for the instructor service."""

from app.services.instructor.model.instructor import AuthMethod, Instructor
from app.services.instructor.model.instructor_info import (
    DegreeType,
    InstructorInfo,
    InstructorVerificationStatus,
)
from app.services.instructor.model.onboard import Onboard, OnboardingStatus
from app.services.instructor.model.payment_info import PaymentInfo

__all__ = [
    "AuthMethod",
    "DegreeType",
    "Instructor",
    "InstructorInfo",
    "InstructorVerificationStatus",
    "Onboard",
    "OnboardingStatus",
    "PaymentInfo",
]
