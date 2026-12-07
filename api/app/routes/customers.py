"""Customer-level endpoints: the 360, the full history, and identity links.

The 360 is the contract the frontend is built against. It is assembled entirely
from precomputed tables, so it stays a set of primary-key reads while an analyst
runs a rescore in another process.

The full transaction history is the one analytical read on this path. It is
bounded three ways (the caller's ``limit``, the role's row cap and the role's
deadline) and it is admitted by a slot that is separate from the job lane, so a
saturated lane refuses it in milliseconds instead of holding the request open.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from api.guard.limits import limits_for
from api.repositories import NotFound
from api.repositories import customers as customers_repo
from api.repositories import facts as facts_repo
from api.repositories import ops as ops_repo
from auth.roles import Action, Principal, Scope

from .. import recommendations
from ..deps import AppState, audit_sink, get_state, require
from ..errors import ApiError
from ..schemas import Customer360, TransactionPage

router = APIRouter(prefix="/customers", tags=["customers"])

CUSTOMER_LEVEL = {"x-data-level": "customer"}


def _basis(db, settings, now: datetime) -> dict:
    return ops_repo.basis(
        db,
        datasets=["customer_profile", "customer_score"],
        now=now,
        sla_hours=settings.freshness_sla_hours,
    )


@router.get(
    "/{customer_id}/360",
    response_model=Customer360,
    openapi_extra=CUSTOMER_LEVEL,
    summary="Customer 360: identity, scores, segments, recent activity, next action",
)
def customer_360(
    customer_id: str,
    request: Request,
    include_linked: bool = Query(
        False,
        description=(
            "Include an explicit, labelled sum across confirmed identity links. "
            "Identities are never merged; this only adds a block beside them."
        ),
    ),
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.CUSTOMER_READ)),
) -> Customer360:
    payload = customers_repo.read_customer_360(
        state.db,
        customer_id=customer_id,
        scope=principal.scope,
        audit=audit_sink(request, state, principal),
        include_linked=include_linked,
        sla_hours=state.settings.freshness_sla_hours,
        now=datetime.now(timezone.utc),
        recommend=recommendations.recommend,
    )
    return Customer360.model_validate(payload)


@router.get(
    "/{customer_id}/transactions",
    response_model=TransactionPage,
    openapi_extra=CUSTOMER_LEVEL,
    summary="Full transaction history for one customer, bounded by the role's limits",
)
def customer_transactions(
    customer_id: str,
    request: Request,
    limit: int = Query(50, ge=1, le=500),
    include_linked: bool = Query(False),
    include_credits: bool = Query(True),
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.CUSTOMER_TRANSACTIONS)),
) -> TransactionPage:
    scope: Scope = principal.scope
    scope.require_customer_level("transaction history")
    limits = limits_for(principal.role)
    now = datetime.now(timezone.utc)

    if customers_repo.identity(state.db, customer_id) is None:
        audit_sink(request, state, principal).record(
            action=Action.CUSTOMER_TRANSACTIONS.value,
            resource_type="customer",
            resource_id=customer_id,
            outcome="not_found",
        )
        raise NotFound("customer", customer_id)
    member_segments = [row["segment"] for row in customers_repo.segments(state.db, customer_id)]
    if not scope.allows_segments(member_segments):
        audit_sink(request, state, principal).record(
            action=Action.CUSTOMER_TRANSACTIONS.value,
            resource_type="customer",
            resource_id=customer_id,
            outcome="denied",
            reason="segment_out_of_scope",
        )
        raise NotFound("customer", customer_id)

    ids = [customer_id]
    if include_linked:
        ids += customers_repo.linked_customer_ids(state.db, customer_id)
    keys = customers_repo.source_keys(state.db, ids)

    # Admission before work: over the limit is a 429 in milliseconds, not a
    # request that waits for a slot and then times out at the proxy.
    ticket = state.admission.acquire_interactive(principal.role)
    try:
        result = facts_repo.transactions(
            state.settings.paths(),
            customer_keys=keys,
            limit=limit,
            timeout_seconds=limits.interactive_timeout_ms / 1000.0,
            row_cap=limits.row_cap,
            include_credits=include_credits,
        )
    finally:
        ticket.release()

    items = [
        {
            "fact_id": row[0],
            "invoice_no": row[1],
            "business_date": row[2],
            "fact_kind": row[3],
            "stock_code": row[4],
            "description": row[5],
            "quantity": row[6],
            "line_revenue": None if row[7] is None else str(row[7]),
            "customer_key": row[8],
        }
        for row in result.rows
    ]
    audit_sink(request, state, principal).record(
        action=Action.CUSTOMER_TRANSACTIONS.value,
        resource_type="customer",
        resource_id=customer_id,
        outcome="allowed",
        detail={
            "rows_returned": len(items),
            "include_linked": include_linked,
            "identity_count": len(ids),
        },
    )
    return TransactionPage(
        customer_id=customer_id,
        items=items,
        limit=limit,
        row_cap=limits.row_cap,
        truncated=result.truncated,
        duration_ms=result.duration_ms,
        include_linked=include_linked,
        basis=_basis(state.db, state.settings, now),
        note=(
            "Read from the fact table under the interactive lane's deadline and row "
            "cap. A wide or slow read is refused with a pointer to POST /jobs rather "
            "than holding the request open."
        ),
    )


class LinkRequest(BaseModel):
    other_customer_id: str
    method: str = Field(
        "operator_asserted", description="exact_key | operator_asserted | probabilistic"
    )
    status: str = Field("proposed", description="proposed | confirmed | rejected")
    evidence: str = Field(..., min_length=3, description="what the link is based on")
    confidence: float | None = None


@router.post(
    "/{customer_id}/links",
    openapi_extra={"x-data-level": "none"},
    summary="Assert a link between two customer identities (never a merge)",
)
def create_link(
    customer_id: str,
    body: LinkRequest,
    request: Request,
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.OPS_ADMIN)),
) -> dict:
    """Record that two identities may be the same person.

    Nothing is merged and nothing is rewritten. A ``confirmed`` link changes what
    the 360 *shows*; it never changes what a score or a transaction belongs to.
    """
    now = datetime.now(timezone.utc)
    for candidate in (customer_id, body.other_customer_id):
        if customers_repo.identity(state.db, candidate) is None:
            raise NotFound("customer", candidate)
    if customer_id == body.other_customer_id:
        raise ApiError(422, "validation_error", "a customer cannot be linked to itself")
    if body.status not in {"proposed", "confirmed", "rejected"}:
        raise ApiError(422, "validation_error", f"unknown link status {body.status!r}")
    link_id = f"link-{uuid.uuid4().hex[:16]}"
    customers_repo.write_link(
        state.db,
        link_id=link_id,
        customer_id=customer_id,
        other_customer_id=body.other_customer_id,
        method=body.method,
        status=body.status,
        evidence=body.evidence,
        asserted_by=principal.user_id,
        confidence=body.confidence,
        now=now,
    )
    audit_sink(request, state, principal).record(
        action="identity:link",
        resource_type="customer",
        resource_id=customer_id,
        outcome="allowed",
        detail={
            "link_id": link_id,
            "other_customer_id": body.other_customer_id,
            "method": body.method,
            "status": body.status,
        },
    )
    return {"link_id": link_id, "status": body.status, "is_merged": False}
