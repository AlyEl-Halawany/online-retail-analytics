"""Segment, cohort and definition endpoints.

Three of these return aggregates and are readable by every role, including the
Executive, whose scope is aggregate-only by design. The member list returns
customer rows, so it requires ``customer:read`` and is scoped and audited like
the 360.
"""

from __future__ import annotations

from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, Query, Request

from api.repositories import ops as ops_repo
from api.repositories import segments as segments_repo
from auth.roles import Action, Principal

from ..deps import AppState, audit_sink, get_state, require
from ..schemas import (
    CohortCell,
    CohortMatrix,
    SegmentDefinitionRow,
    SegmentMemberRow,
    SegmentMembers,
    SegmentSummary,
    SegmentSummaryRow,
)

router = APIRouter(prefix="/segments", tags=["segments"])

AGGREGATE = {"x-data-level": "aggregate"}
CUSTOMER_LEVEL = {"x-data-level": "customer"}


def _basis(db, settings, dataset: str, now: datetime) -> dict:
    return ops_repo.basis(
        db, datasets=[dataset], now=now, sla_hours=settings.freshness_sla_hours
    )


@router.get("", response_model=SegmentSummary, openapi_extra=AGGREGATE)
def segment_summary(
    as_of: date | None = Query(None, description="defaults to the latest materialised as_of"),
    segment_version: str | None = Query(None),
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.SEGMENT_READ)),
) -> SegmentSummary:
    rows = segments_repo.summary(state.db, as_of=as_of, segment_version=segment_version)
    now = datetime.now(timezone.utc)
    return SegmentSummary(
        as_of=as_of or (rows[0]["as_of"] if rows else None),
        segment_version=segment_version or (rows[0]["segment_version"] if rows else None),
        rows=[SegmentSummaryRow.model_validate(row) for row in rows],
        basis=_basis(state.db, state.settings, "segment_daily", now),
    )


@router.get("/definitions", response_model=list[SegmentDefinitionRow], openapi_extra=AGGREGATE)
def segment_definitions(
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.SEGMENT_READ)),
) -> list[SegmentDefinitionRow]:
    """Every definition version ever materialised, newest first.

    A campaign pins one of these plus an as_of, which is what stops Monday's
    audience being Friday's audience.
    """
    return [SegmentDefinitionRow.model_validate(row) for row in segments_repo.definitions(state.db)]


@router.get("/cohort", response_model=CohortMatrix, openapi_extra=AGGREGATE)
def cohort(
    as_of: date | None = Query(None),
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.SEGMENT_READ)),
) -> CohortMatrix:
    payload = segments_repo.cohort(state.db, as_of=as_of)
    now = datetime.now(timezone.utc)
    return CohortMatrix(
        as_of=payload["as_of"],
        cells=[
            CohortCell(
                cohort_month=str(row["cohort_month"]),
                period=int(row["period"]),
                customers=int(row["customers"]),
            )
            for row in payload["cells"]
        ],
        basis=_basis(state.db, state.settings, "cohort_cell", now),
    )


@router.get("/{segment}/members", response_model=SegmentMembers, openapi_extra=CUSTOMER_LEVEL)
def segment_members(
    segment: str,
    request: Request,
    as_of: date | None = Query(None),
    segment_version: str | None = Query(None),
    limit: int = Query(50, ge=1, le=500),
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.CUSTOMER_READ)),
) -> SegmentMembers:
    """The customers in one segment, newest as_of by default.

    A segment-scoped caller asking for a segment that is not assigned to them
    gets a 403 here rather than an empty list: the segment is not a customer
    record, so there is nothing to withhold by pretending it does not exist.
    """
    payload = segments_repo.members(
        state.db,
        segment=segment,
        scope=principal.scope,
        audit=audit_sink(request, state, principal),
        as_of=as_of,
        segment_version=segment_version,
        limit=limit,
    )
    now = datetime.now(timezone.utc)
    return SegmentMembers(
        segment=payload["segment"],
        as_of=payload["as_of"],
        segment_version=payload["segment_version"],
        items=[SegmentMemberRow.model_validate(row) for row in payload["items"]],
        truncated=payload["truncated"],
        basis=_basis(state.db, state.settings, "segment_daily", now),
    )
