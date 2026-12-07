"""Operational endpoints: health, the stated limits, freshness, and the page.

``GET /ops/oncall`` is the endpoint this whole job system exists for. It answers
"did last night's scoring run work and is the data fresh" first, then lists what
is firing, and for each failed run gives the error, the last fifty log lines,
the input hash and the exact command that reruns that one job.
"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from api.guard.limits import describe_limits
from api.repositories import ops as ops_repo
from auth.roles import Action, Principal

from ..deps import AppState, audit_sink, get_state, require
from ..schemas import Alert, FreshnessRow, HealthResponse, OnCallReport

router = APIRouter(tags=["ops"])

NO_DATA = {"x-data-level": "none"}
AGGREGATE = {"x-data-level": "aggregate"}


@router.get("/health", response_model=HealthResponse, openapi_extra=NO_DATA)
def health(state: AppState = Depends(get_state)) -> HealthResponse:
    """Liveness plus the lane's state. Unauthenticated on purpose: a probe
    cannot carry a token, and nothing here is private."""
    return HealthResponse(
        status="ok",
        engine=state.settings.engine,
        version=state.version,
        analytical_lane=state.admission.snapshot(),
    )


@router.get("/ops/limits", openapi_extra=NO_DATA)
def limits(
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.OPS_READ)),
) -> dict:
    """The limits, published rather than buried: a caller can read what it is
    allowed to spend before it spends it."""
    return {
        "limits": describe_limits(),
        "lane": state.admission.snapshot(),
    }


@router.get("/ops/freshness", response_model=list[FreshnessRow], openapi_extra=AGGREGATE)
def freshness(
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.OPS_READ)),
) -> list[FreshnessRow]:
    now = datetime.now(timezone.utc)
    rows = ops_repo.freshness_all(state.db)
    out = []
    for row in rows:
        status, age_hours = ops_repo._status(row, now)
        out.append(
            FreshnessRow.model_validate(
                {
                    **{
                        key: row[key]
                        for key in (
                            "dataset",
                            "as_of",
                            "refreshed_at",
                            "run_id",
                            "model_version",
                            "feature_set_version",
                            "sla_hours",
                            "row_count",
                        )
                    },
                    "status": status,
                    "age_hours": None if age_hours is None else round(age_hours, 3),
                }
            )
        )
    return out


@router.get("/ops/oncall", response_model=OnCallReport, openapi_extra=AGGREGATE)
def oncall(
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.OPS_READ)),
) -> OnCallReport:
    report = ops_repo.oncall_report(
        state.db,
        settings=state.settings,
        now=datetime.now(timezone.utc),
        rerun_command="python -m worker --once --job-id {job_id}",
    )
    return OnCallReport.model_validate(report)


class KillSwitchRequest(BaseModel):
    paused: bool
    reason: str = Field(..., min_length=3, description="why, in words an on-call can read")


@router.post("/ops/kill-switch", openapi_extra=NO_DATA)
def kill_switch(
    body: KillSwitchRequest,
    request: Request,
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.OPS_ADMIN)),
) -> dict:
    """Stop the analytical lane without a deploy.

    New jobs and bounded reads are refused immediately; the request path's
    precomputed reads keep working, which is the point of a kill switch that
    only kills the expensive half.
    """
    now = datetime.now(timezone.utc)
    value = f"{'1' if body.paused else '0'}|{body.reason}"
    ops_repo.set_setting(
        state.db, ops_repo.SETTING_KILL_SWITCH, value, actor=principal.user_id, now=now
    )
    state.admission._kill_switch.invalidate() if state.admission._kill_switch else None
    audit_sink(request, state, principal).record(
        action="ops:kill_switch",
        resource_type="setting",
        resource_id=ops_repo.SETTING_KILL_SWITCH,
        outcome="paused" if body.paused else "resumed",
        detail={"reason": body.reason},
    )
    return {"paused": body.paused, "reason": body.reason, "lane": state.admission.snapshot()}
