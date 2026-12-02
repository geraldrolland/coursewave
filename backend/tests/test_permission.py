"""Tests for role-based permission dependencies."""

from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from app.services.permisson import (
    INSUFFICIENT_PERMISSIONS,
    INVALID_AUTH_SESSION,
    RequireRolePermission,
    RoleEnum,
)


def make_request(user: Any) -> SimpleNamespace:
    """Build a request double carrying the supplied session user."""

    return SimpleNamespace(state=SimpleNamespace(user=user))


def test_role_enum_values() -> None:
    assert [member.value for member in RoleEnum] == [
        "admin",
        "instructor",
        "student",
        "super_admin",
    ]


def test_allowed_role_passes() -> None:
    permission = RequireRolePermission(roles=[RoleEnum.INSTRUCTOR])

    permission(make_request({"id": "user-1", "role": "instructor"}))


def test_each_configured_role_passes() -> None:
    permission = RequireRolePermission(
        roles=[
            RoleEnum.ADMIN,
            RoleEnum.INSTRUCTOR,
            RoleEnum.STUDENT,
            RoleEnum.SUPER_ADMIN,
        ]
    )

    permission(make_request({"id": "user-1", "role": "admin"}))
    permission(make_request({"id": "user-2", "role": "instructor"}))
    permission(make_request({"id": "user-3", "role": "student"}))
    permission(make_request({"id": "user-4", "role": "super_admin"}))


def test_wrong_role_is_forbidden() -> None:
    permission = RequireRolePermission(roles=[RoleEnum.INSTRUCTOR])

    with pytest.raises(HTTPException) as exc_info:
        permission(make_request({"id": "user-1", "role": "student"}))

    assert exc_info.value.status_code == 403
    assert exc_info.value.detail == INSUFFICIENT_PERMISSIONS


@pytest.mark.parametrize(
    "user",
    [
        None,
        "not-a-mapping",
        {},
        {"id": "user-1"},
        {"id": "user-1", "role": ""},
        {"id": "user-1", "role": 1},
    ],
)
def test_missing_or_invalid_session_is_unauthorized(user: Any) -> None:
    permission = RequireRolePermission(roles=[RoleEnum.INSTRUCTOR])

    with pytest.raises(HTTPException) as exc_info:
        permission(make_request(user))

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == INVALID_AUTH_SESSION
