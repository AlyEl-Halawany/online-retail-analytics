"""Users, and turning a token into a principal.

The role is loaded per request. That is the whole point: a token proves identity
and the database decides authority, so a demotion or a deactivation is effective
on the next call.
"""

from __future__ import annotations

from datetime import datetime, timezone

from auth.policy import scope_for
from auth.roles import Principal, Role

from ..db.store import Db


def _segments(raw: str | None) -> frozenset[str] | None:
    if raw is None:
        return None
    return frozenset(part.strip() for part in raw.split(",") if part.strip())


def get_user(db: Db, user_id: str) -> dict | None:
    return db.one(
        "SELECT user_id, email, display_name, role, password_hash, allowed_segments, "
        "is_active FROM app_user WHERE user_id = " + db.placeholder,
        [user_id],
    )


def get_user_by_email(db: Db, email: str) -> dict | None:
    return db.one(
        "SELECT user_id, email, display_name, role, password_hash, allowed_segments, "
        "is_active FROM app_user WHERE lower(email) = lower(" + db.placeholder + ")",
        [email],
    )


def principal_from_row(row: dict) -> Principal:
    role = Role(row["role"])
    return Principal(
        user_id=row["user_id"],
        email=row["email"],
        display_name=row["display_name"],
        role=role,
        scope=scope_for(role, _segments(row["allowed_segments"])),
    )


def load_principal(db: Db, user_id: str) -> Principal | None:
    row = get_user(db, user_id)
    if row is None or not row["is_active"]:
        return None
    return principal_from_row(row)


def create_user(
    db: Db,
    *,
    user_id: str,
    email: str,
    display_name: str,
    role: Role,
    password_hash: str,
    allowed_segments: list[str] | None = None,
    now: datetime,
) -> None:
    db.execute(
        "INSERT INTO app_user (user_id, email, display_name, role, password_hash, "
        "allowed_segments, is_active, created_at, updated_at) VALUES ("
        + ", ".join([db.placeholder] * 9)
        + ")",
        [
            user_id,
            email,
            display_name,
            Role(role).value,
            password_hash,
            None if allowed_segments is None else ",".join(sorted(allowed_segments)),
            True,
            now,
            now,
        ],
    )


def set_active(db: Db, user_id: str, active: bool, now: datetime) -> None:
    db.execute(
        "UPDATE app_user SET is_active = " + db.placeholder + ", updated_at = "
        + db.placeholder + " WHERE user_id = " + db.placeholder,
        [active, now, user_id],
    )


def list_users(db: Db) -> list[dict]:
    return db.query(
        "SELECT user_id, email, display_name, role, allowed_segments, is_active "
        "FROM app_user ORDER BY email"
    )


def update_user(
    db: Db,
    *,
    user_id: str,
    role: str | None = None,
    allowed_segments: str | None = None,
    is_active: bool | None = None,
    now: datetime | None = None,
) -> None:
    """Apply an administrative change. The caller has already checked the rules.

    A role change takes effect on the user's next request, because the principal
    is rebuilt from this row on every call rather than trusted from the token.
    """
    current = get_user(db, user_id)
    if current is None:
        raise KeyError(user_id)
    clock = now or datetime.now(timezone.utc)
    db.execute(
        "UPDATE app_user SET role = " + db.placeholder
        + ", allowed_segments = " + db.placeholder
        + ", is_active = " + db.placeholder
        + ", updated_at = " + db.placeholder
        + " WHERE user_id = " + db.placeholder,
        [
            role if role is not None else current["role"],
            allowed_segments,
            current["is_active"] if is_active is None else is_active,
            clock,
            user_id,
        ],
    )
