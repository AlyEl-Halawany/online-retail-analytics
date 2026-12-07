"""Password hashing.

Argon2id, because it is the current default answer and it is one import. The
cost parameters are the library defaults; a deployment that needs different ones
passes them in rather than editing this file.
"""

from __future__ import annotations

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

_HASHER = PasswordHasher()

#: Minimum length enforced when a password is set. Length is the only rule
#: worth having: composition rules push people towards predictable patterns.
MIN_PASSWORD_LENGTH = 12


class PasswordPolicyError(ValueError):
    pass


def hash_password(password: str) -> str:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise PasswordPolicyError(
            f"password must be at least {MIN_PASSWORD_LENGTH} characters"
        )
    return _HASHER.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _HASHER.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        return False
    except Exception:  # pragma: no cover - defensive: a corrupt hash is a miss
        return False


def needs_rehash(password_hash: str) -> bool:
    try:
        return _HASHER.check_needs_rehash(password_hash)
    except InvalidHashError:  # pragma: no cover
        return True
