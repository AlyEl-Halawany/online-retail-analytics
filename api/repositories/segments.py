"""Segment and cohort reads.

The summary and the cohort are aggregates: no audit row, no customer rows, so
an Executive may read them. The member list is customer-level, so it takes the
scope and writes an audit row, exactly like the 360.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

from auth.roles import Action, Scope

from ..db.store import Db, as_date, as_utc
from .audit import AuditSink


def latest_as_of(db: Db, table: str = "segment_daily") -> date | None:
    value = db.scalar(f"SELECT max(as_of) FROM {table}")
    return as_date(value)


def latest_segment_version(db: Db, as_of: date | None = None) -> str | None:
    if as_of is None:
        as_of = latest_as_of(db)
    if as_of is None:
        return None
    return db.scalar(
        "SELECT max(segment_version) FROM segment_daily WHERE as_of = " + db.placeholder,
        [as_of],
    )


def summary(db: Db, *, as_of: date | None = None, segment_version: str | None = None) -> list[dict]:
    as_of = as_of or latest_as_of(db)
    if as_of is None:
        return []
    segment_version = segment_version or latest_segment_version(db, as_of)
    rows = db.query(
        "SELECT as_of, segment_version, segment, customers, revenue_net, avg_order_value, "
        "run_id, computed_at FROM segment_daily WHERE as_of = " + db.placeholder
        + " AND segment_version = " + db.placeholder + " ORDER BY revenue_net DESC",
        [as_of, segment_version],
    )
    for row in rows:
        row["as_of"] = as_date(row["as_of"])
        row["computed_at"] = as_utc(row["computed_at"])
        row["revenue_net"] = str(Decimal(str(row["revenue_net"])))
        row["avg_order_value"] = (
            None if row["avg_order_value"] is None else str(Decimal(str(row["avg_order_value"])))
        )
        row["customers"] = int(row["customers"])
    return rows


def members(
    db: Db,
    *,
    segment: str,
    scope: Scope,
    audit: AuditSink,
    as_of: date | None = None,
    segment_version: str | None = None,
    limit: int = 50,
) -> dict:
    scope.require_customer_level(f"the member list of segment {segment!r}")
    try:
        scope.require_segment(segment)
    except Exception:
        audit.record(
            action=Action.SEGMENT_READ.value,
            resource_type="segment",
            resource_id=segment,
            outcome="denied",
            reason="segment_not_assigned",
        )
        raise
    as_of = as_of or latest_as_of(db)
    if as_of is None:
        return {"segment": segment, "as_of": None, "segment_version": None, "items": [], "truncated": False}
    segment_version = segment_version or latest_segment_version(db, as_of)
    rows = db.query(
        "SELECT m.customer_id, m.segment, m.segment_version, m.as_of, m.entered_at, "
        "p.monetary_net, p.recency_days, p.frequency_orders "
        "FROM segment_membership m LEFT JOIN customer_profile p "
        "ON p.customer_id = m.customer_id "
        "WHERE m.segment = " + db.placeholder
        + " AND m.segment_version = " + db.placeholder
        + " AND m.as_of = " + db.placeholder
        + " ORDER BY p.monetary_net DESC, m.customer_id LIMIT " + db.placeholder,
        [segment, segment_version, as_of, int(limit) + 1],
    )
    truncated = len(rows) > limit
    rows = rows[:limit]
    for row in rows:
        row["as_of"] = as_date(row["as_of"])
        row["entered_at"] = as_date(row["entered_at"])
        row["monetary_net"] = (
            None if row["monetary_net"] is None else str(Decimal(str(row["monetary_net"])))
        )
    audit.record(
        action=Action.SEGMENT_READ.value,
        resource_type="segment",
        resource_id=segment,
        outcome="allowed",
        as_of=as_of,
        detail={"rows_returned": len(rows), "truncated": truncated},
    )
    return {
        "segment": segment,
        "as_of": as_of,
        "segment_version": segment_version,
        "items": rows,
        "truncated": truncated,
    }


def cohort(db: Db, *, as_of: date | None = None) -> dict:
    as_of = as_of or latest_as_of(db, "cohort_cell")
    if as_of is None:
        return {"as_of": None, "cells": []}
    rows = db.query(
        "SELECT as_of, cohort_month, period, customers, run_id, computed_at FROM cohort_cell "
        "WHERE as_of = " + db.placeholder + " ORDER BY cohort_month, period",
        [as_of],
    )
    for row in rows:
        row["as_of"] = as_date(row["as_of"])
        row["computed_at"] = as_utc(row["computed_at"])
        row["customers"] = int(row["customers"])
    return {"as_of": as_of, "cells": rows}


def definitions(db: Db) -> list[dict]:
    rows = db.query(
        "SELECT segment_version, name, rules_hash, as_of, created_at FROM segment_definition "
        "ORDER BY created_at DESC"
    )
    for row in rows:
        row["as_of"] = as_date(row["as_of"])
        row["created_at"] = as_utc(row["created_at"])
    return rows
