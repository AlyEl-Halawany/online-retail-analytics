"""The typed response contract.

Two rules shape every model here:

**Every figure carries its basis.** A number without ``as_of``, ``model_version``,
``feature_set_version`` and ``run_id`` is a number nobody can explain six weeks
later, so the basis is a required field of every response that contains a
figure, not an optional extra. The frontend is built against this: it can render
"as of 9 December, model rfm-rules-1, computed 14 hours ago, stale" without a
second call.

**Money is a decimal string.** ``"1234.5600"``, not ``1234.56``. A float in a
JSON payload is how a penny goes missing between the database and a budget.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class DatasetBasis(ApiModel):
    as_of: date | None = None
    refreshed_at: datetime | None = None
    run_id: str | None = None
    model_version: str | None = None
    feature_set_version: str | None = None
    age_hours: float | None = None
    sla_hours: float | None = None
    status: Literal["fresh", "stale", "unknown"] = "unknown"


class Basis(ApiModel):
    """Where a number came from, and how old it is.

    ``as_of`` is the oldest input the response read: a page is only as fresh as
    its stalest table, and saying otherwise is how a stale figure gets shown as
    a current one.
    """

    as_of: date | None = None
    model_version: str | None = None
    feature_set_version: str | None = None
    run_id: str | None = None
    computed_at: datetime | None = None
    age_hours: float | None = None
    sla_hours: float | None = None
    stale: bool = False
    datasets: dict[str, DatasetBasis] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)


class IdentityRef(ApiModel):
    customer_id: str
    source_system: str
    source_customer_key: str
    country: str | None = None
    status: str
    link_status: str | None = None


class IdentityLink(ApiModel):
    link_id: str
    other_customer_id: str
    method: str
    confidence: float | None = None
    status: Literal["proposed", "confirmed", "rejected"]
    evidence: str
    asserted_by: str | None = None
    asserted_at: datetime | None = None
    reviewed_by: str | None = None
    reviewed_at: datetime | None = None


class Identity(ApiModel):
    """Who this 360 is about, and what else might be the same person.

    ``is_merged`` is always false. Two identities that are the same person are
    shown side by side with the link that asserts it; they are never collapsed
    into one record, because a merge cannot be undone in a campaign that already
    went out.
    """

    customer_id: str
    identity_status: Literal["single", "linked", "proposed_link", "unattributed"]
    is_merged: bool = False
    identities: list[IdentityRef] = Field(default_factory=list)
    links: list[IdentityLink] = Field(default_factory=list)
    note: str


class Profile(ApiModel):
    customer_id: str
    as_of: date
    country: str | None = None
    first_order_date: date | None = None
    last_order_date: date | None = None
    recency_days: int | None = None
    frequency_orders: int | None = None
    monetary_net: str | None = None
    units: int | None = None
    distinct_products: int | None = None
    active_months: int | None = None
    avg_order_value: str | None = None
    return_rate: float | None = None
    feature_set_version: str
    run_id: str | None = None
    computed_at: datetime | None = None


class Score(ApiModel):
    customer_id: str
    metric: str
    as_of: date
    model_version: str
    value: float | None = None
    percentile: float | None = None
    unit: str | None = None
    source: Literal["model", "rule"]
    feature_set_version: str
    run_id: str | None = None
    computed_at: datetime | None = None


class SegmentMembership(ApiModel):
    customer_id: str
    segment: str
    segment_version: str
    as_of: date
    entered_at: date | None = None
    is_current: bool = True
    run_id: str | None = None


class ActivityLine(ApiModel):
    customer_id: str | None = None
    fact_id: str
    seq: int
    invoice_no: str | None = None
    business_date: date | None = None
    fact_kind: str | None = None
    stock_code: str | None = None
    description: str | None = None
    quantity: int | None = None
    line_revenue: str | None = None


class TransactionsBlock(ApiModel):
    items: list[ActivityLine] = Field(default_factory=list)
    limit: int
    source: str
    full_history_endpoint: str
    note: str


class ActionBasis(ApiModel):
    source: Literal["rule", "rule_fallback", "model"]
    segment: str | None = None
    as_of: date | None = None
    model_version: str | None = None
    feature_set_version: str | None = None
    run_id: str | None = None
    stale: bool = False
    metrics_used: list[str] = Field(default_factory=list)


class NextAction(ApiModel):
    action: str
    segment: str | None = None
    rationale: list[str]
    priority: int
    is_estimate: bool = False
    basis: ActionBasis


class LinkedIdentityTotals(ApiModel):
    customer_id: str
    profile: Profile | None = None
    scores: list[Score] = Field(default_factory=list)
    segments: list[str] = Field(default_factory=list)


class LinkedTotals(ApiModel):
    aggregation: Literal["explicit_sum_of_identities"]
    identities: list[LinkedIdentityTotals]
    monetary_net: str | None = None
    caveat: str


class Customer360(ApiModel):
    """The shape the frontend is built against."""

    customer_id: str
    identity: Identity
    profile: Profile | None = None
    scores: list[Score] = Field(default_factory=list)
    segments: list[SegmentMembership] = Field(default_factory=list)
    transactions: TransactionsBlock
    recommended_next_action: NextAction | None = None
    #: The published CLV model's read of this customer. A dict because the block
    #: is the model's, and the tier does not get to invent fields for it.
    clv: dict[str, Any] | None = None
    linked_totals: LinkedTotals | None = None
    basis: Basis


class TransactionLine(ApiModel):
    fact_id: str
    invoice_no: str | None = None
    business_date: date | None = None
    fact_kind: str | None = None
    stock_code: str | None = None
    description: str | None = None
    quantity: int | None = None
    line_revenue: str | None = None
    customer_key: str | None = None


class TransactionPage(ApiModel):
    customer_id: str
    items: list[TransactionLine]
    limit: int
    row_cap: int
    truncated: bool
    duration_ms: int
    include_linked: bool
    basis: Basis
    note: str


class SegmentSummaryRow(ApiModel):
    as_of: date
    segment_version: str
    segment: str
    customers: int
    revenue_net: str
    avg_order_value: str | None = None
    run_id: str | None = None
    computed_at: datetime | None = None


class SegmentSummary(ApiModel):
    as_of: date | None = None
    segment_version: str | None = None
    rows: list[SegmentSummaryRow]
    basis: Basis


class SegmentMemberRow(ApiModel):
    customer_id: str
    segment: str
    segment_version: str
    as_of: date
    entered_at: date | None = None
    monetary_net: str | None = None
    recency_days: int | None = None
    frequency_orders: int | None = None


class SegmentMembers(ApiModel):
    segment: str
    as_of: date | None = None
    segment_version: str | None = None
    items: list[SegmentMemberRow]
    truncated: bool
    basis: Basis


class CohortCell(ApiModel):
    cohort_month: str
    period: int
    customers: int


class CohortMatrix(ApiModel):
    as_of: date | None = None
    cells: list[CohortCell]
    basis: Basis


class SegmentDefinitionRow(ApiModel):
    segment_version: str
    name: str
    rules_hash: str
    as_of: date | None = None
    created_at: datetime | None = None


class JobEvent(ApiModel):
    seq: int
    ts: datetime
    status: str
    message: str | None = None


class LogLine(ApiModel):
    ts: datetime
    level: str
    message: str


class Job(ApiModel):
    job_id: str
    kind: str
    status: str
    priority: int = 100
    as_of: date | None = None
    requested_by: str | None = None
    idempotency_key: str | None = None
    enqueued_at: datetime | None = None
    next_attempt_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    attempt: int = 0
    max_attempts: int = 3
    claimed_by: str | None = None
    lease_until: datetime | None = None
    duration_ms: int | None = None
    rows_in: int | None = None
    rows_out: int | None = None
    result: dict[str, Any] | None = None
    error: str | None = None
    error_class: str | None = None
    input_hash: str | None = None
    updated_at: datetime | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


class JobDetail(Job):
    events: list[JobEvent] = Field(default_factory=list)
    log_tail: list[LogLine] = Field(default_factory=list)
    rerun_command: str


class JobList(ApiModel):
    jobs: list[Job]
    count: int


class JobAccepted(ApiModel):
    job: Job
    poll: str
    limits: dict[str, Any]


class FreshnessRow(ApiModel):
    dataset: str
    as_of: date | None = None
    refreshed_at: datetime | None = None
    run_id: str | None = None
    model_version: str | None = None
    feature_set_version: str | None = None
    sla_hours: float | None = None
    row_count: int | None = None
    status: Literal["fresh", "stale", "unknown"]
    age_hours: float | None = None


class Alert(ApiModel):
    id: str
    status: Literal["ok", "firing", "skipped", "not_implemented"]
    severity: str | None = None
    detail: str


class FailedRun(ApiModel):
    job_id: str
    kind: str
    status: str
    attempt: int
    max_attempts: int
    error: str | None = None
    error_class: str | None = None
    finished_at: datetime | None = None
    as_of: date | None = None
    input_hash: str | None = None
    log_tail: list[LogLine] = Field(default_factory=list)
    rerun_command: str


class OnCallReport(ApiModel):
    generated_at: datetime
    verdict: Literal["ok", "degraded", "failing"]
    question: str
    answer: dict[str, Any]
    freshness: list[FreshnessRow]
    alerts: list[Alert]
    failed_runs: list[FailedRun]
    queue: dict[str, int]


class AuditEvent(ApiModel):
    seq: int
    event_id: str
    ts: datetime
    actor_id: str
    actor_role: str
    action: str
    resource_type: str
    resource_id: str | None = None
    as_of: date | None = None
    outcome: str
    reason: str | None = None
    request_id: str | None = None
    client_ip: str | None = None
    detail: str | None = None
    prev_hash: str
    row_hash: str


class AuditPage(ApiModel):
    events: list[AuditEvent]
    count: int
    filters: dict[str, Any]


class AuditChain(ApiModel):
    ok: bool
    checked: int
    head: str | None = None
    first_bad_seq: int | None = None
    reason: str | None = None


class AudienceExportRow(ApiModel):
    audience_id: str
    segment: str
    segment_version: str
    definition_hash: str
    as_of: date
    row_count: int
    checksum: str
    path: str
    created_by: str
    run_id: str | None = None
    created_at: datetime | None = None
    status: str
    verified_at: datetime | None = None
    verify_result: str | None = None


class ExportList(ApiModel):
    exports: list[AudienceExportRow]
    count: int


class MeResponse(ApiModel):
    user_id: str
    email: str
    display_name: str
    role: str
    scope: dict[str, Any]
    limits: dict[str, Any]
    policy: dict[str, Any]


class TokenResponse(ApiModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    expires_at: datetime


class HealthResponse(ApiModel):
    status: str
    engine: str
    version: str
    analytical_lane: dict[str, Any]


# ---------------------------------------------------------------------------
# Saved audiences, simulation, watchlists, the executive view
# ---------------------------------------------------------------------------


class AudienceAnchor(ApiModel):
    run_id: str
    as_of: date
    segment_version: str | None = None
    size: int
    revenue_net: str | None = None


class AudienceToday(ApiModel):
    as_of: date | None = None
    segment_version: str | None = None
    size: int
    revenue_net: str


class AudienceView(ApiModel):
    audience_id: str
    name: str
    rule: dict[str, Any]
    rule_text: str
    rule_version: str
    state: Literal["pinned", "editable"]
    anchor: AudienceAnchor
    today: AudienceToday
    drift_customers: int
    entered: int
    left: int
    drift_note: str
    created_by: str
    created_at: datetime | None = None
    basis: Basis
    warnings: list[str] = Field(default_factory=list)
    feature_set_version: str | None = None


class AudienceRow(ApiModel):
    audience_id: str
    name: str
    rule: dict[str, Any]
    rule_text: str
    rule_version: str
    anchor_run_id: str
    anchor_as_of: date
    anchor_segment_version: str | None = None
    size_at_anchor: int
    revenue_at_anchor: str | None = None
    state: Literal["pinned", "editable"]
    created_by: str
    created_at: datetime | None = None
    updated_at: datetime | None = None


class AudienceList(ApiModel):
    audiences: list[AudienceRow]
    count: int


class AudienceMember(ApiModel):
    customer_id: str
    segment: str | None = None
    monetary_net: str | None = None
    added_at: datetime


class AudienceMembers(ApiModel):
    audience_id: str
    anchor_as_of: date
    items: list[AudienceMember]
    count: int
    truncated: bool
    source: str
    basis: Basis


class SimulationModel(ApiModel):
    name: str
    kind: Literal["assumption", "model"]
    channel_uplift: dict[str, float] = Field(default_factory=dict)
    low_factor: float | None = None
    high_factor: float | None = None
    confidence: float | None = None
    calibration_discount_pct: float | None = None
    note: str | None = None


class SimulationResult(ApiModel):
    simulation_id: str | None = None
    audience_id: str
    channel: str
    offer: dict[str, Any]
    status: Literal["ok", "refused"]
    expected_incremental_revenue: str | None = None
    revenue_low: str | None = None
    revenue_high: str | None = None
    confidence: float | None = None
    audience_size: int
    audience_revenue_net: str | None = None
    model: SimulationModel
    basis: Basis
    warnings: list[str] = Field(default_factory=list)
    created_at: datetime | None = None


class SimulationHistory(ApiModel):
    simulations: list[dict[str, Any]]
    count: int


class WatchlistRow(ApiModel):
    watchlist_id: str
    name: str
    reason: str
    created_by: str
    created_at: datetime | None = None
    updated_at: datetime | None = None
    member_count: int = 0


class WatchlistList(ApiModel):
    watchlists: list[WatchlistRow]
    count: int


class WatchlistMemberRow(ApiModel):
    customer_id: str
    note: str | None = None
    added_by: str
    added_at: datetime
    segments: list[str] = Field(default_factory=list)


class WatchlistMembers(ApiModel):
    watchlist_id: str
    name: str
    reason: str
    items: list[WatchlistMemberRow]
    count: int
    withheld_out_of_scope: int
    truncated: bool
    basis: Basis


class WatchlistMemberAck(ApiModel):
    watchlist_id: str
    customer_id: str
    removed: bool = False
    added_at: datetime | None = None


class ExecutiveOverview(ApiModel):
    available: bool
    reason: str | None = None
    window: dict[str, Any] | None = None
    revenue: dict[str, Any] | None = None
    segment_mix: list[dict[str, Any]] = Field(default_factory=list)
    concentration: dict[str, Any] = Field(default_factory=dict)
    forecast: dict[str, Any] = Field(default_factory=dict)
    #: The most recent campaign simulation, with the assumptions it used and the
    #: flag that says it is an assumption rather than a measured lift.
    simulation: dict[str, Any] = Field(default_factory=dict)
    #: The CLV model block: specification, holdout error, candidates, caveat.
    clv: dict[str, Any] = Field(default_factory=dict)
    series: list[dict[str, Any]] = Field(default_factory=list)
    change_since_last_run: dict[str, Any] = Field(default_factory=dict)
    decisions: list[dict[str, Any]] = Field(default_factory=list)
    basis: Basis
    warnings: list[str] = Field(default_factory=list)


class UserRow(ApiModel):
    user_id: str
    email: str
    display_name: str
    role: str
    allowed_segments: list[str] | None = None
    is_active: bool


class UserList(ApiModel):
    users: list[UserRow]
    count: int


# ---------------------------------------------------------------------------
# Models: the registry, the gate and drift
# ---------------------------------------------------------------------------


class ModelVersionRow(ApiModel):
    """One candidate or promoted version, with the numbers it was judged on."""

    model_version: str
    kind: str
    target: str
    status: str
    decision: str
    decision_reason: str
    as_of: date | None = None
    training_start: date | None = None
    training_end: date | None = None
    holdout_as_of: date | None = None
    train_rows: int | None = None
    holdout_rows: int | None = None
    metrics: dict | None = None
    incumbent_version: str | None = None
    incumbent_metrics: dict | None = None
    delta_auc: float | None = None
    computed_at: datetime | None = None
    promoted_at: datetime | None = None
    promoted_by: str | None = None


class ModelVersionDetail(ModelVersionRow):
    gate: dict | None = None
    artifact: dict | None = None


class DriftFeature(ApiModel):
    feature: str
    psi: float | None = None
    reason: str | None = None
    reference_n: int | None = None
    current_n: int | None = None
    current_mean: float | None = None


class ModelDrift(ApiModel):
    model_version: str
    as_of: date
    run_id: str
    status: str
    status_meaning: str | None = None
    max_feature_psi: float | None = None
    prediction_psi: float | None = None
    features: list[DriftFeature] = Field(default_factory=list)
    reference_as_of: date | None = None
    thresholds: dict = Field(default_factory=dict)
    threshold_meaning: str | None = None
    rows: int | None = None
    computed_at: datetime | None = None


class ModelOverview(ApiModel):
    promoted: ModelVersionRow | None = None
    versions: list[ModelVersionRow] = Field(default_factory=list)
    gate: dict = Field(default_factory=dict)
    drift: ModelDrift | None = None
    warnings: list[str] = Field(default_factory=list)


class ModelPromoted(ApiModel):
    promoted: ModelVersionRow | None = None
    drift: ModelDrift | None = None
    warnings: list[str] = Field(default_factory=list)


class ModelDriftHistory(ApiModel):
    model_version: str | None = None
    series: list[ModelDrift] = Field(default_factory=list)
    count: int = 0
    warnings: list[str] = Field(default_factory=list)
