"""The executive view: one call, the shape a director reads.

Composed, not recomputed. Everything here comes from tables the nightly run
already wrote (``segment_daily``, ``cohort_cell``, ``data_freshness``,
``app_job``) plus one read over ``customer_profile`` for concentration. No fact
table is touched and no figure is estimated except the forecast, which says so.

The rule that shapes the response is the one that matters more than any number
in it: **a figure this tier cannot compute is null, and the reason is in
``warnings``**. There is no default, no zero, no "approximately". A director
reading a number here can trace it to a table and a run id, and a field that is
null is a field somebody has to go and build, not a field that is quietly wrong.

Three of the fields need history to exist at all:

* ``change_since_last_run`` needs two runs of ``segment_daily``;
* ``forecast`` needs a published run in ``forecast_run``/``forecast_point``,
  written by the forecast service; a straight line through the scoring history
  is not a forecast and is no longer drawn here;
* ``decisions`` only lists what the data actually shows. An empty list is an
  answer, not a failure.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from decimal import Decimal

from ..db.store import Db, as_date
from . import clv as clv_repo
from . import forecast as forecast_repo
from . import ops
from . import segments as segments_repo

#: The share of revenue a single segment may take before it is worth a decision.
CONCENTRATION_ALERT_SHARE = 0.4

#: An audience whose headcount moved more than this between the anchor and today
#: is worth a decision, because a campaign pinned to it is aimed at the wrong
#: number of people.
AUDIENCE_DRIFT_ALERT_SHARE = 0.15


def _money(value) -> str | None:
    if value is None:
        return None
    return str(Decimal(str(value)).quantize(Decimal("0.0001")))


def _share(part: Decimal, whole: Decimal) -> float | None:
    if whole is None or whole == 0:
        return None
    return float((part / whole).quantize(Decimal("0.0001")))


def history(db: Db, limit: int = 12) -> list[date]:
    rows = db.query(
        "SELECT DISTINCT as_of FROM segment_daily ORDER BY as_of DESC LIMIT "
        + db.placeholder,
        [int(limit)],
    )
    return [as_date(row["as_of"]) for row in rows]


def _totals(db: Db, as_of: date) -> dict:
    rows = db.query(
        "SELECT segment, customers, revenue_net, avg_order_value, segment_version, run_id "
        "FROM segment_daily WHERE as_of = " + db.placeholder + " ORDER BY revenue_net DESC",
        [as_of],
    )
    customers = sum(int(row["customers"] or 0) for row in rows)
    revenue = sum((Decimal(str(row["revenue_net"] or 0)) for row in rows), Decimal("0"))
    return {
        "rows": rows,
        "customers": customers,
        "revenue_net": revenue,
        "segment_version": rows[0]["segment_version"] if rows else None,
        "run_id": rows[0]["run_id"] if rows else None,
    }


def _concentration(db: Db) -> dict:
    """Revenue share held by the top decile of customers, from the profile table.

    A director's concentration question is "how much of this depends on a small
    number of people", so it is answered over customers, not segments. It reads
    the precomputed profile table, which is why it is allowed on this path.
    """
    row = db.one(
        "SELECT count(*) AS customers, sum(monetary_net) AS total FROM customer_profile"
    )
    total = None if row is None or row["total"] is None else Decimal(str(row["total"]))
    count = int(row["customers"] or 0) if row else 0
    if count == 0 or total is None or total == 0:
        return {"available": False, "reason": "no customer profiles have been computed"}
    top_n = max(1, count // 10)
    top = db.scalar(
        "SELECT sum(monetary_net) FROM (SELECT monetary_net FROM customer_profile "
        "ORDER BY monetary_net DESC LIMIT " + db.placeholder + ") t",
        [top_n],
    )
    top_decimal = Decimal(str(top or 0))
    return {
        "available": True,
        "metric": "share_of_net_revenue_from_top_decile_of_customers",
        "customers": count,
        "top_customers": top_n,
        "share": _share(top_decimal, total),
        "top_revenue_net": _money(top_decimal),
        "total_revenue_net": _money(total),
    }


def _forecast(db: Db) -> dict:
    """The published forecast, read from ``forecast_run`` and ``forecast_point``.

    It used to be a straight line fitted through the last few scoring runs, and
    it was labelled ``naive_projection`` because that is what it was. The
    forecast service now publishes a real one - rolling-origin backtest, a
    chosen model, an empirical interval, the losers published beside it - so this
    reads that instead. When no forecast has been published the field is
    unavailable and says what to run, rather than drawing a line through
    whatever history happens to exist.
    """
    return forecast_repo.read(db)


def _change_since_last_run(db: Db, current: date, previous: date | None) -> dict:
    if previous is None:
        return {
            "available": False,
            "reason": "there is only one scoring run, so there is nothing to compare against",
        }
    now_rows = {row["segment"]: row for row in _totals(db, current)["rows"]}
    before_rows = {row["segment"]: row for row in _totals(db, previous)["rows"]}
    moves = []
    for segment in sorted(set(now_rows) | set(before_rows)):
        now_row = now_rows.get(segment)
        before_row = before_rows.get(segment)
        now_customers = int(now_row["customers"] or 0) if now_row else 0
        before_customers = int(before_row["customers"] or 0) if before_row else 0
        now_revenue = Decimal(str(now_row["revenue_net"] or 0)) if now_row else Decimal("0")
        before_revenue = Decimal(str(before_row["revenue_net"] or 0)) if before_row else Decimal("0")
        if now_customers == before_customers and now_revenue == before_revenue:
            continue
        moves.append(
            {
                "segment": segment,
                "customers_delta": now_customers - before_customers,
                "revenue_delta_net": _money(now_revenue - before_revenue),
                "customers": now_customers,
                "revenue_net": _money(now_revenue),
            }
        )
    moves.sort(key=lambda move: abs(Decimal(move["revenue_delta_net"] or "0")), reverse=True)
    return {
        "available": True,
        "from_as_of": previous,
        "to_as_of": current,
        "segments": moves,
    }


def _decisions(
    db: Db,
    *,
    totals: dict,
    concentration: dict,
    basis: dict,
    previous: date | None,
) -> list[dict]:
    """Only what the data shows. Each item carries the numbers that caused it."""
    items: list[dict] = []

    if basis.get("stale"):
        items.append(
            {
                "id": "scoring_stale",
                "title": "Last night's scoring did not land inside its service level",
                "why": {
                    "as_of": str(basis.get("as_of")),
                    "age_hours": basis.get("age_hours"),
                    "sla_hours": basis.get("sla_hours"),
                    "run_id": basis.get("run_id"),
                },
                "action": "rerun the rescore and check GET /ops/oncall for the failed step",
            }
        )

    failed = int(
        db.scalar(
            "SELECT count(*) FROM app_job WHERE status IN ('failed', 'dead_letter')"
        )
        or 0
    )
    if failed:
        items.append(
            {
                "id": "failed_jobs",
                "title": f"{failed} job(s) are failed or dead-lettered",
                "why": {"failed_jobs": failed},
                "action": "GET /jobs/dead-letter, then retry the one that matters",
            }
        )

    revenue = totals["revenue_net"]
    if revenue > 0:
        for row in totals["rows"]:
            share = _share(Decimal(str(row["revenue_net"] or 0)), revenue)
            if share is not None and share >= CONCENTRATION_ALERT_SHARE:
                items.append(
                    {
                        "id": f"concentration:{row['segment']}",
                        "title": f"{row['segment']} holds {share:.0%} of net revenue",
                        "why": {
                            "segment": row["segment"],
                            "revenue_net": _money(row["revenue_net"]),
                            "total_revenue_net": _money(revenue),
                            "share": share,
                        },
                        "action": "decide whether that concentration is intended before the next campaign",
                    }
                )
                break

    if concentration.get("available") and concentration["share"] is not None:
        if concentration["share"] >= CONCENTRATION_ALERT_SHARE:
            items.append(
                {
                    "id": "customer_concentration",
                    "title": (
                        f"the top {concentration['top_customers']} customers hold "
                        f"{concentration['share']:.0%} of net revenue"
                    ),
                    "why": {
                        "top_customers": concentration["top_customers"],
                        "customers": concentration["customers"],
                        "share": concentration["share"],
                    },
                    "action": "review account risk on the top customers before planning the quarter",
                }
            )

    drifting = db.query(
        "SELECT audience_id, name, size_at_anchor FROM audience ORDER BY created_at DESC LIMIT 20"
    )
    for row in drifting:
        size_at_anchor = int(row["size_at_anchor"] or 0)
        if size_at_anchor == 0:
            continue
        today = db.scalar(
            "SELECT count(*) FROM audience_member WHERE audience_id = " + db.placeholder,
            [row["audience_id"]],
        )
        current = int(today or 0)
        moved = abs(current - size_at_anchor) / size_at_anchor
        if moved >= AUDIENCE_DRIFT_ALERT_SHARE:
            items.append(
                {
                    "id": f"audience_drift:{row['audience_id']}",
                    "title": f"audience {row['name']} has drifted {current - size_at_anchor:+d} customers",
                    "why": {
                        "audience_id": row["audience_id"],
                        "size_at_anchor": size_at_anchor,
                        "stored_members": current,
                        "drift_share": round(moved, 4),
                    },
                    "action": "re-anchor the audience or confirm the campaign is still aimed correctly",
                }
            )

    if previous is None:
        items.append(
            {
                "id": "single_run",
                "title": "there is only one scoring run, so nothing can be compared",
                "why": {"runs": 1},
                "action": "nothing yet; the comparison appears after the next run",
            }
        )
    return items


def _simulation(db: Db) -> dict:
    """The most recent campaign simulation, with the assumptions it used.

    A simulation is a planning projection from a named assumption table, not a
    fitted response model, and this block says so in its own field so a reader
    never has to know that from a footnote. When none has been run the money
    columns stay absent rather than zero: an unknown budget and a zero budget
    are different statements.
    """
    row = db.one(
        "SELECT simulation_id, audience_id, channel, offer, assumption_version, "
        "expected_incremental_revenue, revenue_low, revenue_high, confidence, status, "
        "basis, warnings, requested_by, created_at FROM campaign_simulation "
        "ORDER BY created_at DESC LIMIT 1"
    )
    if row is None:
        return {
            "available": False,
            "reason": "no campaign simulation has been run against this book",
            "assumption_not_measured": True,
        }
    name = db.scalar(
        "SELECT name FROM audience WHERE audience_id = " + db.placeholder,
        [row["audience_id"]],
    )
    return {
        "available": True,
        "simulation_id": row["simulation_id"],
        "audience_id": row["audience_id"],
        "audience_name": name,
        "channel": row["channel"],
        "offer": json.loads(row["offer"] or "{}"),
        "assumption_version": row["assumption_version"],
        "expected_incremental_revenue": _money(row["expected_incremental_revenue"]),
        "revenue_low": _money(row["revenue_low"]),
        "revenue_high": _money(row["revenue_high"]),
        "confidence": None if row["confidence"] is None else float(row["confidence"]),
        "status": row["status"],
        "basis": json.loads(row["basis"] or "{}"),
        "warnings": json.loads(row["warnings"] or "[]"),
        "requested_by": row["requested_by"],
        "created_at": row["created_at"].isoformat() if row["created_at"] else None,
        # The one field a reader needs: this is an assumption, not a measured lift.
        "assumption_not_measured": True,
        "note": (
            "a planning projection from a named, versioned assumption table, not a fitted "
            "response model; the range is the honest part of the answer"
        ),
    }


def overview(db: Db, *, now: datetime | None = None) -> dict:
    clock = now or datetime.now(timezone.utc)
    points = history(db)
    if not points:
        return {
            "available": False,
            "reason": "no segment aggregates have been computed yet",
            "basis": ops.basis(db, datasets=["segment_daily"], now=clock),
            "warnings": ["no segment_daily rows; run a rescore first"],
        }
    current = points[0]
    previous = points[1] if len(points) > 1 else None
    totals = _totals(db, current)
    basis = ops.basis(
        db,
        datasets=["segment_daily", "customer_profile", "customer_score"],
        now=clock,
    )
    warnings = list(basis.get("warnings") or [])

    segment_mix = []
    for row in totals["rows"]:
        segment_mix.append(
            {
                "segment": row["segment"],
                "customers": int(row["customers"] or 0),
                "revenue_net": _money(row["revenue_net"]),
                "avg_order_value": _money(row["avg_order_value"]),
                "customer_share": _share(
                    Decimal(int(row["customers"] or 0)), Decimal(totals["customers"])
                ),
                "revenue_share": _share(Decimal(str(row["revenue_net"] or 0)), totals["revenue_net"]),
            }
        )

    # The revenue history, as published by the scoring runs. It is what the page
    # plots behind the forecast; it is not the forecast.
    series = [
        {
            "as_of": point.isoformat(),
            "revenue_net": _money(_totals(db, point)["revenue_net"]),
            "customers": _totals(db, point)["customers"],
        }
        for point in reversed(points)
    ]
    forecast = _forecast(db)
    if not forecast.get("available"):
        warnings.append(f"forecast: {forecast['reason']}")

    change = _change_since_last_run(db, current, previous)
    if not change.get("available"):
        warnings.append(f"change_since_last_run: {change['reason']}")

    concentration = _concentration(db)
    if not concentration.get("available"):
        warnings.append(f"concentration: {concentration['reason']}")

    return {
        "available": True,
        "window": {
            "as_of": current,
            "previous_as_of": previous,
            "runs_considered": len(points),
            "segment_version": totals["segment_version"],
            "run_id": totals["run_id"],
        },
        "revenue": {
            "net": _money(totals["revenue_net"]),
            "customers": totals["customers"],
            "avg_revenue_per_customer": _money(
                totals["revenue_net"] / totals["customers"]
                if totals["customers"]
                else None
            ),
        },
        "segment_mix": segment_mix,
        "concentration": concentration,
        "forecast": forecast,
        "simulation": _simulation(db),
        "clv": clv_repo.run(db),
        "series": series,
        "change_since_last_run": change,
        "decisions": _decisions(
            db, totals=totals, concentration=concentration, basis=basis, previous=previous
        ),
        "basis": basis,
        "warnings": warnings,
    }
