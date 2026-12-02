"""Role-based FastAPI permission dependencies."""

from enum import Enum

from fastapi import HTTPException, Request, status

INVALID_AUTH_SESSION = "Invalid authentication session"
INSUFFICIENT_PERMISSIONS = "Insufficient permissions"


class RoleEnum(str, Enum):
    """Supported application roles."""

    ADMIN = "admin"
    INSTRUCTOR = "instructor"
    STUDENT = "student"
    SUPER_ADMIN = "super_admin"


class RequireRolePermission:
    """Require the authenticated user to have one of the allowed roles."""

    def __init__(self, roles: list[RoleEnum]) -> None:
        self.roles = {role.value for role in roles}

    def __call__(self, request: Request) -> None:
        """Reject the request when the session role is not allowed."""

        user = getattr(request.state, "user", None)
        if not isinstance(user, dict):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=INVALID_AUTH_SESSION,
            )

        role = user.get("role")
        if not isinstance(role, str) or not role:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=INVALID_AUTH_SESSION,
            )

        if role not in self.roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=INSUFFICIENT_PERMISSIONS,
            )


__all__ = [
    "INSUFFICIENT_PERMISSIONS",
    "INVALID_AUTH_SESSION",
    "RequireRolePermission",
    "RoleEnum",
]
