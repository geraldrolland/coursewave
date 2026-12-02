"""Tests for the admin database model."""

from uuid import UUID

from app.services.admin.model import Admin, AdminStatus


def test_admin_defaults_and_constraints() -> None:
    admin = Admin(
        email="admin@example.com",
        first_name="Ada",
        last_name="Lovelace",
        hashed_password="hashed-password",
    )
    table = Admin.__table__

    assert Admin.__tablename__ == "admin"
    assert isinstance(admin.admin_id, UUID)
    assert admin.email == "admin@example.com"
    assert admin.first_name == "Ada"
    assert admin.middle_name is None
    assert admin.last_name == "Lovelace"
    assert admin.hashed_password == "hashed-password"
    assert admin.profile_pic is None
    assert admin.status is AdminStatus.ACTIVE
    assert admin.pending_verification_num == 0
    assert [member.value for member in AdminStatus] == ["active", "inactive"]

    assert table.c.admin_id.primary_key is True
    assert table.c.email.nullable is False
    assert table.c.email.unique is True
    assert table.c.email.index is True
    assert table.c.first_name.nullable is False
    assert table.c.first_name.type.length == 100
    assert table.c.middle_name.nullable is True
    assert table.c.middle_name.type.length == 100
    assert table.c.last_name.nullable is False
    assert table.c.last_name.type.length == 100
    assert table.c.hashed_password.nullable is False
    assert table.c.hashed_password.type.length == 255
    assert table.c.profile_pic.nullable is True
    assert table.c.profile_pic.type.length == 2048
    assert table.c.status.nullable is False
    assert table.c.status.index is True
    assert table.c.status.type.name == "admin_status"
    assert table.c.pending_verification_num.nullable is False
    assert table.c.created_at.nullable is False
    assert table.c.updated_at.nullable is False
