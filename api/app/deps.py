"""Wiring: the state, the principal, the audit sink, and the one auth guard.

``require(action)`` is the only way a route becomes protected. It is a
dependency factory that returns a function carrying the action it enforces, so
the test in ``api/tests/test_authorization.py`` can walk every route in the app
and assert that one is present. A route added without it fails that test, which
is the cheapest way to keep "authorization in one place" true a year from now.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from fastapi import Depends, Request

from api.db.store import Db
from api.guard.admission import Admission
from api.repositories import audit as audit_repo
from api.repositories import users as users_repo
from api.settings import Settings
from auth.policy import authorize
from auth.roles import Action, Principal
from auth.tokens import verify

from .errors import ApiError


@dataclass
class AppState:
    settings: Settings
    db: Db
    admission: Admission
    started_at: datetime
    version: str = "app-tier-1"


def get_state(request: Request) -> AppState:
    return request.app.state.app_state


def get_db(state: AppState = Depends(get_state)) -> Db:
    return state.db


def get_settings(state: AppState = Depends(get_state)) -> Settings:
    return state.settings


def request_id(request: Request) -> str:
    return getattr(request.state, "request_id", "-")


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _bearer(request: Request) -> str:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise ApiError(401, "unauthorized", "a bearer token is required", headers={"WWW-Authenticate": "Bearer"})
    return token.strip()


def get_principal(request: Request, state: AppState = Depends(get_state)) -> Principal:
    """Token in, principal out. The role is read from the database, not the token."""
    token = _bearer(request)
    claims = verify(
        token,
        secret=state.settings.jwt_secret,
        algorithm=state.settings.jwt_algorithm,
        issuer=state.settings.jwt_issuer,
    )
    principal = users_repo.load_principal(state.db, claims.user_id)
    if principal is None:
        raise ApiError(401, "unauthorized", "user is unknown or deactivated")
    request.state.user_id = principal.user_id
    return principal


get_principal.__authz_principal__ = True  # type: ignore[attr-defined]


def audit_sink(
    request: Request, state: AppState, principal: Principal | None, *, actor_role: str | None = None
) -> audit_repo.DbAuditLog:
    return audit_repo.DbAuditLog(
        state.db,
        actor_id=principal.user_id if principal else "anonymous",
        actor_role=actor_role or (principal.role.value if principal else "anonymous"),
        request_id=request_id(request),
        client_ip=client_ip(request),
    )


def require(action: Action):
    """The single authorization gate.

    A refusal is audited before it is returned: who tried to see what, and was
    told no, is the half of the privacy log that matters most.
    """

    def dependency(
        request: Request,
        state: AppState = Depends(get_state),
        principal: Principal = Depends(get_principal),
    ) -> Principal:
        decision = authorize(principal, action)
        if not decision.allowed:
            # A customer-scoped route is refused *about a customer*, and that is
            # what the log has to say: "who tried to look at this customer" is
            # the question an auditor asks, not "who hit this URL".
            customer_id = request.path_params.get("customer_id")
            audit_sink(request, state, principal).record(
                action=action.value,
                resource_type="customer" if customer_id else "endpoint",
                resource_id=customer_id or request.url.path,
                outcome="denied",
                reason=decision.reason,
                detail={"detail": decision.detail, "path": request.url.path},
            )
            from auth.policy import PermissionDenied

            raise PermissionDenied(decision)
        return principal

    dependency.__authz_action__ = action  # type: ignore[attr-defined]
    dependency.__name__ = f"require_{action.name.lower()}"
    return dependency


def new_request_id() -> str:
    return uuid.uuid4().hex


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
