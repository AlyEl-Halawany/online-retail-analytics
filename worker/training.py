"""Train a churn candidate, backtest it against the incumbent, and gate it.

The target is **churn risk over 90 days**: the probability that a customer makes
no purchase in the 90 days after the snapshot's ``as_of``. Not customer value:
the analytics workstream serves BG/NBD for value, and a second value model here
would be two answers to one question with different numbers. Churn is also the
question the rule-based RFM score answers worst, because it folds recency and
value together into one rank.

Where the numbers come from, and where they cannot:

* **Features** are the foundation's ``feature_snapshot`` rows. Nothing is
  recomputed here.
* **Labels** are read from the warehouse: did this customer buy anything in the
  window after ``as_of``? A snapshot whose 90-day window runs past the end of
  the data is *censored* and is excluded, because a label you cannot observe is
  not a label.
* If what is left cannot support a train and a holdout, the trainer does not fit
  anything. It registers ``insufficient_history`` with the reason, and the
  registry says so where the model would be. Fitting a model that cannot be
  validated would put a number on the page that nobody could defend.

The split is time-based, not random: the holdout is the **latest** usable
snapshot, and everything before it is training. A random split on snapshots
leaks the future into the training set through customers who appear in both, and
that is exactly the mistake a backtest exists to avoid.

The gate compares the candidate to the **incumbent on the same holdout**: the
rule-based source's own churn signal (a customer in an at-risk or hibernating
segment is predicted to churn). A candidate has to beat that by a stated margin
and clear a stated floor, or it is rejected and the registry records why.
"""

from __future__ import annotations

import hashlib
import json
import math
from datetime import date, timedelta

import numpy as np

from api.db.store import Db, as_date
from api.guard.executor import run_duckdb
from api.repositories import models as registry
from api.repositories.customers import surrogate_id
from api.settings import Settings
from cip.config import FEATURE_SET_VERSION

from . import drift as drift_mod
from .model import CHURN_WINDOW_DAYS, FEATURES, feature_vector, incumbent_prediction, predict
from .scoring import RULE_MODEL_VERSION, load_snapshot

#: The gate the trainer applies. Defined in the registry so the API publishes the
#: same numbers the decision was made with; the incumbent is named separately on
#: every row, because it changes when a new model is promoted.
GATE = dict(registry.PROMOTION_GATE)

#: A model fitted on a handful of rows is not a model. These floors are the
#: reason the trainer refuses rather than fits.
MIN_TRAIN_ROWS = 200
MIN_HOLDOUT_ROWS = 50
MIN_SNAPSHOTS = 2

#: Standardisation, so gradient descent on features in different units
#: converges in a fixed number of steps without tuning.
ITERATIONS = 500
LEARNING_RATE = 0.5
L2 = 1e-4


# ---------------------------------------------------------------------------
# Features and labels
# ---------------------------------------------------------------------------


def window_end(as_of: date) -> date:
    return as_of + timedelta(days=CHURN_WINDOW_DAYS)


def label_rows(paths, as_of: date, timeout: float = 120.0) -> dict[str, int]:
    """Who bought inside the window after ``as_of``. ``1`` means churned.

    One scan of the fact table per snapshot, grouped by customer: this is the
    only place in the tier that reads facts for a model, and it runs in the
    trainer, never on a request.
    """
    result = run_duckdb(
        paths,
        f"""
        SELECT customer_key,
               max(CASE WHEN fact_kind = 'sale' AND business_date > ? AND business_date <= ?
                        THEN 1 ELSE 0 END) AS bought
        FROM fact_current
        WHERE is_product AND customer_key IS NOT NULL
        GROUP BY customer_key
        """,
        [as_of, window_end(as_of)],
        timeout_seconds=timeout,
        row_cap=2_000_000,
    )
    return {str(row[0]): 1 - int(row[1] or 0) for row in result.rows}


def observation_limit(paths) -> date | None:
    """The last date the warehouse can speak about."""
    result = run_duckdb(
        paths, "SELECT max(business_date) FROM fact_current", [], timeout_seconds=60.0, row_cap=1
    )
    if not result.rows or result.rows[0][0] is None:
        return None
    return as_date(result.rows[0][0])


