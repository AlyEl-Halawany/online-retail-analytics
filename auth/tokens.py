"""Bearer tokens.

A token proves *who is asking* and nothing else. It carries the user id and an
expiry; the role, the segments and whether the account is still active are read
from the state store on every request. That costs one primary-key read and buys
two things worth more than the read: a role change or a deactivation takes
effect on the next request instead of at token expiry, and a stolen token
cannot carry a role the user never had.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import jwt


class TokenError(Exception):
    """Invalid, expired or malformed token."""


@dataclass(frozen=True)
class IssuedToken:
    access_token: str
    token_type: str
    expires_at: datetime
    expires_in: int


@dataclass(frozen=True)
class TokenClaims:
    user_id: str
    token_id: str
    issued_at: datetime
    expires_at: datetime


def issue(
    user_id: str,
    *,
    secret: str,
    algorithm: str = "HS256",
    ttl_seconds: int = 8 * 3600,
    issuer: str = "retail-cip",
    now: datetime | None = None,
) -> IssuedToken:
    issued_at = now or datetime.now(timezone.utc)
    expires_at = issued_at + timedelta(seconds=ttl_seconds)
    payload = {
        "sub": user_id,
        "jti": uuid.uuid4().hex,
        "iat": int(issued_at.timestamp()),
        "exp": int(expires_at.timestamp()),
        "iss": issuer,
    }
    token = jwt.encode(payload, secret, algorithm=algorithm)
    if isinstance(token, bytes):  # PyJWT 1.x returned bytes
        token = token.decode("ascii")
    return IssuedToken(
        access_token=token,
        token_type="bearer",
        expires_at=expires_at,
        expires_in=ttl_seconds,
    )


def verify(
    token: str,
    *,
    secret: str,
    algorithm: str = "HS256",
    issuer: str = "retail-cip",
    now: datetime | None = None,
) -> TokenClaims:
    try:
        payload = jwt.decode(
            token,
            secret,
            algorithms=[algorithm],
            issuer=issuer,
            options={"require": ["sub", "exp", "iat"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise TokenError("token expired") from exc
    except jwt.InvalidTokenError as exc:
        raise TokenError(f"invalid token: {exc}") from exc
    return TokenClaims(
        user_id=str(payload["sub"]),
        token_id=str(payload.get("jti", "")),
        issued_at=datetime.fromtimestamp(int(payload["iat"]), tz=timezone.utc),
        expires_at=datetime.fromtimestamp(int(payload["exp"]), tz=timezone.utc),
    )
