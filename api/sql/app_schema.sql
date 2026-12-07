-- App-tier schema. Applied by api.db.store on startup, to whichever engine
-- backs the state store: Postgres in deployment, DuckDB when there is no
-- server (the same portability the foundation's schema.sql has).
--
-- What lives here is everything the request path reads, the job ledger, the
-- audit log and the identity map. Facts are Parquet and never appear here.
-- Nothing in this file holds an analytical result that has not already been
-- computed: that is what keeps the request path off the fact table.

-- ---------------------------------------------------------------------------
-- People and roles
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS app_user (
    user_id          TEXT PRIMARY KEY,
    email            TEXT NOT NULL UNIQUE,
    display_name     TEXT NOT NULL,
    role             TEXT NOT NULL,
    password_hash    TEXT NOT NULL,
    -- Segment names this user may see customer rows for. NULL means no
    -- assignment, which is no access: an unassigned manager is not a manager
    -- with every segment, because that is how a scope quietly stops scoping.
    allowed_segments TEXT,
    is_active        BOOLEAN NOT NULL DEFAULT TRUE,
    created_at       TIMESTAMP WITH TIME ZONE NOT NULL,
    updated_at       TIMESTAMP WITH TIME ZONE
);

-- ---------------------------------------------------------------------------
-- Identity: one row per source key, and links between them
-- ---------------------------------------------------------------------------

-- The surrogate id is what every other table keys on, so a second source
-- system can join the same customer without rewriting keys. Today there is one
-- source and the surrogate is derived from its key; that is a convenience, not
-- a contract the frontend may rely on.
CREATE TABLE IF NOT EXISTS customer_identity (
    customer_id         TEXT PRIMARY KEY,
    source_system       TEXT NOT NULL,
    source_customer_key TEXT NOT NULL,
    country             TEXT,
    -- active | unattributed. `unattributed` is the explicit unknown bucket:
    -- demand we can measure and cannot attribute, kept rather than dropped.
    status              TEXT NOT NULL,
    created_at          TIMESTAMP WITH TIME ZONE NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS customer_identity_source
    ON customer_identity (source_system, source_customer_key);

-- A link asserts that two identities are the same person. It never merges
-- them: no row anywhere is rewritten, and the 360 shows both sides. A
-- `proposed` link is a question, a `confirmed` link is a decision with a name
-- against it, and neither changes what a score means.
CREATE TABLE IF NOT EXISTS identity_link (
    link_id           TEXT PRIMARY KEY,
    customer_id       TEXT NOT NULL,
    other_customer_id TEXT NOT NULL,
    method            TEXT NOT NULL,
    confidence        DOUBLE PRECISION,
    status            TEXT NOT NULL,
    evidence          TEXT NOT NULL,
    asserted_by       TEXT,
    asserted_at       TIMESTAMP WITH TIME ZONE,
    reviewed_by       TEXT,
    reviewed_at       TIMESTAMP WITH TIME ZONE
);
CREATE UNIQUE INDEX IF NOT EXISTS identity_link_pair
    ON identity_link (customer_id, other_customer_id);

-- ---------------------------------------------------------------------------
-- Precomputed read models. The request path reads these and nothing else.
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS customer_profile (
    customer_id         TEXT PRIMARY KEY,
    as_of               DATE NOT NULL,
    country             TEXT,
    first_order_date    DATE,
    last_order_date     DATE,
    recency_days        INTEGER,
    frequency_orders    BIGINT,
    monetary_net        NUMERIC(18,4),
    units               BIGINT,
    distinct_products   INTEGER,
    active_months       INTEGER,
    avg_order_value     NUMERIC(18,4),
    return_rate         NUMERIC(10,6),
    feature_set_version TEXT NOT NULL,
    run_id              TEXT,
    computed_at         TIMESTAMP WITH TIME ZONE
);

-- One row per customer, metric and model version. `source` distinguishes a
-- model output from the rule-based fallback the product degrades to, so a
-- stale number can never be shown as a modelled one.
CREATE TABLE IF NOT EXISTS customer_score (
    customer_id         TEXT NOT NULL,
    metric              TEXT NOT NULL,
    as_of               DATE NOT NULL,
    model_version       TEXT NOT NULL,
    value               NUMERIC(18,6),
    percentile          DOUBLE PRECISION,
    unit                TEXT,
    source              TEXT NOT NULL,
    feature_set_version TEXT NOT NULL,
    run_id              TEXT,
    computed_at         TIMESTAMP WITH TIME ZONE,
    PRIMARY KEY (customer_id, metric, as_of, model_version)
);
CREATE INDEX IF NOT EXISTS customer_score_latest
    ON customer_score (as_of, model_version, metric);

CREATE TABLE IF NOT EXISTS segment_definition (
    segment_version TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    rules_hash      TEXT NOT NULL,
    as_of           DATE,
    created_at      TIMESTAMP WITH TIME ZONE NOT NULL
);

-- Membership is keyed by definition version and as_of, never rewritten. A
-- campaign pins both and keeps the audience it launched with.
CREATE TABLE IF NOT EXISTS segment_membership (
    customer_id     TEXT NOT NULL,
    segment         TEXT NOT NULL,
    segment_version TEXT NOT NULL,
    as_of           DATE NOT NULL,
    entered_at      DATE,
    is_current      BOOLEAN NOT NULL DEFAULT TRUE,
    run_id          TEXT,
    PRIMARY KEY (customer_id, segment_version, as_of)
);

CREATE TABLE IF NOT EXISTS segment_daily (
    as_of           DATE NOT NULL,
    segment_version TEXT NOT NULL,
    segment         TEXT NOT NULL,
    customers       BIGINT NOT NULL,
    revenue_net     NUMERIC(18,4) NOT NULL,
    avg_order_value NUMERIC(18,4),
    run_id          TEXT,
    computed_at     TIMESTAMP WITH TIME ZONE,
    PRIMARY KEY (as_of, segment_version, segment)
);

CREATE TABLE IF NOT EXISTS cohort_cell (
    as_of        DATE NOT NULL,
    cohort_month TEXT NOT NULL,
    period       INTEGER NOT NULL,
    customers    BIGINT NOT NULL,
    run_id       TEXT,
    computed_at  TIMESTAMP WITH TIME ZONE,
    PRIMARY KEY (as_of, cohort_month, period)
);

-- The 360's transaction block, materialised by the scoring run: the last few
-- lines per customer, in order. It exists so the customer page is a set of
-- primary-key reads and never a scan of the fact table. The full history is a
-- separate, guarded, bounded endpoint.
CREATE TABLE IF NOT EXISTS customer_recent_activity (
    customer_id  TEXT NOT NULL,
    seq          INTEGER NOT NULL,
    fact_id      TEXT NOT NULL,
    invoice_no   TEXT,
    business_date DATE,
    fact_kind    TEXT,
    stock_code   TEXT,
    description  TEXT,
    quantity     BIGINT,
    line_revenue NUMERIC(18,4),
    run_id       TEXT,
    computed_at  TIMESTAMP WITH TIME ZONE,
    PRIMARY KEY (customer_id, seq)
);

-- The freshness contract, one row per materialised dataset. Every read-model
-- read on the request path reports its basis out of this table, which is why a
-- number can always say how old it is.
CREATE TABLE IF NOT EXISTS data_freshness (
    dataset             TEXT PRIMARY KEY,
    as_of               DATE,
    refreshed_at        TIMESTAMP WITH TIME ZONE,
    run_id              TEXT,
    model_version       TEXT,
    feature_set_version TEXT,
    sla_hours           DOUBLE PRECISION,
    row_count           BIGINT,
    updated_at          TIMESTAMP WITH TIME ZONE
);

-- ---------------------------------------------------------------------------
-- Audiences and exports
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS audience_export (
    audience_id     TEXT PRIMARY KEY,
    segment         TEXT NOT NULL,
    segment_version TEXT NOT NULL,
    definition_hash TEXT NOT NULL,
    as_of           DATE NOT NULL,
    row_count       BIGINT NOT NULL,
    checksum        TEXT NOT NULL,
    path            TEXT NOT NULL,
    created_by      TEXT NOT NULL,
    run_id          TEXT,
    created_at      TIMESTAMP WITH TIME ZONE NOT NULL,
    status          TEXT NOT NULL,
    verified_at     TIMESTAMP WITH TIME ZONE,
    verify_result   TEXT
);

-- ---------------------------------------------------------------------------
-- Job ledger and queue
-- ---------------------------------------------------------------------------

-- One row per unit of work, from enqueue to terminal state. The queue and the
-- ledger are the same table on purpose: a job that is waiting, running, done,
-- failed or dead-lettered is one row with one status, so "did last night's run
-- work" is a primary-key-shaped question rather than a log search.
CREATE TABLE IF NOT EXISTS app_job (
    job_id          TEXT PRIMARY KEY,
    kind            TEXT NOT NULL,
    status          TEXT NOT NULL,
    priority        INTEGER NOT NULL DEFAULT 100,
    payload         TEXT NOT NULL,
    as_of           DATE,
    requested_by    TEXT,
    idempotency_key TEXT,
    enqueued_at     TIMESTAMP WITH TIME ZONE NOT NULL,
    next_attempt_at TIMESTAMP WITH TIME ZONE NOT NULL,
    started_at      TIMESTAMP WITH TIME ZONE,
    finished_at     TIMESTAMP WITH TIME ZONE,
    attempt         INTEGER NOT NULL DEFAULT 0,
    max_attempts    INTEGER NOT NULL DEFAULT 3,
    claimed_by      TEXT,
    lease_until     TIMESTAMP WITH TIME ZONE,
    duration_ms     BIGINT,
    rows_in         BIGINT,
    rows_out        BIGINT,
    result          TEXT,
    error           TEXT,
    error_class     TEXT,
    input_hash      TEXT,
    updated_at      TIMESTAMP WITH TIME ZONE NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS app_job_idempotency
    ON app_job (idempotency_key);
CREATE INDEX IF NOT EXISTS app_job_status
    ON app_job (status, next_attempt_at);
CREATE INDEX IF NOT EXISTS app_job_kind_asof
    ON app_job (kind, as_of);

-- Every status transition, append-only. The ledger says where a job is; this
-- says how it got there, which is what an on-call engineer actually reads.
CREATE TABLE IF NOT EXISTS app_job_event (
    job_id  TEXT NOT NULL,
    seq     BIGINT NOT NULL,
    ts      TIMESTAMP WITH TIME ZONE NOT NULL,
    status  TEXT NOT NULL,
    message TEXT,
    PRIMARY KEY (job_id, seq)
);

CREATE TABLE IF NOT EXISTS job_log (
    job_id  TEXT NOT NULL,
    seq     BIGINT NOT NULL,
    ts      TIMESTAMP WITH TIME ZONE NOT NULL,
    level   TEXT NOT NULL,
    message TEXT NOT NULL,
    PRIMARY KEY (job_id, seq)
);

-- ---------------------------------------------------------------------------
-- Audit: append-only, hash-chained
-- ---------------------------------------------------------------------------

CREATE SEQUENCE IF NOT EXISTS audit_event_seq;

-- Who looked at which customer, and who took which audience out of the
-- building. `prev_hash` and `row_hash` chain the rows: a row edited or removed
-- breaks verification for every row after it, which is the property an audit
-- log has to have to be worth keeping.
CREATE TABLE IF NOT EXISTS audit_event (
    seq           BIGINT PRIMARY KEY,
    event_id      TEXT NOT NULL UNIQUE,
    ts            TIMESTAMP WITH TIME ZONE NOT NULL,
    actor_id      TEXT NOT NULL,
    actor_role    TEXT NOT NULL,
    action        TEXT NOT NULL,
    resource_type TEXT NOT NULL,
    resource_id   TEXT,
    as_of         DATE,
    outcome       TEXT NOT NULL,
    reason        TEXT,
    request_id    TEXT,
    client_ip     TEXT,
    detail        TEXT,
    prev_hash     TEXT NOT NULL,
    row_hash      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS audit_event_actor ON audit_event (actor_id, ts);
CREATE INDEX IF NOT EXISTS audit_event_resource ON audit_event (resource_type, resource_id, ts);

-- ---------------------------------------------------------------------------
-- Operator switches
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS app_setting (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
    updated_by TEXT
);

-- ---------------------------------------------------------------------------
-- Saved audiences
--
-- An audience is a rule, not a list. The list is the rule's evaluation at one
-- anchor run; the rule is what makes it re-evaluable later, which is the only
-- reason a drift number can exist at all. Storing the members at the anchor is
-- what makes the anchor reproducible: the profile table is replaced wholesale
-- on every rescore, so "what the rule selected on the 9th" cannot be
-- reconstructed from today's tables, only remembered.
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS audience (
    audience_id       TEXT PRIMARY KEY,
    name              TEXT NOT NULL,
    -- The predicate, as JSON. Structured rather than a string so two audiences
    -- cannot look identical and select differently.
    rule              TEXT NOT NULL,
    -- The same predicate in words, generated from it, so the screen and the
    -- evaluation cannot disagree about what the audience is.
    rule_text         TEXT NOT NULL,
    -- Hash of the rule plus the segment and feature set versions it was
    -- evaluated under. A rule is only reproducible against a version.
    rule_version      TEXT NOT NULL,
    anchor_run_id     TEXT NOT NULL,
    anchor_as_of      DATE NOT NULL,
    anchor_segment_version TEXT,
    size_at_anchor    INTEGER NOT NULL,
    revenue_at_anchor NUMERIC(18, 4),
    -- 'pinned' means the membership is frozen at the anchor and a campaign
    -- keeps it; 'editable' means it follows the rule on every evaluation.
    state             TEXT NOT NULL,
    created_by        TEXT NOT NULL,
    created_at        TIMESTAMP WITH TIME ZONE NOT NULL,
    updated_at        TIMESTAMP WITH TIME ZONE
);
CREATE INDEX IF NOT EXISTS audience_created_by ON audience (created_by, created_at);

CREATE TABLE IF NOT EXISTS audience_member (
    audience_id  TEXT NOT NULL,
    customer_id  TEXT NOT NULL,
    segment      TEXT,
    monetary_net NUMERIC(18, 4),
    added_at     TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (audience_id, customer_id)
);

-- ---------------------------------------------------------------------------
-- Campaign simulation
--
-- A simulation is recorded, not just returned: a projection somebody acted on
-- has to be recoverable, with the assumptions and the basis that produced it.
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS campaign_simulation (
    simulation_id   TEXT PRIMARY KEY,
    audience_id     TEXT NOT NULL,
    channel         TEXT NOT NULL,
    offer           TEXT NOT NULL,
    assumption_version TEXT NOT NULL,
    -- NULL when the simulation was refused: a refused projection has no number,
    -- and a zero would be read as one.
    expected_incremental_revenue NUMERIC(18, 4),
    revenue_low     NUMERIC(18, 4),
    revenue_high    NUMERIC(18, 4),
    confidence      NUMERIC(6, 4),
    status          TEXT NOT NULL,
    basis           TEXT NOT NULL,
    warnings        TEXT,
    requested_by    TEXT NOT NULL,
    created_at      TIMESTAMP WITH TIME ZONE NOT NULL
);
CREATE INDEX IF NOT EXISTS campaign_simulation_audience ON campaign_simulation (audience_id, created_at);

-- ---------------------------------------------------------------------------
-- Watchlists
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS watchlist (
    watchlist_id TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    reason       TEXT NOT NULL,
    created_by   TEXT NOT NULL,
    created_at   TIMESTAMP WITH TIME ZONE NOT NULL,
    updated_at   TIMESTAMP WITH TIME ZONE
);

CREATE TABLE IF NOT EXISTS watchlist_member (
    watchlist_id TEXT NOT NULL,
    customer_id  TEXT NOT NULL,
    note         TEXT,
    added_by     TEXT NOT NULL,
    added_at     TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (watchlist_id, customer_id)
);

-- ---------------------------------------------------------------------------
-- The forecast, as published by the forecast service
-- ---------------------------------------------------------------------------
--
-- One row per published run and one row per horizon. The request path reads
-- these and nothing else: no model is fitted during a request, and no figure
-- here is estimated at read time. ``rejected`` carries the candidates that lost,
-- with their own backtest numbers, so the page can show what was tried.

CREATE TABLE IF NOT EXISTS forecast_run (
    as_of               DATE PRIMARY KEY,
    target_month_end    TEXT NOT NULL,
    model               TEXT NOT NULL,
    model_version       TEXT NOT NULL,
    feature_set_version TEXT NOT NULL,
    training_start      TEXT NOT NULL,
    training_end        TEXT NOT NULL,
    training_months     INTEGER NOT NULL,
    interval_method     TEXT NOT NULL,
    backtest_method     TEXT NOT NULL,
    backtest_origins    INTEGER NOT NULL,
    backtest_mae        NUMERIC(18,4) NOT NULL,
    backtest_mape       NUMERIC(9,6) NOT NULL,
    backtest_bias       NUMERIC(18,4) NOT NULL,
    caveat              TEXT NOT NULL,
    rejected            TEXT NOT NULL,
    run_id              TEXT,
    computed_at         TIMESTAMP WITH TIME ZONE
);

CREATE TABLE IF NOT EXISTS forecast_point (
    as_of        DATE NOT NULL,
    horizon      INTEGER NOT NULL,
    target_month TEXT NOT NULL,
    point        NUMERIC(18,4) NOT NULL,
    low_80       NUMERIC(18,4),
    high_80      NUMERIC(18,4),
    PRIMARY KEY (as_of, horizon)
);
