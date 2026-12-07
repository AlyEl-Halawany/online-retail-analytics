"""Customer-level reads. Every one of them is scoped, and every one is audited.

This module is the chokepoint. A route cannot return customer data without
coming through here, and here there are exactly two gates:

``scope.require_customer_level``
    An Executive gets a :class:`~auth.roles.ScopeViolation` before a single row
    is read, not after.

``scope.allows_segments``
    A segment-scoped caller gets a :class:`NotFound` for a customer outside
    their segments. Not a 403: a 403 would confirm the customer exists, which is
    the thing the scope is meant to withhold.

The audit row is written inside these functions, in both directions: a view is
recorded, and so is a refusal.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Iterable

from auth.roles import Action, Scope, ScopeViolation

from ..db.store import Db, as_date, as_utc
from . import Conflict, NotFound
from .audit import AuditSink
from . import clv as clv_repo
from . import ops

IDENTITY_STATUS_SINGLE = "single"
IDENTITY_STATUS_LINKED = "linked"
IDENTITY_STATUS_PROPOSED = "proposed_link"
IDENTITY_STATUS_UNATTRIBUTED = "unattributed"

UNATTRIBUTED_ID = "cid_unattributed"


def surrogate_id(source_customer_key: str) -> str:
    """The one place a source key becomes a customer id.

    The warehouse keys customers by the retailer's own ``Customer ID``. The app
    tier keys them by a surrogate, because one person can hold two source keys
    and because a source key is not ours to join on. Every writer goes through
    here so the two id spaces cannot drift apart: a score written under a
    different id from its profile is a customer whose page silently goes blank.
    Idempotent, so it is safe to apply to a value that is already a surrogate.
    """
    key = str(source_customer_key)
    return key if key.startswith("cid_") else f"cid_{key}"


def _money(value: Any) -> str | None:
    if value is None:
        return None
    return str(Decimal(str(value)).quantize(Decimal("0.0001")))


def identity(db: Db, customer_id: str) -> dict | None:
    row = db.one(
        "SELECT customer_id, source_system, source_customer_key, country, status "
        "FROM customer_identity WHERE customer_id = " + db.placeholder,
        [customer_id],
    )
    return row


def source_keys(db: Db, customer_ids: Iterable[str]) -> list[str]:
    ids = list(customer_ids)
    if not ids:
        return []
    placeholders = ", ".join([db.placeholder] * len(ids))
    rows = db.query(
        "SELECT source_customer_key FROM customer_identity WHERE customer_id IN ("
        + placeholders
        + ")",
        ids,
    )
    return [row["source_customer_key"] for row in rows]


def links_for(db: Db, customer_id: str) -> list[dict]:
    rows = db.query(
        "SELECT link_id, customer_id, other_customer_id, method, confidence, status, "
        "evidence, asserted_by, asserted_at, reviewed_by, reviewed_at FROM identity_link "
        "WHERE customer_id = " + db.placeholder + " OR other_customer_id = " + db.placeholder
        + " ORDER BY asserted_at",
        [customer_id, customer_id],
    )
    out = []
    for row in rows:
        other = (
            row["other_customer_id"]
            if row["customer_id"] == customer_id
            else row["customer_id"]
        )
        out.append(
            {
                "link_id": row["link_id"],
                "other_customer_id": other,
                "method": row["method"],
                "confidence": row["confidence"],
                "status": row["status"],
                "evidence": row["evidence"],
                "asserted_by": row["asserted_by"],
                "asserted_at": as_utc(row["asserted_at"]),
                "reviewed_by": row["reviewed_by"],
                "reviewed_at": as_utc(row["reviewed_at"]),
            }
        )
    return out


def linked_customer_ids(db: Db, customer_id: str, *, statuses: tuple[str, ...] = ("confirmed",)) -> list[str]:
    return [link["other_customer_id"] for link in links_for(db, customer_id) if link["status"] in statuses]


def profile(db: Db, customer_id: str) -> dict | None:
    row = db.one(
        "SELECT customer_id, as_of, country, first_order_date, last_order_date, "
        "recency_days, frequency_orders, monetary_net, units, distinct_products, "
        "active_months, avg_order_value, return_rate, feature_set_version, run_id, "
        "computed_at FROM customer_profile WHERE customer_id = " + db.placeholder,
        [customer_id],
    )
    if row is None:
        return None
    for key in ("monetary_net", "avg_order_value"):
        row[key] = _money(row[key])
    for key in ("first_order_date", "last_order_date", "as_of"):
        row[key] = as_date(row[key])
    row["computed_at"] = as_utc(row["computed_at"])
    return row


def scores(db: Db, customer_id: str) -> list[dict]:
    """The latest score per metric and model version.

    Ordered by as_of descending and de-duplicated in Python rather than with a
    correlated subquery: two metrics can legitimately come from two runs, and a
    single "latest as_of" would silently drop one of them.
    """
    rows = db.query(
        "SELECT customer_id, metric, as_of, model_version, value, percentile, unit, "
        "source, feature_set_version, run_id, computed_at FROM customer_score "
        "WHERE customer_id = " + db.placeholder + " ORDER BY as_of DESC, metric",
        [customer_id],
    )
    seen: set[tuple[str, str]] = set()
    out = []
    for row in rows:
        key = (row["metric"], row["model_version"])
        if key in seen:
            continue
        seen.add(key)
        row["as_of"] = as_date(row["as_of"])
        row["computed_at"] = as_utc(row["computed_at"])
        row["value"] = None if row["value"] is None else float(row["value"])
        out.append(row)
    return out


def segments(db: Db, customer_id: str) -> list[dict]:
    rows = db.query(
        "SELECT customer_id, segment, segment_version, as_of, entered_at, is_current, run_id "
        "FROM segment_membership WHERE customer_id = " + db.placeholder
        + " AND is_current = " + db.placeholder + " ORDER BY as_of DESC",
        [customer_id, True],
    )
    seen: set[str] = set()
    out = []
    for row in rows:
        if row["segment"] in seen:
            continue
        seen.add(row["segment"])
        row["as_of"] = as_date(row["as_of"])
        row["entered_at"] = as_date(row["entered_at"])
        out.append(row)
    return out


def recent_activity(db: Db, customer_id: str, limit: int = 20) -> list[dict]:
    rows = db.query(
        "SELECT customer_id, seq, fact_id, invoice_no, business_date, fact_kind, "
        "stock_code, description, quantity, line_revenue FROM customer_recent_activity "
        "WHERE customer_id = " + db.placeholder + " ORDER BY seq LIMIT "
        + db.placeholder,
        [customer_id, int(limit)],
    )
    for row in rows:
        row["business_date"] = as_date(row["business_date"])
        row["line_revenue"] = _money(row["line_revenue"])
    return rows


def _identity_block(db: Db, customer_id: str) -> dict:
    row = identity(db, customer_id)
    if row is None:
        raise NotFound("customer", customer_id)
    links = links_for(db, customer_id)
    confirmed = [link for link in links if link["status"] == "confirmed"]
    proposed = [link for link in links if link["status"] == "proposed"]
    if row["status"] == "unattributed":
        status = IDENTITY_STATUS_UNATTRIBUTED
        note = (
            "This is the unattributed bucket: demand that carries no customer key. "
            "It has revenue and no identity, so it has no scores and no segments."
        )
    elif confirmed:
        status = IDENTITY_STATUS_LINKED
        note = (
            "This customer has confirmed links to other customer identities. The "
            "identities are shown side by side and are not merged: each keeps its "
            "own transactions, scores and segment. Ask for include_linked=true to "
            "see an explicit sum, which is labelled as one."
        )
    elif proposed:
        status = IDENTITY_STATUS_PROPOSED
        note = (
            "A link to another identity has been proposed and not confirmed. Nothing "
            "here uses it: the numbers below are for this identity alone."
        )
    else:
        status = IDENTITY_STATUS_SINGLE
        note = "One source identity. No link to another identity is asserted."

    identities = [
        {
            "customer_id": row["customer_id"],
            "source_system": row["source_system"],
            "source_customer_key": row["source_customer_key"],
            "country": row["country"],
            "status": row["status"],
        }
    ]
    for link in confirmed + proposed:
        other = identity(db, link["other_customer_id"])
        if other is None:
            continue
        identities.append(
            {
                "customer_id": other["customer_id"],
                "source_system": other["source_system"],
                "source_customer_key": other["source_customer_key"],
                "country": other["country"],
                "status": other["status"],
                "link_status": link["status"],
            }
        )
    return {
        "customer_id": customer_id,
        "identity_status": status,
        "is_merged": False,
        "identities": identities,
        "links": links,
        "note": note,
    }


def read_customer_360(
    db: Db,
    *,
    customer_id: str,
    scope: Scope,
    audit: AuditSink,
    include_linked: bool = False,
    recent_limit: int = 20,
    sla_hours: dict[str, float] | None = None,
    now: datetime | None = None,
    recommend=None,
) -> dict:
    """The 360 contract: identity, profile, scores, segments, activity, next action.

    Every number in the response is paired with the basis that produced it, so
    the UI can say how old it is without a second call. Nothing here computes
    anything: it reads five precomputed tables and one freshness row per table.
    """
    clock = now or datetime.now(timezone.utc)
    scope.require_customer_level("the customer 360")
    record = identity(db, customer_id)
    if record is None:
        audit.record(
            action=Action.CUSTOMER_READ.value,
            resource_type="customer",
            resource_id=customer_id,
            outcome="not_found",
        )
        raise NotFound("customer", customer_id)

    customer_segments = segments(db, customer_id)
    if not scope.allows_segments([row["segment"] for row in customer_segments]):
        audit.record(
            action=Action.CUSTOMER_READ.value,
            resource_type="customer",
            resource_id=customer_id,
            outcome="denied",
            reason="segment_out_of_scope",
        )
        raise NotFound("customer", customer_id)

    basis = ops.basis(
        db,
        datasets=["customer_profile", "customer_score"],
        now=clock,
        sla_hours=sla_hours,
    )
    identity_block = _identity_block(db, customer_id)
    profile_row = profile(db, customer_id)
    score_rows = scores(db, customer_id)
    activity = recent_activity(db, customer_id, recent_limit)

    # A stale score snapshot does not get hidden and does not get relabelled as
    # fresh: it is shown with its age, the response says it is stale, and the
    # recommendation is computed from the rule-based segment, which is the part
    # that does not depend on a model.
    stale = basis["stale"]
    segment_names = [row["segment"] for row in customer_segments]
    next_action = None
    if recommend is not None:
        next_action = recommend(
            segment=segment_names[0] if segment_names else None,
            scores=score_rows,
            profile=profile_row,
            stale=stale,
            basis=basis,
        )

    linked_block = None
    if include_linked and identity_block["identity_status"] == IDENTITY_STATUS_LINKED:
        linked_ids = [entry["customer_id"] for entry in identity_block["identities"]]
        per_identity = []
        for linked_id in linked_ids:
            linked_profile = profile(db, linked_id)
            per_identity.append(
                {
                    "customer_id": linked_id,
                    "profile": linked_profile,
                    "scores": scores(db, linked_id),
                    "segments": [row["segment"] for row in segments(db, linked_id)],
                }
            )
        combined = {
            "aggregation": "explicit_sum_of_identities",
            "identities": per_identity,
            "monetary_net": _money(
                sum(
                    Decimal(entry["profile"]["monetary_net"])
                    for entry in per_identity
                    if entry["profile"] and entry["profile"]["monetary_net"]
                )
            ),
            "caveat": (
                "This total adds separate customer identities. It is not a merged "
                "customer record and must not be written back as one."
            ),
        }
        linked_block = combined

    audit.record(
        action=Action.CUSTOMER_READ.value,
        resource_type="customer",
        resource_id=customer_id,
        outcome="allowed",
        as_of=basis["as_of"],
        detail={
            "identity_status": identity_block["identity_status"],
            "include_linked": include_linked,
            "scores_returned": len(score_rows),
            "segments": segment_names,
            "stale": stale,
        },
    )
    return {
        "customer_id": customer_id,
        "identity": identity_block,
        "profile": profile_row,
        "scores": score_rows,
        "segments": customer_segments,
        "transactions": {
            "items": activity,
            "limit": recent_limit,
            "source": "precomputed_recent_window",
            "full_history_endpoint": f"/customers/{customer_id}/transactions",
            "note": (
                "The last lines from the nightly run, not a live scan. The full "
                "history is a separate endpoint with its own row cap."
            ),
        },
        "recommended_next_action": next_action,
        "clv": clv_repo.customer(db, customer_id),
        "linked_totals": linked_block,
        "basis": basis,
    }


def segment_of(db: Db, customer_id: str) -> str | None:
    rows = segments(db, customer_id)
    return rows[0]["segment"] if rows else None


def write_identity(
    db: Db,
    *,
    customer_id: str,
    source_system: str,
    source_customer_key: str,
    country: str | None,
    status: str = "active",
    now: datetime,
) -> None:
    db.execute(
        "INSERT INTO customer_identity (customer_id, source_system, source_customer_key, "
        "country, status, created_at) VALUES ("
        + ", ".join([db.placeholder] * 6)
        + ")",
        [customer_id, source_system, source_customer_key, country, status, now],
    )


def write_link(
    db: Db,
    *,
    link_id: str,
    customer_id: str,
    other_customer_id: str,
    method: str,
    status: str,
    evidence: str,
    asserted_by: str | None,
    confidence: float | None,
    now: datetime,
) -> None:
    """Store a link with its two ids in a canonical order.

    The pair is sorted so one assertion cannot be stored twice in two
    directions, which is how an identity graph grows a duplicate edge.
    """
    first, second = sorted((customer_id, other_customer_id))
    existing = db.one(
        "SELECT link_id, status FROM identity_link WHERE customer_id = " + db.placeholder
        + " AND other_customer_id = " + db.placeholder,
        [first, second],
    )
    if existing is not None:
        raise Conflict(
            f"a link between {first} and {second} already exists "
            f"(status {existing['status']}); update that one instead"
        )
    reviewed = status in {"confirmed", "rejected"}
    db.execute(
        "INSERT INTO identity_link (link_id, customer_id, other_customer_id, method, "
        "confidence, status, evidence, asserted_by, asserted_at, reviewed_by, reviewed_at) "
        "VALUES (" + ", ".join([db.placeholder] * 11) + ")",
        [
            link_id,
            first,
            second,
            method,
            confidence,
            status,
            evidence,
            asserted_by,
            now,
            asserted_by if reviewed else None,
            now if reviewed else None,
        ],
    )