def snapshot_as_ofs(db: Db, feature_set_version: str = FEATURE_SET_VERSION) -> list[date]:
    rows = db.query(
        "SELECT DISTINCT as_of FROM feature_snapshot WHERE feature_set_version = "
        + db.placeholder + " ORDER BY as_of",
        [feature_set_version],
    )
    return [as_date(row["as_of"]) for row in rows]


def build_frame(db: Db, paths, *, as_ofs: list[date]) -> tuple[list[dict], list[date], list[date]]:
    """Rows of (features, label, as_of), plus the usable and censored snapshots."""
    limit = observation_limit(paths)
    usable: list[date] = []
    censored: list[date] = []
    frame: list[dict] = []
    for as_of in as_ofs:
        if limit is None or window_end(as_of) > limit:
            censored.append(as_of)
            continue
        batch = load_snapshot(db, as_of=as_of, feature_set_version=FEATURE_SET_VERSION)
        if not batch.rows:
            censored.append(as_of)
            continue
        labels = label_rows(paths, as_of)
        keys = {
            surrogate_id(row["customer_key"]): row["customer_key"]
            for row in db.query(
                "SELECT customer_key FROM feature_snapshot WHERE as_of = " + db.placeholder
                + " AND feature_set_version = " + db.placeholder,
                [as_of, FEATURE_SET_VERSION],
            )
        }
        rows = []
        for row in batch.rows:
            label = labels.get(keys.get(row.customer_id, row.customer_id))
            if label is None:
                # A customer in the snapshot with no fact at all cannot be
                # labelled: unknown, not churned.
                continue
            rows.append(
                {
                    "as_of": as_of,
                    "customer_id": row.customer_id,
                    "segment": row.segment,
                    "features": feature_vector(row),
                    "label": label,
                }
            )
        if rows:
            usable.append(as_of)
            frame.extend(rows)
    return frame, usable, censored


# ---------------------------------------------------------------------------
# The model
# ---------------------------------------------------------------------------


def _matrix(rows: list[dict]) -> tuple[np.ndarray, np.ndarray]:
    X = np.array([[row["features"][name] for name in FEATURES] for row in rows], dtype=float)
    y = np.array([row["label"] for row in rows], dtype=float)
    return X, y


def fit(rows: list[dict]) -> dict:
    """Logistic regression by gradient descent. Deterministic, no randomness."""
    X, y = _matrix(rows)
    mean = X.mean(axis=0)
    std = X.std(axis=0)
    std[std == 0] = 1.0
    Z = (X - mean) / std
    weights = np.zeros(Z.shape[1])
    bias = 0.0
    n = len(y)
    for _ in range(ITERATIONS):
        logits = Z @ weights + bias
        predictions = 1.0 / (1.0 + np.exp(-logits))
        error = predictions - y
        weights -= LEARNING_RATE * (Z.T @ error / n + L2 * weights)
        bias -= LEARNING_RATE * error.mean()
    return {
        "kind": registry.KIND_LOGISTIC,
        "features": list(FEATURES),
        "mean": [float(value) for value in mean],
        "std": [float(value) for value in std],
        "weights": [float(value) for value in weights],
        "bias": float(bias),
        "iterations": ITERATIONS,
        "learning_rate": LEARNING_RATE,
        "l2": L2,
    }


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------


def auc(labels: list[int], scores: list[float]) -> float | None:
    """Rank-based AUC, ties averaged. ``None`` when only one class is present."""
    pairs = sorted(zip(scores, labels))
    positives = sum(labels)
    negatives = len(labels) - positives
    if positives == 0 or negatives == 0:
        return None
    rank_sum = 0.0
    index = 0
    while index < len(pairs):
        end = index
        while end + 1 < len(pairs) and pairs[end + 1][0] == pairs[index][0]:
            end += 1
        average_rank = (index + end) / 2 + 1
        for position in range(index, end + 1):
            if pairs[position][1] == 1:
                rank_sum += average_rank
        index = end + 1
    return (rank_sum - positives * (positives + 1) / 2) / (positives * negatives)


