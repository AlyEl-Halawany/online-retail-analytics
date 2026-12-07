"""One function per job kind.

Each handler is given a :class:`JobContext` and returns a result dict that goes
into the ledger. Three conventions hold across all of them:

* **Idempotent for an ``as_of``.** A rerun of the same job kind for the same
  ``as_of`` replaces that ``as_of``'s rows rather than appending to them, so a
  retry after a partial write converges instead of doubling.
* **Bounded.** Every analytical query carries the job's remaining budget and the
  role's row cap, so a handler cannot outlive its slot.
* **Loud.** Every handler writes log lines into the ledger. The on-call page
  shows the last fifty of them for a failed run, which is the difference between
  a page someone can act on and a status code.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Callable

from api.contract.scoring import METRIC_CHURN_90D
from api.db.store import Db, as_date
from api.guard.executor import LaneTimeout, Result, run_duckdb
from api.repositories import audit as audit_repo
from api.repositories import models as model_registry
from api.repositories import ops as ops_repo
from api.repositories.customers import surrogate_id
from api.settings import Settings
from auth.roles import Action
from cip.config import FEATURE_SET_VERSION
from cip.features import snapshots as feature_snapshots
from cip.queries.product import COHORT_SQL

from . import drift as drift_metric
from . import training
from .model import feature_vector
from .scoring import RULE_MODEL_VERSION, load_snapshot

#: The segment definition version this tier materialises membership under. It is
#: derived from the feature set version because the segment rules live in the
#: feature layer: a new rule set is a new feature set, and therefore a new
#: audience version. A campaign pins this string and keeps its audience.
SEGMENT_VERSION = f"rfm:{FEATURE_SET_VERSION}"

#: How many recent lines per customer the 360 carries. Precomputed, so the page
#: stays a primary-key read.
RECENT_ACTIVITY_LINES = 20


class PermanentJobError(Exception):
    """Retrying will not help: the input or the request is wrong."""

    def __init__(self, message: str, error_class: str = "permanent"):
        super().__init__(message)
        self.error_class = error_class


@dataclass
class JobContext:
    db: Db
    settings: Settings
    job: dict
    run_id: str
    log: Callable[[str, str], None]
    remaining: Callable[[], float]
    score_source: Any
    snapshot_fn: Callable[..., Any] | None = None
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)

    @property
    def payload(self) -> dict:
        return self.job.get("payload") or {}

    @property
    def as_of(self) -> date:
        value = self.job.get("as_of")
        if value is None:
            raise PermanentJobError("this job kind needs an as_of", "bad_request")
        return as_date(value)

    def timeout(self) -> float:
        return max(1.0, min(self.remaining(), 600.0))


# ---------------------------------------------------------------------------
# rescore
# ---------------------------------------------------------------------------


def handle_rescore(ctx: JobContext) -> dict:
    """Recompute the read models the request path serves.

    Order matters: features, then scores, then the derived tables, then
    freshness. Freshness is written last so a run that dies halfway leaves the
    old freshness record in place, and the page keeps saying the data is stale
    instead of claiming a success it did not have.
    """
    db = ctx.db
    as_of = ctx.as_of
    mode = ctx.payload.get("mode", "full")
    since_raw = ctx.payload.get("since")
    since = date.fromisoformat(str(since_raw)) if since_raw else None
    if mode == "incremental" and since is None:
        raise PermanentJobError("incremental rescore needs the previous as_of", "bad_request")

    if ctx.payload.get("recompute_features", True):
        snapshot_fn = ctx.snapshot_fn or feature_snapshots.snapshot
        ctx.log("info", f"feature snapshot as_of={as_of} mode={mode}")
        result = snapshot_fn(ctx.settings.paths(), db.store, as_of, mode, since)
        ctx.log(
            "info",
            f"feature snapshot wrote {result.customers:,} customers in {result.duration_ms}ms",
        )

    batch = load_snapshot(db, as_of=as_of, feature_set_version=FEATURE_SET_VERSION)
    if not batch.rows:
        raise PermanentJobError(
            f"no feature snapshot rows for as_of={as_of} and feature_set_version="
            f"{FEATURE_SET_VERSION}; the feature layer produced nothing to score",
            "empty_input",
        )
    ctx.log("info", f"scoring {len(batch.rows):,} snapshot rows")

    descriptor = ctx.score_source.describe()
    score_rows = list(ctx.score_source.score(batch, run_id=ctx.run_id))
    if not score_rows:
        raise PermanentJobError("the scoring source returned no rows", "empty_output")
    ctx.log(
        "info",
        f"scored {len(score_rows):,} rows with {descriptor.model_version} ({descriptor.source})",
    )

    computed_at = ctx.now()
    _write_scores(db, score_rows, computed_at)
    drift = _write_drift(db, ctx, batch, score_rows, descriptor, as_of, computed_at)
    profiles = _write_profiles(db, batch, ctx.run_id, computed_at)
    membership = _write_membership(db, batch, ctx.run_id, as_of, computed_at)
    daily = _write_segment_daily(db, batch, ctx.run_id, as_of, computed_at)
    identities = _sync_identities(db, batch, computed_at)
    recent = _write_recent_activity(db, ctx, computed_at)

    for dataset, rows in (
        ("customer_score", len(score_rows)),
        ("customer_profile", profiles),
        ("segment_daily", len(daily)),
        ("customer_recent_activity", recent),
    ):
        ops_repo.record_freshness(
            db,
            dataset=dataset,
            as_of=as_of,
            run_id=ctx.run_id,
            model_version=descriptor.model_version,
            feature_set_version=batch.feature_set_version,
            sla_hours=ctx.settings.freshness_sla_hours.get(dataset),
            row_count=rows,
            now=computed_at,
        )
    ctx.log("info", "freshness updated for 4 datasets")

    return {
        "as_of": as_of.isoformat(),
        "mode": mode,
        "customers": len(batch.rows),
        "scores": len(score_rows),
        "segments": len(daily),
        "model_version": descriptor.model_version,
        "feature_set_version": batch.feature_set_version,
        "feature_run_id": batch.feature_run_id,
        "segment_version": SEGMENT_VERSION,
        "drift": drift,
    }


def _write_drift(
    db: Db,
    ctx: JobContext,
    batch,
    score_rows,
    descriptor,
    as_of: date,
    computed_at: datetime,
) -> dict:
    """Compare tonight's population to the promoted model's training reference.

    Only a fitted model has a reference distribution, so a run under the rule
    source records nothing and says why. That is the honest answer: there is no
    training window to be drifting away from.
    """
    row = model_registry.get(db, descriptor.model_version)
    artifact = (row or {}).get("artifact") or {}
    reference = artifact.get("reference")
    if not reference:
        return {
            "status": "not_applicable",
            "reason": (
                f"{descriptor.model_version} is rule-based or has no stored reference "
                "window, so there is nothing to measure drift against"
            ),
        }
    probabilities = [
        float(score.value)
        for score in score_rows
        if score.metric == METRIC_CHURN_90D and score.value is not None
    ]
    features = [feature_vector(snapshot_row) for snapshot_row in batch.rows]
    feature_psi, prediction_psi = drift_metric.compute(reference, features, probabilities)
    record = model_registry.record_drift(
        db,
        model_version=descriptor.model_version,
        as_of=as_of,
        run_id=ctx.run_id,
        feature_psi=feature_psi,
        prediction_psi=prediction_psi,
        reference_as_of=row.get("training_end"),
        rows=len(features),
        now=computed_at,
    )
    max_feature = record["max_feature_psi"]
    ctx.log(
        "info",
        f"drift {record['status']}: max feature PSI "
        f"{'n/a' if max_feature is None else round(max_feature, 4)}, prediction PSI "
        f"{'n/a' if prediction_psi is None else round(prediction_psi, 4)}",
    )
    if record["status"] == "alert":
        ctx.log(
            "warning",
            "the scored population has moved far from the training window; "
            "the numbers are still served, and a retrain is due",
        )
    return {
        "status": record["status"],
        "max_feature_psi": record["max_feature_psi"],
        "prediction_psi": prediction_psi,
        "reference_as_of": None if row.get("training_end") is None else str(row["training_end"]),
    }


def _write_scores(db: Db, rows, computed_at: datetime) -> None:
    as_ofs = sorted({row.as_of for row in rows})
    model_versions = sorted({row.model_version for row in rows})
    with db.tx():
        for as_of in as_ofs:
            for model_version in model_versions:
                db.execute(
                    "DELETE FROM customer_score WHERE as_of = " + db.placeholder
                    + " AND model_version = " + db.placeholder,
                    [as_of, model_version],
                )
        db.executemany(
            "INSERT INTO customer_score (customer_id, metric, as_of, model_version, value, "
            "percentile, unit, source, feature_set_version, run_id, computed_at) VALUES ("
            + ", ".join([db.placeholder] * 11)
            + ")",
            [
                (
                    row.customer_id,
                    row.metric,
                    row.as_of,
                    row.model_version,
                    row.value,
                    row.percentile,
                    row.unit,
                    row.source,
                    row.feature_set_version,
                    row.run_id,
                    computed_at,
                )
                for row in rows
            ],
        )


def _write_profiles(db: Db, batch, run_id: str, computed_at: datetime) -> int:
    profiles = _profile_rows(db, batch, run_id)
    with db.tx():
        db.execute("DELETE FROM customer_profile")
        db.executemany(
            "INSERT INTO customer_profile (customer_id, as_of, country, first_order_date, "
            "last_order_date, recency_days, frequency_orders, monetary_net, units, "
            "distinct_products, active_months, avg_order_value, return_rate, "
            "feature_set_version, run_id, computed_at) VALUES ("
            + ", ".join([db.placeholder] * 16)
            + ")",
            profiles,
        )
    return len(profiles)


def _profile_rows(db: Db, batch, run_id: str) -> list[tuple]:
    rows = db.query(
        "SELECT customer_key, country, first_order_date, last_order_date, recency_days, "
        "frequency_orders, monetary_net, units, distinct_products, active_months, "
        "avg_order_value, return_rate FROM feature_snapshot WHERE as_of = "
        + db.placeholder + " AND feature_set_version = " + db.placeholder,
        [batch.as_of, batch.feature_set_version],
    )
    return [
        (
            surrogate_id(row["customer_key"]),
            batch.as_of,
            row["country"],
            as_date(row["first_order_date"]),
            as_date(row["last_order_date"]),
            None if row["recency_days"] is None else int(row["recency_days"]),
            int(row["frequency_orders"] or 0),
            Decimal(str(row["monetary_net"] or 0)),
            int(row["units"] or 0),
            int(row["distinct_products"] or 0),
            int(row["active_months"] or 0),
            None if row["avg_order_value"] is None else Decimal(str(row["avg_order_value"])),
            None if row["return_rate"] is None else float(row["return_rate"]),
            batch.feature_set_version,
            run_id,
            None,
        )
        for row in rows
    ]


def _write_membership(db: Db, batch, run_id: str, as_of: date, computed_at: datetime) -> int:
    """Write membership keyed by version and as_of, keeping when a customer entered.

    ``entered_at`` is what makes the diff (entered, left, net) a first-class
    number rather than something discovered later: a customer who was already in
    the segment keeps the date they joined it.
    """
    previous = db.query(
        "SELECT customer_id, segment, entered_at FROM segment_membership "
        "WHERE segment_version = " + db.placeholder
        + " AND as_of = (SELECT max(as_of) FROM segment_membership WHERE segment_version = "
        + db.placeholder + ")",
        [SEGMENT_VERSION, SEGMENT_VERSION],
    )
    previous_by_customer = {row["customer_id"]: row for row in previous}
    payload = []
    for row in batch.rows:
        customer_id = surrogate_id(row.customer_id)
        prior = previous_by_customer.get(customer_id)
        if prior is not None and prior["segment"] == row.segment:
            entered_at = as_date(prior["entered_at"]) or as_of
        else:
            entered_at = as_of
        payload.append(
            (customer_id, row.segment, SEGMENT_VERSION, as_of, entered_at, True, run_id)
        )
    with db.tx():
        db.execute(
            "DELETE FROM segment_membership WHERE segment_version = " + db.placeholder
            + " AND as_of = " + db.placeholder,
            [SEGMENT_VERSION, as_of],
        )
        db.executemany(
            "INSERT INTO segment_membership (customer_id, segment, segment_version, as_of, "
            "entered_at, is_current, run_id) VALUES (" + ", ".join([db.placeholder] * 7) + ")",
            payload,
        )
        if not _definition_exists(db):
            db.execute(
                "INSERT INTO segment_definition (segment_version, name, rules_hash, as_of, "
                "created_at) VALUES (" + ", ".join([db.placeholder] * 5) + ")",
                [SEGMENT_VERSION, f"rfm-{FEATURE_SET_VERSION}", rules_hash(), as_of, computed_at],
            )
    return len(payload)


def _definition_exists(db: Db) -> bool:
    return (
        db.scalar(
            "SELECT count(*) FROM segment_definition WHERE segment_version = "
            + db.placeholder,
            [SEGMENT_VERSION],
        )
        or 0
    ) > 0


def rules_hash() -> str:
    """A fingerprint of the definition, not of the code that implements it.

    The rules themselves live in the feature layer. What the app tier can assert
    is which version of them it materialised and which segments that version
    produces, which is what a campaign pin needs.
    """
    from api.contract.scoring import SEGMENTS

    payload = json.dumps(
        {"segment_version": SEGMENT_VERSION, "segments": list(SEGMENTS)},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _write_segment_daily(db: Db, batch, run_id: str, as_of: date, computed_at: datetime) -> list[str]:
    totals: dict[str, list] = {}
    for row in batch.rows:
        bucket = totals.setdefault(row.segment, [0, Decimal("0")])
        bucket[0] += 1
        bucket[1] += row.monetary_net
    payload = [
        (
            as_of,
            SEGMENT_VERSION,
            segment,
            customers,
            revenue,
            (revenue / customers) if customers else None,
            run_id,
            computed_at,
        )
        for segment, (customers, revenue) in totals.items()
    ]
    with db.tx():
        db.execute(
            "DELETE FROM segment_daily WHERE as_of = " + db.placeholder
            + " AND segment_version = " + db.placeholder,
            [as_of, SEGMENT_VERSION],
        )
        db.executemany(
            "INSERT INTO segment_daily (as_of, segment_version, segment, customers, "
            "revenue_net, avg_order_value, run_id, computed_at) VALUES ("
            + ", ".join([db.placeholder] * 8)
            + ")",
            payload,
        )
    return [row[2] for row in payload]


def _sync_identities(db: Db, batch, computed_at: datetime) -> int:
    """Materialise the identity map: one surrogate id per source key, plus the
    explicit unattributed bucket so anonymous demand has somewhere to live."""
    existing = {
        row["customer_id"]
        for row in db.query("SELECT customer_id FROM customer_identity")
    }
    keys = []
    for row in batch.rows:
        customer_id = surrogate_id(row.customer_id)
        if customer_id not in existing:
            keys.append((customer_id, "online_retail_ii", row.customer_id, None, "active", computed_at))
    if "cid_unattributed" not in existing:
        keys.append(
            ("cid_unattributed", "online_retail_ii", "UNATTRIBUTED", None, "unattributed", computed_at)
        )
    if keys:
        db.executemany(
            "INSERT INTO customer_identity (customer_id, source_system, source_customer_key, "
            "country, status, created_at) VALUES (" + ", ".join([db.placeholder] * 6) + ")",
            keys,
        )
    return len(keys)


def _write_recent_activity(db: Db, ctx: JobContext, computed_at: datetime) -> int:
    """The last few lines per customer, from one windowed scan.

    This is the query that would be unacceptable on the request path and is
    fine here: it reads every fact once, in a job, under the job's budget.
    """
    result = run_duckdb(
        ctx.settings.paths(),
        f"""
        SELECT customer_key, seq, fact_id, invoice_no, business_date, fact_kind,
               stock_code, description, quantity, line_revenue
        FROM (
            SELECT customer_key, fact_id, invoice_no, business_date, fact_kind, stock_code,
                   description, quantity, line_revenue,
                   row_number() OVER (
                       PARTITION BY customer_key
                       ORDER BY business_date DESC, invoice_no DESC, source_line_no DESC
                   ) AS seq
            FROM fact_current
            WHERE customer_key IS NOT NULL AND is_product
        )
        WHERE seq <= {RECENT_ACTIVITY_LINES}
        """,
        [],
        timeout_seconds=ctx.timeout(),
        row_cap=1_000_000,
    )
    payload = [
        (
            surrogate_id(row[0]),
            int(row[1]),
            row[2],
            row[3],
            as_date(row[4]),
            row[5],
            row[6],
            row[7],
            None if row[8] is None else int(row[8]),
            None if row[9] is None else Decimal(str(row[9])),
            ctx.run_id,
            computed_at,
        )
        for row in result.rows
    ]
    with db.tx():
        db.execute("DELETE FROM customer_recent_activity")
        if payload:
            db.executemany(
                "INSERT INTO customer_recent_activity (customer_id, seq, fact_id, invoice_no, "
                "business_date, fact_kind, stock_code, description, quantity, line_revenue, "
                "run_id, computed_at) VALUES (" + ", ".join([db.placeholder] * 12) + ")",
                payload,
            )
    return len(payload)


# ---------------------------------------------------------------------------
# cohort
# ---------------------------------------------------------------------------


def handle_cohort(ctx: JobContext) -> dict:
    """The cohort matrix, through the foundation's own SQL.

    Reused rather than reimplemented: ``cip.queries.product.COHORT_SQL`` is the
    query the storage decision was benchmarked on, so the numbers on screen and
    the numbers in the ADR come from the same statement.
    """
    as_of = ctx.as_of
    result: Result = run_duckdb(
        ctx.settings.paths(),
        COHORT_SQL.format(source="fact_current"),
        [as_of, as_of],
        timeout_seconds=ctx.timeout(),
        row_cap=10_000,
    )
    ctx.log("info", f"cohort matrix: {result.count} cells in {result.duration_ms}ms")
    if result.truncated:
        raise PermanentJobError("cohort matrix exceeded its row cap", "row_cap")
    payload = [
        (as_of, str(row[0])[:10], int(row[1]), int(row[2]), ctx.run_id, ctx.now())
        for row in result.rows
    ]
    with db_tx(ctx.db):
        ctx.db.execute(
            "DELETE FROM cohort_cell WHERE as_of = " + ctx.db.placeholder, [as_of]
        )
        if payload:
            ctx.db.executemany(
                "INSERT INTO cohort_cell (as_of, cohort_month, period, customers, run_id, "
                "computed_at) VALUES (" + ", ".join([ctx.db.placeholder] * 6) + ")",
                payload,
            )
    ops_repo.record_freshness(
        ctx.db,
        dataset="cohort_cell",
        as_of=as_of,
        run_id=ctx.run_id,
        model_version=None,
        feature_set_version=FEATURE_SET_VERSION,
        sla_hours=ctx.settings.freshness_sla_hours.get("cohort_cell"),
        row_count=len(payload),
        now=ctx.now(),
    )
    return {"as_of": as_of.isoformat(), "cells": len(payload), "duration_ms": result.duration_ms}


def db_tx(db: Db):
    return db.tx()


# ---------------------------------------------------------------------------
# export_audience
# ---------------------------------------------------------------------------


def handle_export_audience(ctx: JobContext) -> dict:
    """Write an audience file and a manifest, and audit the export.

    The manifest is the contract with whatever consumes the file: row count,
    checksum, as_of, audience id and the hash of the definition it was built
    from. A consumer pulls by manifest, so a half-written file is a missing
    manifest rather than a campaign sent to the wrong people.
    """
    db = ctx.db
    payload = ctx.payload
    segment = payload.get("segment")
    if not segment:
        raise PermanentJobError("an export needs a segment", "bad_request")
    as_of = ctx.as_of
    segment_version = payload.get("segment_version") or SEGMENT_VERSION
    fields = payload.get("fields") or ["customer_id", "segment", "monetary_net", "recency_days"]
    requested_role = payload.get("requested_role", "unknown")
    max_rows = int(payload.get("max_export_rows") or 0)

    rows = db.query(
        "SELECT m.customer_id, m.segment, p.monetary_net, p.recency_days, p.frequency_orders "
        "FROM segment_membership m LEFT JOIN customer_profile p ON p.customer_id = m.customer_id "
        "WHERE m.segment = " + db.placeholder
        + " AND m.segment_version = " + db.placeholder
        + " AND m.as_of = " + db.placeholder + " ORDER BY m.customer_id",
        [segment, segment_version, as_of],
    )
    ctx.log("info", f"audience {segment}@{as_of} has {len(rows):,} rows")
    if max_rows and len(rows) > max_rows:
        raise PermanentJobError(
            f"audience has {len(rows):,} rows, above the {max_rows:,} row limit for this role",
            "row_cap",
        )
    if not rows:
        raise PermanentJobError(
            f"audience {segment}@{as_of} is empty; refusing to write an empty export",
            "empty_audience",
        )

    definition_hash = audience_definition_hash(
        segment=segment, segment_version=segment_version, as_of=as_of, fields=fields
    )
    audience_id = f"aud-{definition_hash[:12]}-{ctx.run_id[-8:]}"
    export_dir = ctx.settings.export_dir
    export_dir.mkdir(parents=True, exist_ok=True)
    csv_path = export_dir / f"{audience_id}.csv"

    lines = [",".join(fields)]
    for row in rows:
        values = []
        for field in fields:
            value = row.get(field)
            if value is None:
                values.append("")
            elif isinstance(value, Decimal):
                values.append(f"{value:.4f}")
            else:
                values.append(str(value).replace(",", " "))
        lines.append(",".join(values))
    body = ("\n".join(lines) + "\n").encode("utf-8")
    csv_path.write_bytes(body)
    checksum = hashlib.sha256(body).hexdigest()

    manifest = {
        "audience_id": audience_id,
        "segment": segment,
        "segment_version": segment_version,
        "definition_hash": definition_hash,
        "as_of": as_of.isoformat(),
        "row_count": len(rows),
        "checksum": checksum,
        "file": csv_path.name,
        "fields": fields,
        "created_by": ctx.job.get("requested_by"),
        "run_id": ctx.run_id,
        "created_at": ctx.now().isoformat(),
    }
    (export_dir / f"{audience_id}.manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8"
    )
    db.execute(
        "INSERT INTO audience_export (audience_id, segment, segment_version, definition_hash, "
        "as_of, row_count, checksum, path, created_by, run_id, created_at, status) VALUES ("
        + ", ".join([db.placeholder] * 12)
        + ")",
        [
            audience_id,
            segment,
            segment_version,
            definition_hash,
            as_of,
            len(rows),
            checksum,
            str(csv_path),
            ctx.job.get("requested_by") or "system",
            ctx.run_id,
            ctx.now(),
            "written",
        ],
    )
    sink = audit_repo.DbAuditLog(
        db,
        actor_id=ctx.job.get("requested_by") or "system",
        actor_role=requested_role,
        request_id=ctx.job.get("job_id"),
        clock=ctx.now,
    )
    sink.record(
        action=Action.AUDIENCE_EXPORT.value,
        resource_type="audience",
        resource_id=audience_id,
        outcome="exported",
        as_of=as_of,
        detail={
            "segment": segment,
            "segment_version": segment_version,
            "definition_hash": definition_hash,
            "row_count": len(rows),
            "checksum": checksum,
            "fields": fields,
        },
    )
    ctx.log("info", f"wrote {csv_path.name} ({len(body):,} bytes, sha256 {checksum[:12]})")
    return {
        "audience_id": audience_id,
        "row_count": len(rows),
        "checksum": checksum,
        "definition_hash": definition_hash,
        "path": str(csv_path),
    }


def audience_definition_hash(
    *, segment: str, segment_version: str, as_of: date, fields: list[str]
) -> str:
    payload = json.dumps(
        {
            "segment": segment,
            "segment_version": segment_version,
            "as_of": as_of.isoformat() if hasattr(as_of, "isoformat") else str(as_of),
            "fields": sorted(fields),
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def verify_export(db: Db, audience_id: str) -> dict:
    """Recompute the checksum from the file and record the result."""
    row = db.one(
        "SELECT audience_id, checksum, path FROM audience_export WHERE audience_id = "
        + db.placeholder,
        [audience_id],
    )
    if row is None:
        raise PermanentJobError(f"no export {audience_id}", "not_found")
    from pathlib import Path

    path = Path(row["path"])
    if not path.exists():
        result = "missing_file"
    else:
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        result = "ok" if actual == row["checksum"] else f"mismatch:{actual[:12]}"
    db.execute(
        "UPDATE audience_export SET verified_at = " + db.placeholder
        + ", verify_result = " + db.placeholder
        + " WHERE audience_id = " + db.placeholder,
        [datetime.now(timezone.utc), result, audience_id],
    )
    return {"audience_id": audience_id, "result": result}


# ---------------------------------------------------------------------------
# quality_sweep
# ---------------------------------------------------------------------------


def handle_quality_sweep(ctx: JobContext) -> dict:
    """A cheap, honest fact-table check: volume, null rates on required columns.

    The deep check suite lives in ``cip/quality`` and owns the fact contract.
    This job exists so the operator has a scheduled number for "is the fact
    table sane", not so there are two competing definitions of sane.
    """
    as_of = ctx.job.get("as_of")
    as_of = as_date(as_of) if as_of else None
    sql = """
        SELECT count(*) AS facts,
               sum(CASE WHEN customer_key IS NULL THEN 1 ELSE 0 END) AS null_customer,
               sum(CASE WHEN business_date IS NULL THEN 1 ELSE 0 END) AS null_business_date,
               sum(CASE WHEN line_revenue IS NULL THEN 1 ELSE 0 END) AS null_revenue
        FROM fact_current
        {where}
    """.format(where="WHERE business_date <= ?" if as_of else "")
    result = run_duckdb(
        ctx.settings.paths(),
        sql,
        [as_of] if as_of else [],
        timeout_seconds=ctx.timeout(),
        row_cap=10,
    )
    row = result.rows[0] if result.rows else (0, 0, 0, 0)
    facts = int(row[0] or 0)
    nulls = {
        "customer_key": int(row[1] or 0),
        "business_date": int(row[2] or 0),
        "line_revenue": int(row[3] or 0),
    }
    if facts == 0:
        raise PermanentJobError("the fact table is empty for this as_of", "empty_input")
    rates = {key: round(value / facts, 6) for key, value in nulls.items()}
    ctx.log("info", f"facts={facts:,} null_rates={rates}")
    return {"as_of": as_of.isoformat() if as_of else None, "facts": facts, "null_rates": rates}


def handle_train_model(ctx: JobContext) -> dict:
    """Fit a churn candidate, backtest it, and promote it only if it wins.

    The trainer owns the decision. This handler's job is to give it a run id, a
    log line per step and a result the ledger can show, and to leave the
    promoted version alone when the candidate loses.
    """
    as_of = ctx.as_of
    ctx.log("info", f"training a churn candidate as_of={as_of}")
    row = training.train(
        ctx.db,
        ctx.settings,
        as_of=as_of,
        run_id=ctx.run_id,
        log=ctx.log,
        now=ctx.now(),
    )
    payload = {
        "model_version": row["model_version"],
        "decision": row["decision"],
        "decision_reason": row["decision_reason"],
        "status": row["status"],
        "train_rows": row["train_rows"],
        "holdout_rows": row["holdout_rows"],
        "metrics": row["metrics"],
        "incumbent_metrics": row["incumbent_metrics"],
        "delta_auc": row["delta_auc"],
        "holdout_as_of": None if row["holdout_as_of"] is None else str(row["holdout_as_of"]),
    }
    ctx.log("info", f"{row['model_version']}: {row['decision']} - {row['decision_reason']}")
    return payload


HANDLERS: dict[str, Callable[[JobContext], dict]] = {
    "rescore": handle_rescore,
    "train_model": handle_train_model,
    "cohort": handle_cohort,
    "export_audience": handle_export_audience,
    "quality_sweep": handle_quality_sweep,
}
