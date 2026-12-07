"""The model's runtime half: features in, churn probability out.

Kept apart from the trainer so the worker can score without importing anything
that fits, and so the trainer can use exactly the same feature transform the
scoring path uses. If these two ever diverged, the backtest would be measuring a
different model from the one in production, which is the quiet way a model
project goes wrong.
"""

from __future__ import annotations

import math

#: The window a churn label covers, in days.
CHURN_WINDOW_DAYS = 90

#: Features, in the order the artifact stores them. All numeric, all from the
#: snapshot: a feature the scoring path cannot reproduce cannot be a feature.
FEATURES = (
    "recency_days",
    "frequency_orders",
    "log_monetary_net",
    "avg_order_value",
    "distinct_products",
    "active_months",
    "return_rate",
    "trend_ratio",
)

#: What the rule-based source implies as a churn signal: its segments are
#: recency-based, so a customer in one of these is the incumbent's "will churn".
INCUMBENT_CHURN_SEGMENTS = frozenset(
    {"at_risk", "at_risk_low_value", "hibernating", "cannot_lose"}
)


def feature_vector(row) -> dict[str, float]:
    """One snapshot row as the model's inputs, in the model's units.

    Missing values take the value that means "nothing observed" rather than
    being dropped: a customer with no return history is not a customer to throw
    away, and dropping rows would change the population the model is scored on.
    """
    monetary = float(row.monetary_net or 0)
    return {
        "recency_days": float(row.recency_days if row.recency_days is not None else -1),
        "frequency_orders": float(row.frequency_orders or 0),
        "log_monetary_net": math.log1p(max(monetary, 0.0)),
        "avg_order_value": float(row.avg_order_value or 0),
        "distinct_products": float(row.distinct_products or 0),
        "active_months": float(row.active_months or 0),
        "return_rate": float(row.return_rate if row.return_rate is not None else 0.0),
        "trend_ratio": float(row.trend_ratio if row.trend_ratio is not None else 1.0),
    }


def predict(artifact: dict, feature_row: dict) -> float:
    """One customer's churn probability, from the stored artifact alone."""
    total = float(artifact["bias"])
    for name, mean, std, weight in zip(
        artifact["features"], artifact["mean"], artifact["std"], artifact["weights"]
    ):
        value = float(feature_row.get(name, 0.0))
        total += weight * ((value - mean) / (std or 1.0))
    return 1.0 / (1.0 + math.exp(-total))


def incumbent_prediction(segment: str | None) -> float:
    """The rule-based source's churn signal, as a hard 0 or 1."""
    return 1.0 if (segment or "") in INCUMBENT_CHURN_SEGMENTS else 0.0
