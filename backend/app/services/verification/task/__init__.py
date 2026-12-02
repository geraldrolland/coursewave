"""Celery tasks for the verification service."""

from app.services.verification.task.verification_distributor import (
    verification_distributor,
)

__all__ = ["verification_distributor"]
