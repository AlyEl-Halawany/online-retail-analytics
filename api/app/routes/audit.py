"""Audit and audience endpoints.

Two things an admin can do here that nobody else can: read the whole audit log,
and check that its hash chain is intact. An audience list is narrower: everyone
who can export sees their own exports, an admin sees all of them, and the file
itself is verified against the checksum in its manifest.
"""

from __future__ import annotations

from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, Query, Request

from api.db.store import as_date, as_utc
from api.repositories import audit as audit_repo
from api.repositories import jobs as jobs_repo
from api.repositories import NotFound
from auth.roles import Action, Principal, Role
from worker.handlers import verify_export

from ..deps import AppState, audit_sink, get_state, require
from ..schemas import AuditChain, AuditEvent, AuditPage, AudienceExportRow, ExportList

router = APIRouter(tags=["audit"])

NO_DATA = {"x-data-level": "none"}
AGGREGATE = {"x-data-level": "aggregate"}


@router.get("/audit/events", response_model=AuditPage, openapi_extra=NO_DATA)
def audit_events(
    actor_id: str | None = Query(None, description="who did it"),
    resource_type: str | None = Query(None),
    resource_id: str | None = Query(None, description="which customer, audience or job"),
    action: str | None = Query(None, description="customer:read, customer:transactions, audience:export, ..."),
    outcome: str | None = Query(None, description="allowed | denied | exported | not_found"),
    since: datetime | None = Query(None),
    until: datetime | None = Query(None),
    limit: int = Query(100, ge=1, le=1000),
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.AUDIT_READ)),
) -> AuditPage:
    """Who viewed which customer-level data, and who exported which audience."""
    rows = audit_repo.query_events(
        state.db,
        actor_id=actor_id,
        resource_type=resource_type,
        resource_id=resource_id,
        action=action,
        outcome=outcome,
        since=since,
        until=until,
        limit=limit,
    )
    return AuditPage(
        events=[AuditEvent.model_validate(row) for row in rows],
        count=len(rows),
        filters={
            "actor_id": actor_id,
            "resource_type": resource_type,
            "resource_id": resource_id,
            "action": action,
            "outcome": outcome,
            "since": since.isoformat() if since else None,
            "until": until.isoformat() if until else None,
            "limit": limit,
        },
    )


@router.get("/audit/verify", response_model=AuditChain, openapi_extra=NO_DATA)
def audit_verify(
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.AUDIT_READ)),
) -> AuditChain:
    """Recompute the hash chain. On Postgres the triggers also refuse mutation."""
    return AuditChain.model_validate(audit_repo.verify_chain(state.db))


@router.get("/exports", response_model=ExportList, openapi_extra=AGGREGATE)
def list_audiences(
    limit: int = Query(50, ge=1, le=200),
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.OPS_READ)),
) -> ExportList:
    """Export files, newest first. Non-admins see their own.

    This lives at ``/exports`` rather than ``/audiences``: an audience is now a
    saved rule, and a CSV with a manifest is a different object that happens to
    be produced from one.
    """
    sql = (
        "SELECT audience_id, segment, segment_version, definition_hash, as_of, row_count, "
        "checksum, path, created_by, run_id, created_at, status, verified_at, verify_result "
        "FROM audience_export"
    )
    params: list = []
    if principal.role is not Role.ADMIN:
        sql += " WHERE created_by = " + state.db.placeholder
        params.append(principal.user_id)
    sql += " ORDER BY created_at DESC LIMIT " + state.db.placeholder
    params.append(limit)
    rows = state.db.query(sql, params)
    for row in rows:
        row["as_of"] = as_date(row["as_of"])
        row["created_at"] = as_utc(row["created_at"])
        row["verified_at"] = as_utc(row["verified_at"])
    return ExportList(
        exports=[AudienceExportRow.model_validate(row) for row in rows], count=len(rows)
    )


@router.get("/exports/{audience_id}", response_model=AudienceExportRow, openapi_extra=AGGREGATE)
def get_audience(
    audience_id: str,
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.OPS_READ)),
) -> AudienceExportRow:
    row = state.db.one(
        "SELECT audience_id, segment, segment_version, definition_hash, as_of, row_count, "
        "checksum, path, created_by, run_id, created_at, status, verified_at, verify_result "
        "FROM audience_export WHERE audience_id = " + state.db.placeholder,
        [audience_id],
    )
    if row is None or (principal.role is not Role.ADMIN and row["created_by"] != principal.user_id):
        raise NotFound("audience", audience_id)
    row["as_of"] = as_date(row["as_of"])
    row["created_at"] = as_utc(row["created_at"])
    row["verified_at"] = as_utc(row["verified_at"])
    return AudienceExportRow.model_validate(row)


@router.post(
    "/exports/{audience_id}/verify",
    response_model=AudienceExportRow,
    openapi_extra=AGGREGATE,
)
def verify_audience(
    audience_id: str,
    request: Request,
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.OPS_ADMIN)),
) -> AudienceExportRow:
    """Recompute the file's checksum and record the result.

    A mismatch is an alert on the on-call page, not a log line: a file that no
    longer matches its manifest is an audience nobody can trust.
    """
    result = verify_export(state.db, audience_id)
    audit_sink(request, state, principal).record(
        action="audience:verify",
        resource_type="audience",
        resource_id=audience_id,
        outcome=result["result"],
    )
    return get_audience(audience_id, state=state, principal=principal)
