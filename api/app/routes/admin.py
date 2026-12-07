"""The executive view and role administration.

Two routes that have nothing in common except that both are about people rather
than customers: what a director reads, and who may read what.

The executive view is aggregate-only, so the Executive role can read it and
nobody sees a customer row through it. Role administration is admin-only, and it
refuses the two changes that lock a tenant out of its own product: demoting
yourself, and demoting the last active admin.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from api.repositories import clv as clv_repo
from api.repositories import executive as executive_repo
from api.repositories import forecast as forecast_repo
from api.repositories import users as users_repo
from auth.roles import Action, Principal, Role

from ..deps import AppState, audit_sink, get_state, require
from ..errors import ApiError
from ..schemas import ExecutiveOverview, UserList, UserRow

router = APIRouter(tags=["executive", "admin"])

AGGREGATE = {"x-data-level": "aggregate"}
NONE_LEVEL = {"x-data-level": "none"}


class UserUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: str | None = None
    allowed_segments: list[str] | None = Field(default=None)
    is_active: bool | None = None


def _segments(raw: str | None) -> list[str] | None:
    if raw is None:
        return None
    return [part.strip() for part in raw.split(",") if part.strip()]


@router.get("/executive/overview", response_model=ExecutiveOverview, openapi_extra=AGGREGATE)
def executive_overview(
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.EXECUTIVE_READ)),
) -> ExecutiveOverview:
    """One call: revenue, mix, concentration, forecast, movement, decisions."""
    return ExecutiveOverview.model_validate(executive_repo.overview(state.db))


@router.get("/executive/forecast", openapi_extra=AGGREGATE)
def executive_forecast(
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.EXECUTIVE_READ)),
) -> dict:
    """The published forecast on its own: point, interval, model, training window,
    backtest error, and the candidates that lost with their numbers.

    The same block is inside ``/executive/overview``; this route exists so a page
    that draws the forecast does not have to re-read the whole executive view,
    and so the artifact has an address of its own.
    """
    return forecast_repo.read(state.db)


@router.get("/executive/clv", openapi_extra=AGGREGATE)
def executive_clv(
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.EXECUTIVE_READ)),
) -> dict:
    """The published CLV model on its own: specification, version, training
    window, holdout error against its baselines, every candidate that was
    scored, and the caveat. The same block is inside ``/executive/overview``.

    It is aggregate-only - no customer rows pass through it - so the executive
    role can read it.
    """
    return clv_repo.run(state.db)


@router.get("/admin/users", response_model=UserList, openapi_extra=NONE_LEVEL)
def list_users(
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.USER_ADMIN)),
) -> UserList:
    rows = users_repo.list_users(state.db)
    out = []
    for row in rows:
        entry = dict(row)
        entry["allowed_segments"] = _segments(entry.get("allowed_segments"))
        entry["is_active"] = bool(entry["is_active"])
        out.append(entry)
    return UserList(users=[UserRow.model_validate(row) for row in out], count=len(out))


@router.patch("/admin/users/{user_id}", response_model=UserRow, openapi_extra=NONE_LEVEL)
def update_user(
    user_id: str,
    body: UserUpdate,
    request: Request,
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.USER_ADMIN)),
) -> UserRow:
    """Change a role, an assignment or an active flag. One change, one audit row."""
    if body.role is None and body.allowed_segments is None and body.is_active is None:
        raise ApiError(422, "validation_error", "nothing to change")
    target = users_repo.get_user(state.db, user_id)
    if target is None:
        raise ApiError(404, "not_found", "user not found", detail={"resource": "user"})

    new_role = target["role"]
    if body.role is not None:
        try:
            new_role = Role(body.role).value
        except ValueError as exc:
            raise ApiError(
                422,
                "validation_error",
                f"unknown role {body.role!r}; roles are "
                + ", ".join(role.value for role in Role),
            ) from exc
        if target["user_id"] == principal.user_id and new_role != target["role"]:
            raise ApiError(
                409,
                "conflict",
                "an admin cannot change their own role; ask another admin",
                detail={"reason": "self_role_change"},
            )
        if target["role"] == Role.ADMIN.value and new_role != Role.ADMIN.value:
            remaining = state.db.scalar(
                "SELECT count(*) FROM app_user WHERE role = " + state.db.placeholder
                + " AND is_active = " + state.db.placeholder + " AND user_id <> "
                + state.db.placeholder,
                [Role.ADMIN.value, True, target["user_id"]],
            )
            if int(remaining or 0) == 0:
                raise ApiError(
                    409,
                    "conflict",
                    "this is the last active admin; promote another one first",
                    detail={"reason": "last_admin"},
                )

    segments = target["allowed_segments"]
    if body.allowed_segments is not None:
        segments = ",".join(sorted({s.strip() for s in body.allowed_segments if s.strip()})) or None
    active = bool(target["is_active"]) if body.is_active is None else body.is_active
    if target["user_id"] == principal.user_id and active is False:
        raise ApiError(
            409,
            "conflict",
            "an admin cannot deactivate themselves",
            detail={"reason": "self_deactivation"},
        )

    users_repo.update_user(
        state.db,
        user_id=user_id,
        role=new_role,
        allowed_segments=segments,
        is_active=active,
    )
    audit_sink(request, state, principal).record(
        action=Action.USER_ADMIN.value,
        resource_type="user",
        resource_id=user_id,
        outcome="updated",
        detail={
            "before": {
                "role": target["role"],
                "allowed_segments": _segments(target["allowed_segments"]),
                "is_active": bool(target["is_active"]),
            },
            "after": {
                "role": new_role,
                "allowed_segments": _segments(segments),
                "is_active": active,
            },
        },
    )
    updated = users_repo.get_user(state.db, user_id)
    # Explicit fields, not dict(row): the row carries the password hash and it
    # has no business anywhere near a response.
    return UserRow(
        user_id=updated["user_id"],
        email=updated["email"],
        display_name=updated["display_name"],
        role=updated["role"],
        allowed_segments=_segments(updated.get("allowed_segments")),
        is_active=bool(updated["is_active"]),
    )
