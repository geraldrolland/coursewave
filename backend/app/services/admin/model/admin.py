"""Admin database model."""

from datetime import datetime
from enum import Enum
from uuid import UUID, uuid4

from sqlalchemy import Column, DateTime, Enum as SAEnum, func
from sqlmodel import Field, SQLModel

from app.base_utils import utc_now


class AdminStatus(str, Enum):
    """Supported admin account states."""

    ACTIVE = "active"
    INACTIVE = "inactive"


def _enum_values(enum_cls: type[Enum]) -> list[str]:
    """Return the stored values for a database enum."""

    return [str(member.value) for member in enum_cls]


class Admin(SQLModel, table=True):
    """An administrator who reviews instructor profiles."""

    __tablename__ = "admin"

    admin_id: UUID = Field(default_factory=uuid4, primary_key=True)
    email: str = Field(max_length=320, unique=True, index=True)
    first_name: str = Field(max_length=100)
    middle_name: str | None = Field(default=None, max_length=100)
    last_name: str = Field(max_length=100)
    hashed_password: str = Field(max_length=255)
    profile_pic: str | None = Field(default=None, max_length=2048)
    status: AdminStatus = Field(
        default=AdminStatus.ACTIVE,
        sa_column=Column(
            "status",
            SAEnum(
                AdminStatus,
                name="admin_status",
                values_callable=_enum_values,
            ),
            nullable=False,
            default=AdminStatus.ACTIVE,
            index=True,
        ),
    )
    pending_verification_num: int = Field(default=0)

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


__all__ = ["Admin", "AdminStatus"]
