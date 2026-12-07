"""The model registry and the drift record.

Two tables and one rule: **a decision, once written, is read again and never
edited.** A candidate carries the metrics it was judged on, the incumbent it was
judged against, the gate that made the call and the reason it went the way it
did. Promotion moves ``status`` and stamps who did it; it does not touch the
verdict. On Postgres a trigger refuses the edit as well.

The registry is also what makes promotion a data change rather than a deploy:
the worker asks for the promoted version on every run, so promoting a candidate
changes what tonight's scores say without a code change or a restart.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from decimal import Decimal

from ..db.store import Db, as_date, as_utc

#: What the model predicts. Churn risk, not value: the value side is BG/NBD,
#: which the analytics workstream serves, and a second value model here would be
#: two answers to one question.
TARGET_CHURN_90D = "churn_risk_90d"

KIND_LOGISTIC = "logistic_churn"
KIND_RULE = "rule_baseline"

STATUS_CANDIDATE = "candidate"
STATUS_PROMOTED = "promoted"
STATUS_RETIRED = "retired"
STATUS_REJECTED = "rejected"
STATUS_INSUFFICIENT = "insufficient_history"

#: The promotion rule, in one place: the trainer applies it, every registry row
#: records the copy it was judged under, and the API publishes it so a reader can
#: see the threshold a candidate had to clear.
PROMOTION_GATE = {
    "metric": "auc",
    "min_gain": 0.01,
    "min_auc": 0.55,
    "holdout": "latest usable snapshot, never used in training",
    "meaning": (
        "a candidate is promoted only if its holdout AUC beats the incumbent's on the "
        "same rows by at least min_gain and is at least min_auc; anything else is "
        "rejected, the reason is recorded, and the incumbent keeps scoring"
    ),
}

DECISION_PROMOTED = "promoted"
DECISION_REJECTED = "rejected"
DECISION_INSUFFICIENT = "insufficient_history"


def _row(row: dict | None) -> dict | None:
    if row is None:
        return None
    out = dict(row)
    for key in ("metrics", "incumbent_metrics", "gate", "artifact"):
        raw = out.get(key)
        out[key] = json.loads(raw) if raw else None
    for key in ("as_of", "training_start", "training_end", "holdout_as_of"):
        out[key] = as_date(out.get(key))
    for key in ("computed_at", "promoted_at"):
        out[key] = as_utc(out.get(key))
    if out.get("delta_auc") is not None:
        out["delta_auc"] = float(out["delta_auc"])
    return out


def get(db: Db, model_version: str) -> dict | None:
    return _row(
        db.one(
            "SELECT * FROM model_version WHERE model_version = " + db.placeholder,
            [model_version],
        )
    )


def promoted(db: Db) -> dict | None:
    """The version the worker must score with, or ``None`` when nothing is promoted."""
    rows = db.query(
        "SELECT * FROM model_version WHERE status = " + db.placeholder
        + " ORDER BY promoted_at DESC, computed_at DESC LIMIT 1",
        [STATUS_PROMOTED],
    )
    return _row(rows[0]) if rows else None


def list_versions(db: Db, *, limit: int = 50, status: str | None = None) -> list[dict]:
    sql = (
        "SELECT model_version, kind, target, status, as_of, training_start, training_end, "
        "holdout_as_of, train_rows, holdout_rows, metrics, incumbent_version, "
        "incumbent_metrics, gate, delta_auc, decision, decision_reason, run_id, computed_at, "
        "promoted_at, promoted_by FROM model_version"
    )
    params: list = []
    if status:
        sql += " WHERE status = " + db.placeholder
        params.append(status)
    sql += " ORDER BY computed_at DESC LIMIT " + db.placeholder
    params.append(int(limit))
    return [_row(row) for row in db.query(sql, params)]


def register(
    db: Db,
    *,
    model_version: str,
    kind: str,
    target: str,
    status: str,
    as_of: date | None,
    training_start: date | None,
    training_end: date | None,
    holdout_as_of: date | None,
    train_rows: int | None,
    holdout_rows: int | None,
    metrics: dict | None,
    incumbent_version: str | None,
    incumbent_metrics: dict | None,
    gate: dict,
    delta_auc: float | None,
    decision: str,
    decision_reason: str,
    artifact: dict | None,
    run_id: str | None,
    now: datetime | None = None,
) -> dict:
    """Write one candidate and its verdict. Re-registering a version is refused."""
    existing = get(db, model_version)
    if existing is not None:
        raise ValueError(f"model version {model_version!r} is already registered")
    clock = now or datetime.now(timezone.utc)
    db.execute(
        "INSERT INTO model_version (model_version, kind, target, status, as_of, training_start, "
        "training_end, holdout_as_of, train_rows, holdout_rows, metrics, incumbent_version, "
        "incumbent_metrics, gate, delta_auc, decision, decision_reason, artifact, run_id, "
        "computed_at) VALUES (" + ", ".join([db.placeholder] * 20) + ")",
        [
            model_version,
            kind,
            target,
            status,
            as_of,
            training_start,
            training_end,
            holdout_as_of,
            train_rows,
            holdout_rows,
            json.dumps(metrics, default=str) if metrics is not None else None,
            incumbent_version,
            json.dumps(incumbent_metrics, default=str) if incumbent_metrics is not None else None,
            json.dumps(gate, default=str),
            None if delta_auc is None else Decimal(str(round(delta_auc, 4))),
            decision,
            decision_reason,
            json.dumps(artifact, default=str) if artifact is not None else None,
            run_id,
            clock,
        ],
    )
    return get(db, model_version)


def promote(db: Db, model_version: str, *, actor: str, now: datetime | None = None) -> dict:
    """Make ``model_version`` the promoted one and retire whatever held it.

    Only a candidate whose own verdict was ``promoted`` may be promoted: the gate
    is the trainer's decision, and this function must not be a way around it.
    """
    clock = now or datetime.now(timezone.utc)
    candidate = get(db, model_version)
    if candidate is None:
        raise KeyError(model_version)
    if candidate["decision"] != DECISION_PROMOTED:
        raise ValueError(
            f"{model_version} was not judged promotable ({candidate['decision']}: "
            f"{candidate['decision_reason']})"
        )
    if candidate["status"] == STATUS_PROMOTED:
        return candidate
    with db.tx():
        db.execute(
            "UPDATE model_version SET status = " + db.placeholder
            + ", promoted_at = " + db.placeholder + ", promoted_by = " + db.placeholder
            + " WHERE status = " + db.placeholder,
            [STATUS_RETIRED, clock, actor, STATUS_PROMOTED],
        )
        db.execute(
            "UPDATE model_version SET status = " + db.placeholder
            + ", promoted_at = " + db.placeholder + ", promoted_by = " + db.placeholder
            + " WHERE model_version = " + db.placeholder,
            [STATUS_PROMOTED, clock, actor, model_version],
        )
    return get(db, model_version)


# ---------------------------------------------------------------------------
# Drift
# ---------------------------------------------------------------------------

#: PSI bands, and what they mean. Carried with every stored number so a reader
#: never has to know the convention: below 0.10 the population is materially the
#: same, 0.10 to 0.25 is a shift worth watching, above 0.25 the model is being
#: asked about people it was not trained on.
DRIFT_THRESHOLDS = {
    "watch": 0.10,
    "alert": 0.25,
    "meaning": (
        "population stability index between the run's feature distribution and the "
        "reference window the promoted model was trained and backtested on; "
        "below 0.10 stable, 0.10-0.25 watch, at or above 0.25 alert"
    ),
}


def drift_status(psi: float) -> str:
    if psi >= DRIFT_THRESHOLDS["alert"]:
        return "alert"
    if psi >= DRIFT_THRESHOLDS["watch"]:
        return "watch"
    return "ok"


def record_drift(
    db: Db,
    *,
    model_version: str,
    as_of: date,
    run_id: str,
    feature_psi: list[dict],
    prediction_psi: float | None,
    reference_as_of: date | None,
    rows: int,
    now: datetime | None = None,
) -> dict:
    clock = now or datetime.now(timezone.utc)
    observed = [entry["psi"] for entry in feature_psi if entry.get("psi") is not None]
    max_feature = max(observed) if observed else 0.0
    status = drift_status(max(max_feature, prediction_psi or 0.0))
    db.execute(
        "DELETE FROM model_drift WHERE model_version = " + db.placeholder
        + " AND as_of = " + db.placeholder,
        [model_version, as_of],
    )
    db.execute(
        "INSERT INTO model_drift (model_version, as_of, run_id, feature_psi, prediction_psi, "
        "max_feature_psi, status, reference_as_of, thresholds, rows, computed_at) VALUES ("
        + ", ".join([db.placeholder] * 11) + ")",
        [
            model_version,
            as_of,
            run_id,
            json.dumps(feature_psi, default=str),
            None if prediction_psi is None else Decimal(str(round(prediction_psi, 6))),
            Decimal(str(round(max_feature, 6))),
            status,
            reference_as_of,
            json.dumps(DRIFT_THRESHOLDS),
            int(rows),
            clock,
        ],
    )
    return latest_drift(db, model_version)


def _drift_row(row: dict) -> dict:
    out = dict(row)
    out["feature_psi"] = json.loads(out["feature_psi"])
    out["thresholds"] = json.loads(out["thresholds"])
    out["as_of"] = as_date(out["as_of"])
    out["reference_as_of"] = as_date(out.get("reference_as_of"))
    out["computed_at"] = as_utc(out["computed_at"])
    for key in ("prediction_psi", "max_feature_psi"):
        out[key] = None if out.get(key) is None else float(out[key])
    return out


def latest_drift(db: Db, model_version: str | None = None) -> dict | None:
    if model_version is None:
        current = promoted(db)
        model_version = current["model_version"] if current else None
    if model_version is None:
        return None
    row = db.one(
        "SELECT * FROM model_drift WHERE model_version = " + db.placeholder
        + " ORDER BY as_of DESC LIMIT 1",
        [model_version],
    )
    return _drift_row(row) if row else None


def drift_history(db: Db, *, limit: int = 30, model_version: str | None = None) -> list[dict]:
    sql = "SELECT * FROM model_drift"
    params: list = []
    if model_version:
        sql += " WHERE model_version = " + db.placeholder
        params.append(model_version)
    sql += " ORDER BY as_of DESC LIMIT " + db.placeholder
    params.append(int(limit))
    return [_drift_row(row) for row in db.query(sql, params)]
