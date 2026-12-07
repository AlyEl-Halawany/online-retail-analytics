"""Watchlists: a named set of customers, why they are on it, and since when.

Small on purpose. The value is not the storage, it is that a watchlist is
somebody's judgement written down: a name, a reason, who added whom, and when.
The reason is required at creation and the per-customer note is optional,
because "why is this customer on the list" is the question that gets asked and
"we were watching them" is not an answer.

Watchlists hold customer rows, so they take the customer scope and write an
audit row for every read and every change, exactly like the 360. A
segment-scoped manager can only add a customer inside their segments, and gets a
404 for one outside them.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from auth.roles import Action, Scope

from ..db.store import Db, as_utc
from . import Conflict, NotFound
from .audit import AuditSink
from . import ops
from .customers import identity, segments as customer_segments


def _row(row: dict | None) -> dict | None:
    if row is None:
        return None
    out = dict(row)
    for key in ("created_at", "updated_at", "added_at"):
        if key in out:
            out[key] = as_utc(out.get(key))
    return out


def create(
    db: Db,
    *,
    name: str,
    reason: str,
    scope: Scope,
    audit: AuditSink,
    created_by: str,
    now: datetime | None = None,
) -> dict:
    clock = now or datetime.now(timezone.utc)
    scope.require_customer_level("a watchlist")
    watchlist_id = f"wl-{uuid.uuid4().hex[:16]}"
    db.execute(
        "INSERT INTO watchlist (watchlist_id, name, reason, created_by, created_at, updated_at) "
        "VALUES (" + ", ".join([db.placeholder] * 6) + ")",
        [watchlist_id, name, reason, created_by, clock, clock],
    )
    audit.record(
        action=Action.WATCHLIST_WRITE.value,
        resource_type="watchlist",
        resource_id=watchlist_id,
        outcome="created",
        detail={"name": name},
    )
    return get(db, watchlist_id)


def get(db: Db, watchlist_id: str) -> dict:
    row = _row(db.one("SELECT * FROM watchlist WHERE watchlist_id = " + db.placeholder, [watchlist_id]))
    if row is None:
        raise NotFound("watchlist", watchlist_id)
    return row


def list_watchlists(db: Db, *, scope: Scope, limit: int = 50) -> list[dict]:
    scope.require_customer_level("watchlists")
    rows = db.query(
        "SELECT w.watchlist_id, w.name, w.reason, w.created_by, w.created_at, w.updated_at, "
        "(SELECT count(*) FROM watchlist_member m WHERE m.watchlist_id = w.watchlist_id) "
        "AS member_count FROM watchlist w ORDER BY w.created_at DESC LIMIT " + db.placeholder,
        [int(limit)],
    )
    out = []
    for row in rows:
        entry = _row(row)
        entry["member_count"] = int(entry["member_count"] or 0)
        out.append(entry)
    return out


def members(db: Db, watchlist: dict, *, scope: Scope, audit: AuditSink, limit: int = 200) -> dict:
    scope.require_customer_level("watchlist membership")
    rows = db.query(
        "SELECT customer_id, note, added_by, added_at FROM watchlist_member "
        "WHERE watchlist_id = " + db.placeholder + " ORDER BY added_at DESC, customer_id LIMIT "
        + db.placeholder,
        [watchlist["watchlist_id"], int(limit) + 1],
    )
    visible = []
    withheld = 0
    for row in rows:
        entry = _row(row)
        entry_segments = [s["segment"] for s in customer_segments(db, entry["customer_id"])]
        if not scope.allows_segments(entry_segments):
            withheld += 1
            continue
        entry["segments"] = entry_segments
        visible.append(entry)
    truncated = len(visible) > limit
    visible = visible[:limit]
    basis = ops.basis(
        db,
        datasets=["customer_profile", "segment_daily"],
        now=datetime.now(timezone.utc),
    )
    audit.record(
        action=Action.WATCHLIST_READ.value,
        resource_type="watchlist",
        resource_id=watchlist["watchlist_id"],
        outcome="allowed",
        detail={"rows_returned": len(visible), "withheld_out_of_scope": withheld},
    )
    return {
        "watchlist_id": watchlist["watchlist_id"],
        "name": watchlist["name"],
        "reason": watchlist["reason"],
        "items": visible,
        "count": len(visible),
        "withheld_out_of_scope": withheld,
        "truncated": truncated,
        "basis": basis,
    }


def add_member(
    db: Db,
    *,
    watchlist: dict,
    customer_id: str,
    note: str | None,
    scope: Scope,
    audit: AuditSink,
    added_by: str,
    now: datetime | None = None,
) -> dict:
    clock = now or datetime.now(timezone.utc)
    scope.require_customer_level("a watchlist")
    record = identity(db, customer_id)
    if record is None:
        audit.record(
            action=Action.WATCHLIST_WRITE.value,
            resource_type="watchlist",
            resource_id=watchlist["watchlist_id"],
            outcome="not_found",
            detail={"customer_id": customer_id},
        )
        raise NotFound("customer", customer_id)
    entry_segments = [s["segment"] for s in customer_segments(db, customer_id)]
    if not scope.allows_segments(entry_segments):
        audit.record(
            action=Action.WATCHLIST_WRITE.value,
            resource_type="watchlist",
            resource_id=watchlist["watchlist_id"],
            outcome="denied",
            reason="segment_out_of_scope",
            detail={"customer_id": customer_id},
        )
        raise NotFound("customer", customer_id)
    existing = db.one(
        "SELECT customer_id FROM watchlist_member WHERE watchlist_id = "
        + db.placeholder + " AND customer_id = " + db.placeholder,
        [watchlist["watchlist_id"], customer_id],
    )
    if existing is not None:
        raise Conflict(f"{customer_id} is already on this watchlist")
    db.execute(
        "INSERT INTO watchlist_member (watchlist_id, customer_id, note, added_by, added_at) "
        "VALUES (" + ", ".join([db.placeholder] * 5) + ")",
        [watchlist["watchlist_id"], customer_id, note, added_by, clock],
    )
    db.execute(
        "UPDATE watchlist SET updated_at = " + db.placeholder + " WHERE watchlist_id = "
        + db.placeholder,
        [clock, watchlist["watchlist_id"]],
    )
    audit.record(
        action=Action.WATCHLIST_WRITE.value,
        resource_type="watchlist",
        resource_id=watchlist["watchlist_id"],
        outcome="member_added",
        detail={"customer_id": customer_id},
    )
    return {"watchlist_id": watchlist["watchlist_id"], "customer_id": customer_id, "added_at": clock}


def remove_member(
    db: Db,
    *,
    watchlist: dict,
    customer_id: str,
    scope: Scope,
    audit: AuditSink,
    now: datetime | None = None,
) -> dict:
    clock = now or datetime.now(timezone.utc)
    scope.require_customer_level("a watchlist")
    existing = db.one(
        "SELECT customer_id FROM watchlist_member WHERE watchlist_id = "
        + db.placeholder + " AND customer_id = " + db.placeholder,
        [watchlist["watchlist_id"], customer_id],
    )
    if existing is None:
        raise NotFound("watchlist member", customer_id)
    db.execute(
        "DELETE FROM watchlist_member WHERE watchlist_id = " + db.placeholder
        + " AND customer_id = " + db.placeholder,
        [watchlist["watchlist_id"], customer_id],
    )
    db.execute(
        "UPDATE watchlist SET updated_at = " + db.placeholder + " WHERE watchlist_id = "
        + db.placeholder,
        [clock, watchlist["watchlist_id"]],
    )
    audit.record(
        action=Action.WATCHLIST_WRITE.value,
        resource_type="watchlist",
        resource_id=watchlist["watchlist_id"],
        outcome="member_removed",
        detail={"customer_id": customer_id},
    )
    return {"watchlist_id": watchlist["watchlist_id"], "customer_id": customer_id, "removed": True}
