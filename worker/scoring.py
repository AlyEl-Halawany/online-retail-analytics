"""The default scoring source, and the snapshot reader it scores.

This is the *fallback* implementation of :class:`api.contract.scoring.ScoreSource`:
it derives scores from the feature layer's rule-based RFM fields. It exists so
the API has something real to serve before the model workstream lands, and so
the contract has a working example on both sides of the boundary.

What it deliberately does not do: invent a lifetime value. There is no BG/NBD
here, so there is no ``expected_90d_value`` and no ``p_alive``. A rank is
honest; a number with no model behind it is the thing the audit called out.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Iterable

from api.contract.scoring import (
    METRIC_MONETARY_NET,
    METRIC_RFM_SCORE,
    METRIC_UNITS,
    SOURCE_RULE,
    FeatureSnapshotRow,
    ModelDescriptor,
    ScoreRow,
    SnapshotBatch,
)
from api.db.store import Db, as_date
from api.repositories.customers import surrogate_id

#: The rule-based scoring source's own version. Bumping it is how a change to
#: the mapping lands without relabelling history.
RULE_MODEL_VERSION = "rfm-rules-1"


def load_snapshot(
    db: Db,
    *,
    as_of: date,
    feature_set_version: str,
) -> SnapshotBatch:
    """Read one snapshot out of the foundation's ``feature_snapshot`` table."""
    rows = db.query(
        "SELECT customer_key, as_of, feature_set_version, segment, rfm_score, "
        "recency_days, frequency_orders, monetary_net, avg_order_value, trend_ratio, "
        "distinct_products, active_months, return_rate FROM feature_snapshot "
        "WHERE as_of = " + db.placeholder + " AND feature_set_version = " + db.placeholder
        + " ORDER BY customer_key",
        [as_of, feature_set_version],
    )
    feature_run = db.scalar(
        "SELECT run_id FROM feature_run WHERE as_of = " + db.placeholder
        + " AND feature_set_version = " + db.placeholder
        + " ORDER BY computed_at DESC LIMIT 1",
        [as_of, feature_set_version],
    )
    typed = tuple(
        FeatureSnapshotRow(
            customer_id=surrogate_id(row["customer_key"]),
            as_of=as_date(row["as_of"]),
            feature_set_version=row["feature_set_version"],
            segment=row["segment"] or "unclassified",
            rfm_score=int(row["rfm_score"] or 0),
            recency_days=None if row["recency_days"] is None else int(row["recency_days"]),
            frequency_orders=int(row["frequency_orders"] or 0),
            monetary_net=Decimal(str(row["monetary_net"] or 0)),
            avg_order_value=(
                None if row["avg_order_value"] is None else Decimal(str(row["avg_order_value"]))
            ),
            trend_ratio=None if row["trend_ratio"] is None else float(row["trend_ratio"]),
            distinct_products=int(row["distinct_products"] or 0),
            active_months=int(row["active_months"] or 0),
            return_rate=None if row["return_rate"] is None else float(row["return_rate"]),
        )
        for row in rows
    )
    return SnapshotBatch(
        as_of=as_of,
        feature_set_version=feature_set_version,
        rows=typed,
        feature_run_id=None if feature_run is None else str(feature_run),
    )


class RuleBasedScoreSource:
    """Scores from the rule-based segment, with a percentile per metric."""

    def describe(self) -> ModelDescriptor:
        return ModelDescriptor(
            model_version=RULE_MODEL_VERSION,
            feature_set_version="fs1",
            source=SOURCE_RULE,
            metrics={"note": "rule-based RFM; no lifetime value is estimated"},
            gates={"requires_model": False},
            described_at=datetime.now(timezone.utc),
        )

    def score(self, batch: SnapshotBatch, *, run_id: str) -> Iterable[ScoreRow]:
        if not batch.rows:
            return []
        monetary = sorted(row.monetary_net for row in batch.rows)
        total = len(monetary)
        out: list[ScoreRow] = []
        for row in batch.rows:
            percentile = _percentile(monetary, row.monetary_net, total)
            out.append(
                ScoreRow(
                    customer_id=row.customer_id,
                    metric=METRIC_RFM_SCORE,
                    value=row.rfm_score,
                    as_of=batch.as_of,
                    model_version=RULE_MODEL_VERSION,
                    feature_set_version=batch.feature_set_version,
                    run_id=run_id,
                    source=SOURCE_RULE,
                    unit=METRIC_UNITS[METRIC_RFM_SCORE],
                )
            )
            out.append(
                ScoreRow(
                    customer_id=row.customer_id,
                    metric=METRIC_MONETARY_NET,
                    value=row.monetary_net,
                    as_of=batch.as_of,
                    model_version=RULE_MODEL_VERSION,
                    feature_set_version=batch.feature_set_version,
                    run_id=run_id,
                    source=SOURCE_RULE,
                    unit=METRIC_UNITS[METRIC_MONETARY_NET],
                    percentile=percentile,
                )
            )
        return out


def _percentile(sorted_values: list[Decimal], value: Decimal, total: int) -> float:
    """Share of customers at or below this value, 0..1."""
    if total <= 1:
        return 1.0
    count = sum(1 for candidate in sorted_values if candidate <= value)
    return round(count / total, 6)
