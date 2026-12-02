"""Tests for admin registration."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from app.base_dependencies import get_session
from app.main import create_app
from app.middleware.auth import MISSING_AUTHORIZATION
from app.security import verify_hash
from app.services.admin.model import Admin, AdminStatus
from app.services.admin.router import (
    ADMIN_REGISTERED,
    EMAIL_ALREADY_REGISTERED,
    router,
)
from app.services.permisson import (
    INSUFFICIENT_PERMISSIONS,
    RequireRolePermission,
    RoleEnum,
)
from tests.fakes import FakeRedis
from tests.helpers import (
    access_token,
    auth_headers,
    build_settings,
    seed_session,
)

REGISTER_PATH = "/admin/api/v1/register"


class FakeAdminSession:
    """Minimal async session double for admin registration."""

    def __init__(self) -> None:
        self.added: list[Any] = []
        self.commits = 0
        self.rollbacks = 0
        self.commit_error: Exception | None = None

    def add(self, model: Any) -> None:
        self.added.append(model)

    async def commit(self) -> None:
        if self.commit_error is not None:
            raise self.commit_error
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1


@contextmanager
def admin_client(
    session: FakeAdminSession,
    redis: FakeRedis,
) -> Iterator[TestClient]:
    """Create an app with the fake admin database session."""

    settings = build_settings(
        auto_create_tables=False,
        cache_enabled=False,
        rate_limit_enabled=False,
    )
    app = create_app(settings, redis_client=redis)  # type: ignore[arg-type]

    async def override_get_session() -> Any:
        yield session

    app.dependency_overrides[get_session] = override_get_session

    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


def seed_admin_session(
    redis: FakeRedis,
    role: str = "super_admin",
) -> None:
    """Store a super-admin session document in fake Redis."""

    seed_session(
        redis,
        user={
            "id": str(uuid4()),
            "email": "super@example.com",
            "role": role,
        },
    )


def admin_headers() -> dict[str, str]:
    """Return authentication headers for the seeded session."""

    return auth_headers(access_token())


def register_payload(**overrides: Any) -> dict[str, Any]:
    """Build a valid admin registration payload."""

    payload: dict[str, Any] = {
        "email": "NewAdmin@Example.com",
        "password": "StrongPass1!",
        "confirm_password": "StrongPass1!",
        "first_name": "Ada",
        "middle_name": "Byron",
        "last_name": "Lovelace",
        "profile_pic": "https://example.com/avatar.jpg",
    }
    payload.update(overrides)
    return payload


def test_admin_router_prefix_and_super_admin_dependency() -> None:
    assert router.prefix == "/admin/api/v1"
    assert len(router.dependencies) == 1
    permission = router.dependencies[0].dependency
    assert isinstance(permission, RequireRolePermission)
    assert permission.roles == {RoleEnum.SUPER_ADMIN.value}


def test_register_admin_creates_hashed_account() -> None:
    session = FakeAdminSession()
    redis = FakeRedis()
    seed_admin_session(redis)

    with admin_client(session, redis) as client:
        response = client.post(
            REGISTER_PATH,
            json=register_payload(),
            headers=admin_headers(),
        )

    assert response.status_code == 201
    payload = response.json()
    assert set(payload) == {"admin_id", "message"}
    assert payload["message"] == ADMIN_REGISTERED
    assert UUID(payload["admin_id"])

    admins = [item for item in session.added if isinstance(item, Admin)]
    assert len(admins) == 1
    admin = admins[0]
    assert admin.email == "newadmin@example.com"
    assert admin.first_name == "Ada"
    assert admin.middle_name == "Byron"
    assert admin.last_name == "Lovelace"
    assert admin.profile_pic == "https://example.com/avatar.jpg"
    assert admin.status is AdminStatus.ACTIVE
    assert admin.pending_verification_num == 0
    assert admin.hashed_password != "StrongPass1!"
    assert verify_hash("StrongPass1!", admin.hashed_password) is True
    assert session.commits == 1
    assert session.rollbacks == 0


def test_register_admin_defaults_optional_fields_to_none() -> None:
    session = FakeAdminSession()
    redis = FakeRedis()
    seed_admin_session(redis)
    payload = register_payload()
    payload.pop("middle_name")
    payload.pop("profile_pic")

    with admin_client(session, redis) as client:
        response = client.post(
            REGISTER_PATH,
            json=payload,
            headers=admin_headers(),
        )

    assert response.status_code == 201
    admin = next(
        item for item in session.added if isinstance(item, Admin)
    )
    assert admin.middle_name is None
    assert admin.profile_pic is None


def test_register_admin_returns_conflict_for_duplicate_email() -> None:
    session = FakeAdminSession()
    session.commit_error = IntegrityError(
        "INSERT INTO admin",
        {},
        Exception("duplicate email"),
    )
    redis = FakeRedis()
    seed_admin_session(redis)

    with admin_client(session, redis) as client:
        response = client.post(
            REGISTER_PATH,
            json=register_payload(),
            headers=admin_headers(),
        )

    assert response.status_code == 409
    assert response.json() == {"detail": EMAIL_ALREADY_REGISTERED}
    assert session.commits == 0
    assert session.rollbacks == 1


def test_register_admin_requires_authentication() -> None:
    session = FakeAdminSession()
    redis = FakeRedis()

    with admin_client(session, redis) as client:
        response = client.post(REGISTER_PATH, json=register_payload())

    assert response.status_code == 401
    assert response.json() == {"detail": MISSING_AUTHORIZATION}
    assert session.added == []
    assert session.commits == 0


@pytest.mark.parametrize("role", ["admin", "instructor", "student"])
def test_register_admin_requires_super_admin_role(role: str) -> None:
    session = FakeAdminSession()
    redis = FakeRedis()
    seed_admin_session(redis, role=role)

    with admin_client(session, redis) as client:
        response = client.post(
            REGISTER_PATH,
            json=register_payload(),
            headers=admin_headers(),
        )

    assert response.status_code == 403
    assert response.json() == {"detail": INSUFFICIENT_PERMISSIONS}
    assert session.added == []
    assert session.commits == 0


@pytest.mark.parametrize(
    "payload",
    [
        register_payload(email="not-an-email"),
        register_payload(password="weak"),
        register_payload(confirm_password="DifferentPass1!"),
        register_payload(first_name="   "),
        register_payload(last_name="   "),
        {
            key: value
            for key, value in register_payload().items()
            if key != "first_name"
        },
        register_payload(extra="value"),
    ],
)
def test_register_admin_validates_payload(payload: dict[str, Any]) -> None:
    session = FakeAdminSession()
    redis = FakeRedis()
    seed_admin_session(redis)

    with admin_client(session, redis) as client:
        response = client.post(
            REGISTER_PATH,
            json=payload,
            headers=admin_headers(),
        )

    assert response.status_code == 422
    assert session.added == []
    assert session.commits == 0
