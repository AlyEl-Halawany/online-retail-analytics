"""One error shape for the whole API, and the mapping from an exception to it.

A frontend built against this contract should be able to branch on
``error.code`` and never parse a message. Every handler below produces the same
envelope, including the ones FastAPI would otherwise answer with its own shape.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from api.guard.admission import AdmissionDenied
from api.guard.executor import LaneError, LaneTimeout
from api.repositories import Conflict, NotFound
from auth.policy import PermissionDenied
from auth.roles import ScopeViolation
from auth.tokens import TokenError


def error_body(
    code: str,
    message: str,
    *,
    detail: dict[str, Any] | None = None,
    request_id: str | None = None,
) -> dict:
    body: dict[str, Any] = {"error": {"code": code, "message": message}}
    if detail:
        body["error"]["detail"] = detail
    if request_id:
        body["error"]["request_id"] = request_id
    return body


class ApiError(Exception):
    """A refusal this tier raises on purpose."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        detail: dict | None = None,
        headers: dict[str, str] | None = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.detail = detail
        self.headers = headers or {}


def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def install(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(request: Request, exc: ApiError):
        return JSONResponse(
            status_code=exc.status_code,
            content=error_body(exc.code, exc.message, detail=exc.detail, request_id=_request_id(request)),
            headers=exc.headers,
        )

    @app.exception_handler(PermissionDenied)
    async def _denied(request: Request, exc: PermissionDenied):
        decision = exc.decision
        return JSONResponse(
            status_code=403,
            content=error_body(
                "forbidden",
                decision.detail or "not permitted",
                detail={
                    "reason": decision.reason,
                    "action": decision.action.value,
                    "role": decision.role.value,
                    "scope": decision.scope.describe(),
                },
                request_id=_request_id(request),
            ),
        )

    @app.exception_handler(ScopeViolation)
    async def _scope(request: Request, exc: ScopeViolation):
        return JSONResponse(
            status_code=403,
            content=error_body(
                "out_of_scope",
                exc.detail or exc.reason,
                detail={"reason": exc.reason},
                request_id=_request_id(request),
            ),
        )

    @app.exception_handler(NotFound)
    async def _not_found(request: Request, exc: NotFound):
        return JSONResponse(
            status_code=404,
            content=error_body(
                "not_found",
                f"{exc.resource} not found",
                detail={"resource": exc.resource},
                request_id=_request_id(request),
            ),
        )

    @app.exception_handler(Conflict)
    async def _conflict(request: Request, exc: Conflict):
        return JSONResponse(
            status_code=409,
            content=error_body("conflict", str(exc), request_id=_request_id(request)),
        )

    @app.exception_handler(AdmissionDenied)
    async def _admission(request: Request, exc: AdmissionDenied):
        return JSONResponse(
            status_code=429,
            headers={"Retry-After": str(exc.retry_after_seconds)},
            content=error_body(
                "rate_limited",
                exc.detail or exc.reason,
                detail={
                    "reason": exc.reason,
                    "limit": exc.limit,
                    "current": exc.current,
                    "retry_after_seconds": exc.retry_after_seconds,
                },
                request_id=_request_id(request),
            ),
        )

    @app.exception_handler(LaneTimeout)
    async def _timeout(request: Request, exc: LaneTimeout):
        return JSONResponse(
            status_code=504,
            headers={"Retry-After": "5"},
            content=error_body(
                "query_timeout",
                str(exc),
                detail={"advice": "narrow the request, or submit it as a job at POST /jobs"},
                request_id=_request_id(request),
            ),
        )

    @app.exception_handler(LaneError)
    async def _lane(request: Request, exc: LaneError):
        status = 429 if exc.error_class == "lane_full" else 500
        return JSONResponse(
            status_code=status,
            content=error_body(
                "lane_unavailable" if status == 429 else "query_failed",
                str(exc),
                request_id=_request_id(request),
            ),
        )

    @app.exception_handler(TokenError)
    async def _token(request: Request, exc: TokenError):
        return JSONResponse(
            status_code=401,
            headers={"WWW-Authenticate": "Bearer"},
            content=error_body("unauthorized", str(exc), request_id=_request_id(request)),
        )
