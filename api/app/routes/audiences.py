"""Saved audiences and campaign simulation.

An audience is a rule with an anchor, so the routes are small: create it, list
it, read it with its drift, read its stored members, and simulate an offer
against it. Nothing here evaluates a rule against the fact table; the rule runs
over the precomputed read models in the repository.

The list and the view are aggregates of a saved object; the member list is
customer rows and takes the customer scope and an audit row. A segment-scoped
manager sees the audience and only the members inside their segments, with the
withheld count said out loud rather than silently dropped.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from api.repositories import audiences as audiences_repo
from api.repositories import simulation as simulation_repo
from auth.roles import Action, Principal

from ..deps import AppState, audit_sink, get_state, require
from ..errors import ApiError
from ..schemas import (
    AudienceList,
    AudienceMembers,
    AudienceRow,
    AudienceView,
    SimulationHistory,
    SimulationResult,
)

router = APIRouter(tags=["audiences"])

AGGREGATE = {"x-data-level": "aggregate"}
CUSTOMER_LEVEL = {"x-data-level": "customer"}


class AudienceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    rule: dict[str, Any]
    state: Literal["pinned", "editable"] = "pinned"


class SimulationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channel: str
    offer: dict[str, Any]


def _view(db, audience, principal: Principal, request: Request, state: AppState) -> dict:
    return audiences_repo.view(
        db,
        audience,
        scope=principal.scope,
        audit=audit_sink(request, state, principal),
    )


@router.get("/audiences", response_model=AudienceList, openapi_extra=AGGREGATE)
def list_audiences(
    limit: int = Query(50, ge=1, le=200),
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.AUDIENCE_READ)),
) -> AudienceList:
    rows = audiences_repo.list_audiences(state.db, limit=limit)
    return AudienceList(
        audiences=[AudienceRow.model_validate(row) for row in rows], count=len(rows)
    )


@router.post("/audiences", response_model=AudienceView, status_code=201, openapi_extra=AGGREGATE)
def create_audience(
    body: AudienceCreate,
    request: Request,
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.AUDIENCE_WRITE)),
) -> AudienceView:
    try:
        rule = audiences_repo.normalise_rule(body.rule)
    except ValueError as exc:
        raise ApiError(422, "validation_error", str(exc), detail={"field": "rule"}) from exc
    try:
        audience = audiences_repo.create(
            state.db,
            name=body.name.strip(),
            rule=rule,
            state=body.state,
            scope=principal.scope,
            audit=audit_sink(request, state, principal),
            created_by=principal.user_id,
        )
    except ValueError as exc:
        raise ApiError(422, "validation_error", str(exc), detail={"field": "rule"}) from exc
    return AudienceView.model_validate(_view(state.db, audience, principal, request, state))


@router.get("/audiences/{audience_id}", response_model=AudienceView, openapi_extra=AGGREGATE)
def get_audience(
    audience_id: str,
    request: Request,
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.AUDIENCE_READ)),
) -> AudienceView:
    audience = audiences_repo.get(state.db, audience_id)
    return AudienceView.model_validate(_view(state.db, audience, principal, request, state))


@router.get(
    "/audiences/{audience_id}/members",
    response_model=AudienceMembers,
    openapi_extra=CUSTOMER_LEVEL,
)
def audience_members(
    audience_id: str,
    request: Request,
    limit: int = Query(100, ge=1, le=1000),
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.AUDIENCE_READ)),
) -> AudienceMembers:
    audience = audiences_repo.get(state.db, audience_id)
    body = audiences_repo.members(
        state.db,
        audience,
        scope=principal.scope,
        audit=audit_sink(request, state, principal),
        limit=limit,
    )
    return AudienceMembers.model_validate(body)


@router.post(
    "/audiences/{audience_id}/simulate",
    response_model=SimulationResult,
    openapi_extra=AGGREGATE,
)
def simulate_campaign(
    audience_id: str,
    body: SimulationRequest,
    request: Request,
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.SIMULATION_RUN)),
) -> SimulationResult:
    audience = audiences_repo.get(state.db, audience_id)
    try:
        result = simulation_repo.simulate(
            state.db,
            audience=audience,
            channel=body.channel,
            offer=body.offer,
            scope=principal.scope,
            audit=audit_sink(request, state, principal),
            requested_by=principal.user_id,
        )
    except ValueError as exc:
        raise ApiError(422, "validation_error", str(exc)) from exc
    return SimulationResult.model_validate(result)


@router.get(
    "/audiences/{audience_id}/simulations",
    response_model=SimulationHistory,
    openapi_extra=AGGREGATE,
)
def simulation_history(
    audience_id: str,
    limit: int = Query(20, ge=1, le=100),
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.SIMULATION_RUN)),
) -> SimulationHistory:
    audiences_repo.get(state.db, audience_id)
    rows = simulation_repo.history(state.db, audience_id, limit=limit)
    return SimulationHistory(simulations=rows, count=len(rows))
