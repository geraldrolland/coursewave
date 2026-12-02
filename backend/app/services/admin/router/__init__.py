"""Admin account routes."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlmodel.ext.asyncio.session import AsyncSession

from app.base_dependencies import get_session
from app.security import hash
from app.services.admin.model import Admin, AdminStatus
from app.services.admin.schema import (
    AdminRegisterRequest,
    AdminRegisterResponse,
)
from app.services.permisson import RequireRolePermission, RoleEnum

EMAIL_ALREADY_REGISTERED = "Email is already registered"
ADMIN_REGISTERED = "Admin registered successfully"

router = APIRouter(
    prefix="/admin/api/v1",
    tags=["admins"],
    dependencies=[
        Depends(RequireRolePermission(roles=[RoleEnum.SUPER_ADMIN]))
    ],
)


@router.post(
    "/register",
    response_model=AdminRegisterResponse,
    status_code=status.HTTP_201_CREATED,
)
async def register_admin(
    payload: AdminRegisterRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> AdminRegisterResponse:
    """Register an admin account; only super admins may call this route."""

    admin = Admin(
        email=str(payload.email),
        first_name=payload.first_name,
        middle_name=payload.middle_name,
        last_name=payload.last_name,
        hashed_password=hash(payload.password.get_secret_value()),
        profile_pic=payload.profile_pic,
        status=AdminStatus.ACTIVE,
        pending_verification_num=0,
    )
    session.add(admin)

    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=EMAIL_ALREADY_REGISTERED,
        ) from exc
    except Exception:
        await session.rollback()
        raise

    return AdminRegisterResponse(
        admin_id=admin.admin_id,
        message=ADMIN_REGISTERED,
    )


__all__ = [
    "ADMIN_REGISTERED",
    "EMAIL_ALREADY_REGISTERED",
    "register_admin",
    "router",
]
