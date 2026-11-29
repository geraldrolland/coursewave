"""Instructor router package."""

from app.services.instructor.router.education import (
    router as education_router,
)
from app.services.instructor.router.identification import (
    router as identification_router,
)
from app.services.instructor.router.instructor import router
from app.services.instructor.router.payment_info import (
    router as payment_info_router,
)
from app.services.instructor.router.professional_info import (
    router as professional_info_router,
)

__all__ = [
    "education_router",
    "identification_router",
    "payment_info_router",
    "professional_info_router",
    "router",
]