def log_loss(labels: list[int], scores: list[float]) -> float | None:
    if not labels:
        return None
    total = 0.0
    for label, score in zip(labels, scores):
        p = min(max(score, 1e-12), 1 - 1e-12)
        total += -(label * math.log(p) + (1 - label) * math.log(1 - p))
    return total / len(labels)


def brier(labels: list[int], scores: list[float]) -> float | None:
    if not labels:
        return None
    return sum((score - label) ** 2 for label, score in zip(labels, scores)) / len(labels)


def metrics_for(rows: list[dict], scores: list[float]) -> dict:
    labels = [row["label"] for row in rows]
    ranking = auc(labels, scores)
    return {
        "rows": len(rows),
        "base_rate": round(sum(labels) / len(labels), 4) if labels else None,
        "auc": None if ranking is None else round(ranking, 4),
        "log_loss": None if log_loss(labels, scores) is None else round(log_loss(labels, scores), 4),
        "brier": None if brier(labels, scores) is None else round(brier(labels, scores), 4),
    }


# ---------------------------------------------------------------------------
# The gate
# ---------------------------------------------------------------------------


def decide(candidate: dict, incumbent: dict, gate: dict = GATE) -> tuple[str, str, float | None]:
    """The promotion rule, as a pure function of two metric blocks.

    Kept separate from training so it can be tested with numbers instead of a
    fitted model, and so the rule that made a decision is the rule written into
    the registry row.
    """
    candidate_auc = candidate.get("auc")
    incumbent_auc = incumbent.get("auc")
    if candidate_auc is None:
        return (
            registry.DECISION_REJECTED,
            "the candidate could not be scored on the holdout (only one class present)",
            None,
        )
    if incumbent_auc is None:
        # The incumbent has no ranking on this holdout; fall back to the floor.
        if candidate_auc >= gate["min_auc"]:
            return (
                registry.DECISION_PROMOTED,
                f"holdout AUC {candidate_auc:.4f} clears the {gate['min_auc']:.2f} floor "
                "and the incumbent could not be ranked on these rows",
                None,
            )
        return (
            registry.DECISION_REJECTED,
            f"holdout AUC {candidate_auc:.4f} is below the {gate['min_auc']:.2f} floor",
            None,
        )
    delta = candidate_auc - incumbent_auc
    if candidate_auc < gate["min_auc"]:
        return (
            registry.DECISION_REJECTED,
            f"holdout AUC {candidate_auc:.4f} is below the {gate['min_auc']:.2f} floor, "
            f"even though the incumbent scored {incumbent_auc:.4f}",
            round(delta, 4),
        )
    if delta < gate["min_gain"]:
        return (
            registry.DECISION_REJECTED,
            f"holdout AUC {candidate_auc:.4f} against the incumbent's {incumbent_auc:.4f} "
            f"is a gain of {delta:+.4f}, below the {gate['min_gain']:.2f} required; "
            "the incumbent stays",
            round(delta, 4),
        )
    return (
        registry.DECISION_PROMOTED,
        f"holdout AUC {candidate_auc:.4f} against the incumbent's {incumbent_auc:.4f} "
        f"is a gain of {delta:+.4f}, above the {gate['min_gain']:.2f} required",
        round(delta, 4),
    )


# ---------------------------------------------------------------------------
# The run
# ---------------------------------------------------------------------------


def _version_name(as_of: date, artifact: dict | None, decision: str) -> str:
    digest = hashlib.sha256(
        json.dumps(artifact or {"decision": decision}, sort_keys=True, default=str).encode()
    ).hexdigest()[:8]
    return f"churn-logit-{as_of:%Y%m%d}-{digest}"


