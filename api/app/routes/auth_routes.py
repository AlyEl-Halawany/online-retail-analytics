"""Sign-in, the caller's own principal, and the policy as data."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from api.guard.limits import describe_limits, limits_for
from api.repositories import users as users_repo
from api.repositories import audit as audit_repo
from auth.passwords import verify_password
from auth.policy import describe_policy
from auth.tokens import issue

from ..deps import AppState, audit_sink, get_principal, get_state
from ..errors import ApiError
from ..schemas import MeResponse, TokenResponse

router = APIRouter(prefix="/auth", tags=["auth"])


class TokenRequest(BaseModel):
    email: str = Field(description="the user's email address")
    password: str


@router.post("/token", response_model=TokenResponse, openapi_extra={"x-data-level": "none"})
def token(body: TokenRequest, request: Request, state: AppState = Depends(get_state)) -> TokenResponse:
    """Exchange email and password for a bearer token.

    One message for every failure: an unknown address and a wrong password are
    the same answer, so this endpoint cannot be used to enumerate accounts.
    """
    user = users_repo.get_user_by_email(state.db, body.email)
    if user is None or not user["is_active"] or not verify_password(body.password, user["password_hash"]):
        audit_repo.DbAuditLog(
            state.db,
            actor_id=user["user_id"] if user else body.email,
            actor_role=user["role"] if user else "anonymous",
            request_id=getattr(request.state, "request_id", None),
        ).record(
            action="auth:token",
            resource_type="session",
            resource_id=None,
            outcome="denied",
            reason="invalid_credentials",
        )
        raise ApiError(401, "unauthorized", "invalid email or password")
    issued = issue(
        user["user_id"],
        secret=state.settings.jwt_secret,
        algorithm=state.settings.jwt_algorithm,
        ttl_seconds=state.settings.jwt_ttl_seconds,
        issuer=state.settings.jwt_issuer,
    )
    return TokenResponse(
        access_token=issued.access_token,
        token_type=issued.token_type,
        expires_in=issued.expires_in,
        expires_at=issued.expires_at,
    )


@router.get("/me", response_model=MeResponse, openapi_extra={"x-data-level": "none"})
def me(
    request: Request,
    state: AppState = Depends(get_state),
    principal=Depends(get_principal),
) -> MeResponse:
    """The caller's role, the scope it resolves to, and the limits that apply."""
    limits = limits_for(principal.role)
    return MeResponse(
        user_id=principal.user_id,
        email=principal.email,
        display_name=principal.display_name,
        role=principal.role.value,
        scope=principal.scope.describe(),
        limits={
            "concurrent_jobs": limits.concurrent_jobs,
            "job_timeout_seconds": limits.job_timeout_seconds,
            "row_cap": limits.row_cap,
            "interactive_timeout_ms": limits.interactive_timeout_ms,
            "max_export_rows": limits.max_export_rows,
        },
        policy=describe_policy()[principal.role.value],
    )


@router.get("/policy", openapi_extra={"x-data-level": "none"})
def policy(state: AppState = Depends(get_state), principal=Depends(get_principal)) -> dict:
    """The whole policy, for the frontend to build a permissions-aware UI from."""
    return {"roles": describe_policy(), "limits": describe_limits()}
