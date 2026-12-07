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
* ``forecast`` needs at least ``FORECAST_MIN_POINTS`` of them, because a line
  through two points is not a trend;
* ``decisions`` only lists what the data actually shows. An empty list is an
  answer, not a failure.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

from ..db.store import Db, as_date
from . import ops
from . import segments as segments_repo

#: A forecast needs at least this many historical as_of points. Three is the
#: smallest number for which a straight line has a residual to report, and even
#: then it is a naive projection and is labelled as one.
FORECAST_MIN_POINTS = 3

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


def _forecast(points: list[dict]) -> dict:
    """A naive straight-line projection, and the interval its residuals support.

    Deliberately labelled: ``kind: "naive_projection"``. This is not a demand
    model, and the field exists so a director sees a direction with an honest
    width rather than a confident number with nothing behind it.
    """
    if len(points) < FORECAST_MIN_POINTS:
        return {
            "available": False,
            "reason": (
                f"a forecast needs at least {FORECAST_MIN_POINTS} scoring runs and there "
                f"are {len(points)}; a line through fewer is not a trend"
            ),
        }
    xs = list(range(len(points)))
    ys = [float(point["revenue_net"]) for point in points]
    n = len(xs)
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    denom = sum((x - mean_x) ** 2 for x in xs)
    if denom == 0:
        return {"available": False, "reason": "all scoring runs share one as_of"}
    slope = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys)) / denom
    intercept = mean_y - slope * mean_x
    residuals = [y - (intercept + slope * x) for x, y in zip(xs, ys)]
    if n > 2:
        variance = sum(r * r for r in residuals) / (n - 2)
    else:  # pragma: no cover - guarded by FORECAST_MIN_POINTS
        variance = 0.0
    spread = variance ** 0.5
    next_x = xs[-1] + 1
    point = intercept + slope * next_x
    return {
        "available": True,
        "kind": "naive_projection",
        "next_as_of": None,
        "point": _money(Decimal(str(round(point, 4)))),
        "low": _money(Decimal(str(round(point - 1.96 * spread, 4)))),
        "high": _money(Decimal(str(round(point + 1.96 * spread, 4)))),
        "points_used": n,
        "method": (
            "least squares on total net revenue across the last "
            f"{n} scoring runs, interval = point +/- 1.96 x residual standard deviation"
        ),
        "caveat": (
            "this is a projection of the revenue series, not a causal model; it knows "
            "nothing about the campaign calendar"
        ),
    }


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

    series = [
        {
            "as_of": as_of,
            "revenue_net": _money(_totals(db, as_of)["revenue_net"]),
            "customers": _totals(db, as_of)["customers"],
        }
        for as_of in reversed(points)
    ]
    forecast = _forecast(series)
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
        "series": series,
        "change_since_last_run": change,
        "decisions": _decisions(
            db, totals=totals, concentration=concentration, basis=basis, previous=previous
        ),
        "basis": basis,
        "warnings": warnings,
    }