def train(
    db: Db,
    settings: Settings,
    *,
    as_of: date,
    run_id: str | None = None,
    log=None,
    min_train_rows: int = MIN_TRAIN_ROWS,
    min_holdout_rows: int = MIN_HOLDOUT_ROWS,
    gate: dict = GATE,
    promote: bool = True,
    now=None,
) -> dict:
    """Fit, backtest, gate and (if it wins) promote. Returns the registry row."""
    say = log or (lambda level, message: None)
    paths = settings.paths()
    as_ofs = snapshot_as_ofs(db)
    frame, usable, censored = build_frame(db, paths, as_ofs=as_ofs)
    say("info", f"{len(as_ofs)} snapshot(s), {len(usable)} usable, {len(censored)} censored")

    def insufficient(reason: str) -> dict:
        say("warning", f"not training: {reason}")
        version = f"churn-logit-{as_of:%Y%m%d}-unfitted"
        existing = registry.get(db, version)
        if existing is not None:
            # A rerun of the same job for the same as_of is the same answer, not
            # a second row: the convention every handler here follows.
            say("info", f"{version} already recorded; returning it")
            return existing
        row = registry.register(
            db,
            model_version=version,
            kind=registry.KIND_LOGISTIC,
            target=registry.TARGET_CHURN_90D,
            status=registry.STATUS_INSUFFICIENT,
            as_of=as_of,
            training_start=usable[0] if usable else None,
            training_end=usable[-1] if usable else None,
            holdout_as_of=None,
            train_rows=0,
            holdout_rows=0,
            metrics=None,
            incumbent_version=RULE_MODEL_VERSION,
            incumbent_metrics=None,
            gate=gate,
            delta_auc=None,
            decision=registry.DECISION_INSUFFICIENT,
            decision_reason=reason,
            artifact=None,
            run_id=run_id,
            now=now,
        )
        return row

    if len(usable) < MIN_SNAPSHOTS:
        return insufficient(
            f"{len(usable)} usable snapshot(s) and {len(censored)} censored: a churn label "
            f"needs {CHURN_WINDOW_DAYS} days of facts after the snapshot's as_of, so at least "
            f"{MIN_SNAPSHOTS} snapshots are needed to hold one out"
        )

    holdout_as_of = usable[-1]
    train_rows = [row for row in frame if row["as_of"] < holdout_as_of]
    holdout_rows = [row for row in frame if row["as_of"] == holdout_as_of]
    if len(train_rows) < min_train_rows:
        return insufficient(
            f"{len(train_rows)} training rows, below the {min_train_rows} this gate requires "
            f"before a fit means anything"
        )
    if len(holdout_rows) < min_holdout_rows:
        return insufficient(
            f"{len(holdout_rows)} holdout rows, below the {min_holdout_rows} this gate requires "
            f"before a comparison means anything"
        )

    artifact = fit(train_rows)
    scores = [predict(artifact, row["features"]) for row in holdout_rows]
    candidate_metrics = metrics_for(holdout_rows, scores)
    incumbent_scores = [incumbent_prediction(row["segment"]) for row in holdout_rows]
    incumbent_metrics = metrics_for(holdout_rows, incumbent_scores)
    decision, reason, delta = decide(candidate_metrics, incumbent_metrics, gate)
    say(
        "info",
        f"holdout AUC candidate {candidate_metrics['auc']} vs incumbent "
        f"{incumbent_metrics['auc']}: {decision}",
    )

    artifact["reference"] = drift_mod.reference_distribution(
        [row["features"] for row in train_rows],
        [predict(artifact, row["features"]) for row in train_rows],
    )
    artifact["trained_as_ofs"] = [str(value) for value in usable[:-1]]
    artifact["holdout_as_of"] = str(holdout_as_of)

    version = _version_name(as_of, artifact, decision)
    existing = registry.get(db, version)
    if existing is not None:
        say("info", f"{version} already registered; returning it unchanged")
        return existing
    row = registry.register(
        db,
        model_version=version,
        kind=registry.KIND_LOGISTIC,
        target=registry.TARGET_CHURN_90D,
        status=registry.STATUS_CANDIDATE,
        as_of=as_of,
        training_start=usable[0],
        training_end=usable[-2],
        holdout_as_of=holdout_as_of,
        train_rows=len(train_rows),
        holdout_rows=len(holdout_rows),
        metrics=candidate_metrics,
        incumbent_version=RULE_MODEL_VERSION,
        incumbent_metrics=incumbent_metrics,
        gate={**gate, "incumbent": RULE_MODEL_VERSION},
        delta_auc=delta,
        decision=decision,
        decision_reason=reason,
        artifact=artifact,
        run_id=run_id,
        now=now,
    )
    if decision == registry.DECISION_PROMOTED and promote:
        row = registry.promote(db, version, actor=f"worker:{run_id or 'manual'}", now=now)
        say("info", f"promoted {version}")
    return row
