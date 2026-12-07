"""Freshness, the basis block, operator switches and the on-call page.

The basis block is the answer to "how stale is this number". It is built from
``data_freshness``, one row per materialised dataset, written by the job that
materialises it. Every response that carries a figure carries one of these, so a
number cannot reach a screen without its age attached.
"""

from __future__ import annotations

import statistics
from datetime import date, datetime, timedelta, timezone
from typing import Any

from ..db.store import Db, as_date, as_utc

FRESH = "fresh"
STALE = "stale"
UNKNOWN = "unknown"

SETTING_KILL_SWITCH = "analytical_lane_paused"


# ---------------------------------------------------------------------------
# Freshness
# ---------------------------------------------------------------------------


def record_freshness(
    db: Db,
    *,
    dataset: str,
    as_of: date | None,
    run_id: str | None,
    model_version: str | None,
    feature_set_version: str | None,
    sla_hours: float | None,
    row_count: int | None,
    now: datetime,
) -> None:
    existing = db.one(
        "SELECT dataset FROM data_freshness WHERE dataset = " + db.placeholder, [dataset]
    )
    if existing is None:
        db.execute(
            "INSERT INTO data_freshness (dataset, as_of, refreshed_at, run_id, model_version, "
            "feature_set_version, sla_hours, row_count, updated_at) VALUES ("
            + ", ".join([db.placeholder] * 9)
            + ")",
            [
                dataset,
                as_of,
                now,
                run_id,
                model_version,
                feature_set_version,
                sla_hours,
                row_count,
                now,
            ],
        )
        return
    db.execute(
        "UPDATE data_freshness SET as_of = " + db.placeholder
        + ", refreshed_at = " + db.placeholder
        + ", run_id = " + db.placeholder
        + ", model_version = " + db.placeholder
        + ", feature_set_version = " + db.placeholder
        + ", sla_hours = " + db.placeholder
        + ", row_count = " + db.placeholder
        + ", updated_at = " + db.placeholder
        + " WHERE dataset = " + db.placeholder,
        [
            as_of,
            now,
            run_id,
            model_version,
            feature_set_version,
            sla_hours,
            row_count,
            now,
            dataset,
        ],
    )


def freshness(db: Db, dataset: str) -> dict | None:
    row = db.one(
        "SELECT dataset, as_of, refreshed_at, run_id, model_version, feature_set_version, "
        "sla_hours, row_count, updated_at FROM data_freshness WHERE dataset = "
        + db.placeholder,
        [dataset],
    )
    if row is None:
        return None
    return _freshness_row(row)


def _freshness_row(row: dict) -> dict:
    row["as_of"] = as_date(row["as_of"])
    row["refreshed_at"] = as_utc(row["refreshed_at"])
    row["updated_at"] = as_utc(row["updated_at"])
    return row


def freshness_all(db: Db) -> list[dict]:
    return [
        _freshness_row(row)
        for row in db.query(
            "SELECT dataset, as_of, refreshed_at, run_id, model_version, feature_set_version, "
            "sla_hours, row_count, updated_at FROM data_freshness ORDER BY dataset"
        )
    ]


def _status(row: dict | None, now: datetime) -> tuple[str, float | None]:
    if row is None or row["refreshed_at"] is None:
        return UNKNOWN, None
    age_hours = (now - as_utc(row["refreshed_at"])).total_seconds() / 3600.0
    sla = row["sla_hours"]
    if sla is None:
        return FRESH, age_hours
    return (FRESH if age_hours <= sla else STALE), age_hours


