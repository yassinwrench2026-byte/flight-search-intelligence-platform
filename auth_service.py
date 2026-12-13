"""Optional secure local user authentication using standard-library scrypt hashing."""

from __future__ import annotations

import hashlib
import hmac
import os
import re

from repository import FlightRepository

USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class AuthError(ValueError):
    """Raised on invalid registration or sign-in attempts."""


def hash_password(password: str) -> str:
    """Hash password with a random 16-byte salt using scrypt."""
    if len(password or "") < 8:
        raise AuthError("Password must be at least 8 characters long.")
    salt = os.urandom(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=2**14,
        r=8,
        p=1,
        dklen=32,
    )
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify password in constant time against stored scrypt hash."""
    try:
        scheme, salt_hex, digest_hex = stored_hash.split("$", 2)
        if scheme != "scrypt":
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
    except ValueError:
        return False

    candidate = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=2**14,
        r=8,
        p=1,
        dklen=len(expected),
    )
    return hmac.compare_digest(candidate, expected)


class AuthService:
    """Optional role-aware user registration and login service."""

    def __init__(self, repository: FlightRepository) -> None:
        self.repository = repository

    def register_user(
        self,
        *,
        username: str,
        email: str,
        password: str,
        role: str = "USER",
    ) -> int:
        cleaned_user = (username or "").strip()
        cleaned_email = (email or "").strip().lower()
        if not USERNAME_PATTERN.match(cleaned_user):
            raise AuthError("Username must be 3-32 characters (letters, digits, _, ., -).")
        if not EMAIL_PATTERN.match(cleaned_email):
            raise AuthError("Enter a valid email address.")
        if self.repository.get_user_by_username(cleaned_user) is not None:
            raise AuthError("Username is already registered.")
        pw_hash = hash_password(password)
        return self.repository.create_user(
            username=cleaned_user,
            email=cleaned_email,
            password_hash=pw_hash,
            role=role,
        )

    def authenticate(self, *, username: str, password: str) -> dict[str, object]:
        user = self.repository.get_user_by_username((username or "").strip())
        if user is None or not user["is_active"]:
            raise AuthError("Invalid username or password.")
        if not verify_password(password or "", str(user["password_hash"])):
            raise AuthError("Invalid username or password.")
        return {
            "user_id": user["user_id"],
            "username": user["username"],
            "email": user["email"],
            "role": user["role"],
        }
