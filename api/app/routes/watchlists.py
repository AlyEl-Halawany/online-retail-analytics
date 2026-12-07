"""Watchlists: a named set of customers, with a reason.

Reads and writes both take the customer scope, and every one of them writes an
audit row: a watchlist is a person deciding to keep an eye on another person,
which is exactly the kind of decision a privacy log exists to record.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from api.repositories import watchlists as watchlists_repo
from auth.roles import Action, Principal

from ..deps import AppState, audit_sink, get_state, require
from ..schemas import WatchlistList, WatchlistMemberAck, WatchlistMembers, WatchlistRow

router = APIRouter(tags=["watchlists"])

CUSTOMER_LEVEL = {"x-data-level": "customer"}
AGGREGATE = {"x-data-level": "aggregate"}


class WatchlistCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    reason: str = Field(min_length=1, max_length=500)


class WatchlistMemberAdd(BaseModel):
    model_config = ConfigDict(extra="forbid")

    customer_id: str = Field(min_length=1)
    note: str | None = Field(default=None, max_length=500)


@router.get("/watchlists", response_model=WatchlistList, openapi_extra=AGGREGATE)
def list_watchlists(
    limit: int = Query(50, ge=1, le=200),
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.WATCHLIST_READ)),
) -> WatchlistList:
    rows = watchlists_repo.list_watchlists(state.db, scope=principal.scope, limit=limit)
    return WatchlistList(
        watchlists=[WatchlistRow.model_validate(row) for row in rows], count=len(rows)
    )


@router.post(
    "/watchlists", response_model=WatchlistRow, status_code=201, openapi_extra=AGGREGATE
)
def create_watchlist(
    body: WatchlistCreate,
    request: Request,
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.WATCHLIST_WRITE)),
) -> WatchlistRow:
    row = watchlists_repo.create(
        state.db,
        name=body.name.strip(),
        reason=body.reason.strip(),
        scope=principal.scope,
        audit=audit_sink(request, state, principal),
        created_by=principal.user_id,
    )
    return WatchlistRow.model_validate(row)


@router.get(
    "/watchlists/{watchlist_id}/members",
    response_model=WatchlistMembers,
    openapi_extra=CUSTOMER_LEVEL,
)
def watchlist_members(
    watchlist_id: str,
    request: Request,
    limit: int = Query(200, ge=1, le=1000),
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.WATCHLIST_READ)),
) -> WatchlistMembers:
    watchlist = watchlists_repo.get(state.db, watchlist_id)
    body = watchlists_repo.members(
        state.db,
        watchlist,
        scope=principal.scope,
        audit=audit_sink(request, state, principal),
        limit=limit,
    )
    return WatchlistMembers.model_validate(body)


@router.post(
    "/watchlists/{watchlist_id}/members",
    response_model=WatchlistMemberAck,
    status_code=201,
    openapi_extra=AGGREGATE,
)
def add_watchlist_member(
    watchlist_id: str,
    body: WatchlistMemberAdd,
    request: Request,
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.WATCHLIST_WRITE)),
) -> WatchlistMemberAck:
    watchlist = watchlists_repo.get(state.db, watchlist_id)
    return WatchlistMemberAck.model_validate(watchlists_repo.add_member(
        state.db,
        watchlist=watchlist,
        customer_id=body.customer_id,
        note=body.note,
        scope=principal.scope,
        audit=audit_sink(request, state, principal),
        added_by=principal.user_id,
    ))


@router.delete(
    "/watchlists/{watchlist_id}/members/{customer_id}",
    response_model=WatchlistMemberAck,
    openapi_extra=AGGREGATE,
)
def remove_watchlist_member(
    watchlist_id: str,
    customer_id: str,
    request: Request,
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.WATCHLIST_WRITE)),
) -> WatchlistMemberAck:
    watchlist = watchlists_repo.get(state.db, watchlist_id)
    return WatchlistMemberAck.model_validate(watchlists_repo.remove_member(
        state.db,
        watchlist=watchlist,
        customer_id=customer_id,
        scope=principal.scope,
        audit=audit_sink(request, state, principal),
    ))