def basis(
    db: Db,
    *,
    datasets: list[str],
    now: datetime,
    sla_hours: dict[str, float] | None = None,
) -> dict:
    """The provenance block for one response.

    The response is only as fresh as its stalest input, so ``as_of`` is the
    oldest of the datasets it read, and one stale input makes the whole block
    stale. Silently reporting the newest is how a stale number gets shown as a
    current one.
    """
    sla_hours = sla_hours or {}
    per_dataset: dict[str, Any] = {}
    warnings: list[str] = []
    oldest_as_of: date | None = None
    stale = False
    primary = datasets[0] if datasets else None

    for dataset in datasets:
        row = freshness(db, dataset)
        if row is not None and row["sla_hours"] is None and dataset in sla_hours:
            row["sla_hours"] = sla_hours[dataset]
        status, age_hours = _status(row, now)
        if row is None:
            stale = True
            warnings.append(f"{dataset}: no freshness record; nothing has been computed yet")
        elif status == STALE:
            stale = True
            warnings.append(
                f"{dataset}: last refreshed {age_hours:.1f}h ago, past its "
                f"{row['sla_hours']:.0f}h service level"
            )
        if row is not None and row["as_of"] is not None:
            as_of = as_date(row["as_of"])
            if oldest_as_of is None or as_of < oldest_as_of:
                oldest_as_of = as_of
        per_dataset[dataset] = {
            "as_of": as_date(row["as_of"]) if row and row["as_of"] else None,
            "refreshed_at": row["refreshed_at"] if row else None,
            "run_id": row["run_id"] if row else None,
            "model_version": row["model_version"] if row else None,
            "feature_set_version": row["feature_set_version"] if row else None,
            "age_hours": None if age_hours is None else round(age_hours, 3),
            "sla_hours": row["sla_hours"] if row else sla_hours.get(dataset),
            "status": status,
        }

    primary_row = per_dataset.get(primary, {}) if primary else {}
    if stale:
        warnings.append(
            "A stale score is shown with its age rather than hidden; the recommended "
            "action falls back to the rule-based segment."
        )
    return {
        "as_of": oldest_as_of,
        "model_version": primary_row.get("model_version"),
        "feature_set_version": primary_row.get("feature_set_version"),
        "run_id": primary_row.get("run_id"),
        "computed_at": primary_row.get("refreshed_at"),
        "age_hours": primary_row.get("age_hours"),
        "sla_hours": primary_row.get("sla_hours"),
        "stale": stale,
        "datasets": per_dataset,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# Operator switches
# ---------------------------------------------------------------------------


def get_setting(db: Db, key: str) -> str | None:
    return db.scalar(
        "SELECT value FROM app_setting WHERE key = " + db.placeholder, [key]
    )


def set_setting(db: Db, key: str, value: str, *, actor: str, now: datetime) -> None:
    if get_setting(db, key) is None:
        db.execute(
            "INSERT INTO app_setting (key, value, updated_at, updated_by) VALUES ("
            + ", ".join([db.placeholder] * 4)
            + ")",
            [key, value, now, actor],
        )
        return
    db.execute(
        "UPDATE app_setting SET value = " + db.placeholder
        + ", updated_at = " + db.placeholder
        + ", updated_by = " + db.placeholder
        + " WHERE key = " + db.placeholder,
        [value, now, actor, key],
    )


# ---------------------------------------------------------------------------
# The on-call page
# ---------------------------------------------------------------------------

CRITICAL = "critical"
WARNING = "warning"
INFO = "info"


def _last_successful(db: Db, kind: str) -> dict | None:
    row = db.one(
        "SELECT job_id, kind, status, as_of, started_at, finished_at, duration_ms, rows_out, "
        "run_id, result FROM (SELECT job_id, kind, status, as_of, started_at, finished_at, "
        "duration_ms, rows_out, NULL AS run_id, result FROM app_job WHERE kind = "
        + db.placeholder
        + " AND status = 'succeeded' ORDER BY finished_at DESC LIMIT 1) t",
        [kind],
    )
    if row is None:
        return None
    row["started_at"] = as_utc(row["started_at"])
    row["finished_at"] = as_utc(row["finished_at"])
    row["as_of"] = as_date(row["as_of"])
    return row


def _fact_volume_alert(db: Db) -> dict:
    try:
        rows = db.query(
            "SELECT batch_id, facts_written, received_at FROM load_batch "
            "ORDER BY received_at DESC LIMIT 6"
        )
    except Exception as exc:  # pragma: no cover - the table always exists
        return {"id": "fact_volume_drop", "status": "skipped", "detail": str(exc)}
    if len(rows) < 2:
        return {
            "id": "fact_volume_drop",
            "status": "skipped",
            "detail": "fewer than two batches loaded; no trailing median to compare against",
        }
    latest = int(rows[0]["facts_written"] or 0)
    trailing = [int(row["facts_written"] or 0) for row in rows[1:]]
    median = statistics.median(trailing)
    if median and latest < median / 2:
        return {
            "id": "fact_volume_drop",
            "status": "firing",
            "severity": CRITICAL,
            "detail": f"latest batch wrote {latest:,} facts against a trailing median of {median:,.0f}",
        }
    return {
        "id": "fact_volume_drop",
        "status": "ok",
        "detail": f"latest batch {latest:,} facts, trailing median {median:,.0f}",
    }


def _schema_drift_alert(settings) -> dict:
    try:
        import pyarrow.parquet as pq

        from cip.warehouse.facts import FACT_COLUMNS
    except Exception as exc:  # pragma: no cover
        return {"id": "schema_drift", "status": "skipped", "detail": str(exc)}
    facts_dir = settings.paths().facts
    files = sorted(facts_dir.glob("*/*.parquet")) if facts_dir.exists() else []
    if not files:
        return {"id": "schema_drift", "status": "skipped", "detail": "no fact files on disk"}
    names = set(pq.ParquetFile(files[0]).schema_arrow.names)
    expected = set(FACT_COLUMNS) - {"business_month"}
    missing = sorted(expected - names)
    unexpected = sorted(names - expected - {"business_month"})
    if missing or unexpected:
        return {
            "id": "schema_drift",
            "status": "firing",
            "severity": CRITICAL,
            "detail": f"missing={missing} unexpected={unexpected} in {files[0].name}",
        }
    return {"id": "schema_drift", "status": "ok", "detail": f"{len(names)} columns as expected"}


def oncall_report(
    db: Db,
    *,
    settings,
    now: datetime,
    failed_window_hours: int = 24,
    rerun_command: str = "python -m worker --once --job-id {job_id}",
) -> dict:
    """What an on-call engineer opens at 3am.

    The question the page has to answer is "did last night's scoring run work
    and is the data fresh", so the page leads with exactly that, then lists what
    is broken, with the command that reruns the one thing that broke.
    """
    last_score = _last_successful(db, "rescore")
    freshness_rows = freshness_all(db)
    alerts: list[dict] = []

    deadline_hour = getattr(settings, "scoring_deadline_hour", 6)
    local_deadline = now.replace(hour=deadline_hour, minute=0, second=0, microsecond=0)
    if now >= local_deadline:
        fresh_today = (
            last_score is not None
            and last_score["finished_at"] is not None
            and last_score["finished_at"] >= local_deadline
        )
        alerts.append(
            {
                "id": "no_score_run_today",
                "status": "ok" if fresh_today else "firing",
                "severity": CRITICAL,
                "detail": (
                    f"last successful scoring run finished at {last_score['finished_at']}"
                    if last_score
                    else "no successful scoring run has ever been recorded"
                ),
            }
        )

    stale_datasets = []
    for row in freshness_rows:
        status, age_hours = _status(row, now)
        if status == STALE:
            stale_datasets.append(
                f"{row['dataset']} ({age_hours:.1f}h > {row['sla_hours']:.0f}h)"
            )
    alerts.append(
        {
            "id": "freshness_breach",
            "status": "firing" if stale_datasets else "ok",
            "severity": CRITICAL,
            "detail": ", ".join(stale_datasets) if stale_datasets else "every dataset inside its service level",
        }
    )

    failed = db.query(
        "SELECT job_id, kind, status, attempt, max_attempts, error, error_class, finished_at, "
        "as_of, input_hash FROM app_job WHERE status IN ('failed', 'dead_letter') "
        "ORDER BY finished_at DESC LIMIT 25"
    )
    recent_failed = [
        row
        for row in failed
        if row["finished_at"] is None
        or as_utc(row["finished_at"]) >= now - timedelta(hours=failed_window_hours)
    ]
    for row in recent_failed:
        row["finished_at"] = as_utc(row["finished_at"])
        row["as_of"] = as_date(row["as_of"])
        row["log_tail"] = job_log_tail(db, row["job_id"], limit=50)
        row["rerun_command"] = rerun_command.format(job_id=row["job_id"])
    alerts.append(
        {
            "id": "failed_jobs",
            "status": "firing" if recent_failed else "ok",
            "severity": CRITICAL,
            "detail": (
                f"{len(recent_failed)} failed or dead-lettered job(s) in the last "
                f"{failed_window_hours}h"
                if recent_failed
                else "no failed jobs"
            ),
        }
    )

    alerts.append(_fact_volume_alert(db))
    alerts.append(_schema_drift_alert(settings))

    mismatched = db.query(
        "SELECT audience_id, segment, checksum, verify_result FROM audience_export "
        "WHERE verify_result IS NOT NULL AND verify_result <> 'ok'"
    )
    alerts.append(
        {
            "id": "export_checksum_mismatch",
            "status": "firing" if mismatched else "ok",
            "severity": CRITICAL,
            "detail": (
                f"{len(mismatched)} export(s) failed verification: "
                + ", ".join(row["audience_id"] for row in mismatched)
                if mismatched
                else "every verified export matches its manifest"
            ),
        }
    )
    alerts.append(
        {
            "id": "null_rate_spike",
            "status": "not_implemented",
            "severity": INFO,
            "detail": (
                "the per-column null-rate check belongs to the ingestion check suite "
                "(cip/quality), which owns the fact table; this page links to it rather "
                "than duplicating it"
            ),
        }
    )

    counts = db.query(
        "SELECT status, count(*) AS n FROM app_job GROUP BY status ORDER BY status"
    )
    queue = {row["status"]: int(row["n"]) for row in counts}

    firing = [alert for alert in alerts if alert["status"] == "firing"]
    verdict = "failing" if firing else "ok"
    if not firing and any(alert["status"] == "not_implemented" for alert in alerts):
        verdict = "ok"

    return {
        "generated_at": now,
        "verdict": verdict,
        "question": "did last night's scoring run work, and is the data fresh?",
        "answer": {
            "last_successful_scoring_run": last_score,
            "score_data_age_hours": next(
                (
                    round((now - as_utc(row["refreshed_at"])).total_seconds() / 3600.0, 3)
                    for row in freshness_rows
                    if row["dataset"] == "customer_score" and row["refreshed_at"] is not None
                ),
                None,
            ),
            "fresh": verdict == "ok",
        },
        "freshness": [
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
                "status": _status(row, now)[0],
                "age_hours": (
                    None
                    if _status(row, now)[1] is None
                    else round(_status(row, now)[1], 3)
                ),
            }
            for row in freshness_rows
        ],
        "alerts": alerts,
        "failed_runs": recent_failed,
        "queue": queue,
    }


def job_log_tail(db: Db, job_id: str, limit: int = 50) -> list[dict]:
    rows = db.query(
        "SELECT ts, level, message FROM job_log WHERE job_id = " + db.placeholder
        + " ORDER BY seq DESC LIMIT " + db.placeholder,
        [job_id, int(limit)],
    )
    for row in rows:
        row["ts"] = as_utc(row["ts"])
    return list(reversed(rows))
