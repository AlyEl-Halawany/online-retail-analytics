"""The interface this tier expects from the analytics workstream.

The analytics workstream owns models, ``services/`` and ``pipelines/``. The app
tier owns the API, the guard, the job system and the audit log. The two meet at
exactly one place, and this is it: a typed boundary with three parts.

1. **In**: :class:`FeatureSnapshotRow` — the row the foundation's feature layer
   already writes (``feature_snapshot``, keyed by customer, as_of and
   feature_set_version). The app tier reads these; it does not compute them.
2. **Out**: :class:`ScoreRow` — one number per customer, metric and model
   version, with the as_of, the model version, the feature set version and the
   run id that produced it. That tuple is what makes a number explainable on
   screen, so it is part of the contract rather than a convention.
3. **How**: :class:`ScoreSource` — a protocol with ``describe()`` and
   ``score()``. The default implementation in this branch is
   :class:`worker.scoring.RuleBasedScoreSource`, which derives its numbers from
   the snapshot's rule-based RFM fields. When the model workstream lands, it
   supplies a class with the same two methods and the tier switches by
   configuration, not by editing the API.

Nothing here imports the analytics code, and nothing here guesses at its
internals: no model class, no artifact format, no training loop. A shape is
agreed; the rest is theirs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Iterable, Protocol, runtime_checkable

#: Metric names the tier knows how to display. A model may return others; the
#: 360 will pass them through with their unit, but the recommended next action
#: only reads the ones named here, so a new metric never silently changes a
#: recommendation.
METRIC_EXPECTED_90D_VALUE = "expected_90d_value"
METRIC_P_ALIVE = "p_alive"
METRIC_RFM_SCORE = "rfm_score"
METRIC_MONETARY_NET = "monetary_net"
#: The promoted model's churn probability for the next 90 days. Separate from
#: ``rfm_score`` on purpose: one is a rank from the rule-based segment, the other
#: is a fitted probability, and a screen that showed one as the other would be
#: lying about where the number came from.
METRIC_CHURN_90D = "churn_risk_90d"

METRIC_UNITS: dict[str, str] = {
    METRIC_EXPECTED_90D_VALUE: "GBP",
    METRIC_P_ALIVE: "probability",
    METRIC_RFM_SCORE: "score_111_555",
    METRIC_MONETARY_NET: "GBP",
    METRIC_CHURN_90D: "probability",
}

#: ``source`` on a score row. ``model`` means a fitted model produced it;
#: ``rule`` means the deterministic fallback did. The UI is required to be able
#: to tell the difference, so it is an enum and not a comment.
SOURCE_MODEL = "model"
SOURCE_RULE = "rule"

#: The segment vocabulary the foundation's rules produce. The app tier maps each
#: to a recommended next action; an unknown segment falls back to a generic
#: action rather than raising, because a new segment appearing is a data event,
#: not an outage.
SEGMENTS: tuple[str, ...] = (
    "champions",
    "loyal",
    "potential_loyalist",
    "new",
    "promising",
    "need_attention",
    "cannot_lose",
    "at_risk",
    "at_risk_low_value",
    "hibernating",
)


@dataclass(frozen=True)
class FeatureSnapshotRow:
    """One customer's features at one as_of under one feature set version."""

    customer_id: str
    as_of: date
    feature_set_version: str
    segment: str
    rfm_score: int
    recency_days: int | None
    frequency_orders: int
    monetary_net: Decimal
    avg_order_value: Decimal | None
    trend_ratio: float | None
    distinct_products: int
    active_months: int
    return_rate: float | None


@dataclass(frozen=True)
class SnapshotBatch:
    """Every snapshot row for one as_of and version, plus where it came from."""

    as_of: date
    feature_set_version: str
    rows: tuple[FeatureSnapshotRow, ...]
    #: The id of the feature run that produced the snapshot, when the caller
    #: knows it. Carried through to every score row so a number can be traced
    #: back to the run that computed its inputs.
    feature_run_id: str | None = None


@dataclass(frozen=True)
class ScoreRow:
    """One number, with everything needed to explain it."""

    customer_id: str
    metric: str
    value: Decimal | float | None
    as_of: date
    model_version: str
    feature_set_version: str
    run_id: str
    source: str
    unit: str = ""
    percentile: float | None = None


@dataclass(frozen=True)
class ModelDescriptor:
    """What a scoring source says about itself.

    The plan's registry row, in the shape the API needs to publish: enough for
    the UI to say "this number came from model X, trained through Y, feature set
    Z" without asking anyone.
    """

    model_version: str
    feature_set_version: str
    source: str = SOURCE_RULE
    trained_through: date | None = None
    metrics: dict = field(default_factory=dict)
    gates: dict = field(default_factory=dict)
    artifact_uri: str | None = None
    described_at: datetime | None = None


@runtime_checkable
class ScoreSource(Protocol):
    """What the app tier requires of a scoring implementation."""

    def describe(self) -> ModelDescriptor:
        """The model version and provenance this source will stamp on rows."""

    def score(self, batch: SnapshotBatch, *, run_id: str) -> Iterable[ScoreRow]:
        """Produce one or more score rows per snapshot row.

        Must be deterministic for a given batch: the same snapshot scored twice
        has to produce the same numbers, or the nightly diff is noise.
        """
