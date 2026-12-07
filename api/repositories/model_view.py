"""The read model the model routes serve.

The registry rows are already the shape an operator needs; this module adds the
three things a page cannot work out for itself: which version is live, whether
that is any version at all, and what the current drift reading means against the
thresholds that produced it.

Nothing here recomputes a number. A metric comes from the row that was judged on
it, and a missing metric stays missing with a reason rather than becoming a zero.
"""

from __future__ import annotations

from api.repositories import models as registry

#: What each drift band means, in the words the endpoint publishes. Stated once,
#: next to the thresholds, so a page never has to guess what "watch" implies.
DRIFT_MEANING = {
    "ok": "the scored population looks like the training window; nothing to do",
    "watch": (
        "one or more inputs have moved; the scores are still served and worth "
        "reading with that in mind, and the next retrain should use recent data"
    ),
    "alert": (
        "the population has moved far from the training window, so the scores are "
        "less trustworthy than the backtest says; retrain before acting on them"
    ),
}


def _summary(row: dict | None) -> dict | None:
    if row is None:
        return None
    return {
        "model_version": row["model_version"],
        "kind": row["kind"],
        "target": row["target"],
        "status": row["status"],
        "decision": row["decision"],
        "decision_reason": row["decision_reason"],
        "as_of": row["as_of"],
        "training_start": row["training_start"],
        "training_end": row["training_end"],
        "holdout_as_of": row["holdout_as_of"],
        "train_rows": row["train_rows"],
        "holdout_rows": row["holdout_rows"],
        "metrics": row["metrics"],
        "incumbent_version": row["incumbent_version"],
        "incumbent_metrics": row["incumbent_metrics"],
        "delta_auc": row["delta_auc"],
        "computed_at": row["computed_at"],
        "promoted_at": row["promoted_at"],
        "promoted_by": row["promoted_by"],
    }


def detail(row: dict | None) -> dict | None:
    """One version in full, including the artifact that makes it reproducible."""
    if row is None:
        return None
    out = _summary(row)
    artifact = row.get("artifact") or {}
    out["gate"] = row["gate"]
    out["artifact"] = {
        "kind": artifact.get("kind"),
        "features": artifact.get("features"),
        "weights": artifact.get("weights"),
        "bias": artifact.get("bias"),
        "mean": artifact.get("mean"),
        "std": artifact.get("std"),
        "iterations": artifact.get("iterations"),
        "learning_rate": artifact.get("learning_rate"),
        "l2": artifact.get("l2"),
        "trained_as_ofs": artifact.get("trained_as_ofs"),
        "holdout_as_of": artifact.get("holdout_as_of"),
        "has_reference_window": bool(artifact.get("reference")),
    } if artifact else None
    return out


def overview(db, *, limit: int = 20) -> dict:
    """Everything a model page needs in one read: what is live, what was tried."""
    live = registry.promoted(db)
    versions = registry.list_versions(db, limit=limit)
    warnings: list[str] = []
    if live is None:
        warnings.append(
            "no model version is promoted, so the worker is scoring with the rule-based "
            "source; run a train_model job to produce a candidate"
        )
    if not versions:
        warnings.append("no candidate has ever been registered")
    drift = registry.latest_drift(db)
    return {
        "promoted": _summary(live),
        "versions": [_summary(row) for row in versions],
        "gate": registry.PROMOTION_GATE,
        "drift": drift_view(drift) if drift else None,
        "warnings": warnings,
    }


def drift_view(row: dict | None) -> dict | None:
    if row is None:
        return None
    thresholds = row.get("thresholds") or registry.DRIFT_THRESHOLDS
    return {
        "model_version": row["model_version"],
        "as_of": row["as_of"],
        "run_id": row["run_id"],
        "status": row["status"],
        "status_meaning": DRIFT_MEANING.get(row["status"]),
        "max_feature_psi": row["max_feature_psi"],
        "prediction_psi": row["prediction_psi"],
        "features": row["feature_psi"],
        "reference_as_of": row["reference_as_of"],
        "thresholds": thresholds,
        "threshold_meaning": thresholds.get("meaning") if isinstance(thresholds, dict) else None,
        "rows": row["rows"],
        "computed_at": row["computed_at"],
    }


def drift_history(db, *, model_version: str | None = None, limit: int = 30) -> dict:
    rows = registry.drift_history(db, limit=limit, model_version=model_version)
    live = registry.promoted(db)
    version = model_version or (live["model_version"] if live else None)
    warnings: list[str] = []
    if version is None:
        warnings.append("no model version is promoted and none was named, so there is no series")
    elif not rows:
        warnings.append(
            f"no drift has been recorded for {version}; drift is written by a scoring run "
            "under that model"
        )
    return {
        "model_version": version,
        "series": [drift_view(row) for row in rows],
        "count": len(rows),
        "warnings": warnings,
    }
