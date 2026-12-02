"""Shared account validation helpers."""

import re

from pydantic import SecretStr

PASSWORD_PATTERN = re.compile(
    r"^(?=.*[a-z])(?=.*[A-Z])(?=.*\d)(?=.*[^A-Za-z0-9\s]).{8,}$"
)


def normalize_email(value: str) -> str:
    """Normalize an email address for storage and lookup."""

    return value.strip().lower()


def validate_password_strength(value: SecretStr) -> SecretStr:
    """Validate a password against the account policy."""

    password = value.get_secret_value()

    if len(password) > 128:
        raise ValueError("Password must be at most 128 characters")

    if not PASSWORD_PATTERN.fullmatch(password):
        raise ValueError(
            "Password must be at least 8 characters and contain "
            "an uppercase letter, a lowercase letter, a number, "
            "and a special character"
        )

    return value


__all__ = [
    "PASSWORD_PATTERN",
    "normalize_email",
    "validate_password_strength",
]
