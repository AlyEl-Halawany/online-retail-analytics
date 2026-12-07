-- Platform state schema.
--
-- This file is applied to whichever engine backs the state store: Postgres in
-- deployment, DuckDB when there is no database. The types are chosen to be
-- valid in both. Nothing here holds a fact; facts are Parquet. What is here is
-- everything that is small, mutable and read on the request path.

-- Every landed file, once. The unique hash is what makes a re-run a no-op.
CREATE TABLE IF NOT EXISTS load_batch (
    batch_id            TEXT PRIMARY KEY,
    dataset             TEXT NOT NULL,
    source_name         TEXT NOT NULL,
    source_sha256       TEXT NOT NULL UNIQUE,
    received_at         TIMESTAMP WITH TIME ZONE NOT NULL,
    business_min        DATE,
    business_max        DATE,
    rows_read           BIGINT NOT NULL,
    facts_written       BIGINT NOT NULL,
    quarantined         BIGINT NOT NULL DEFAULT 0,
    fact_schema_version TEXT NOT NULL,
    status              TEXT NOT NULL
);

-- One row per unit of work, success or failure. The on-call page reads this.
CREATE TABLE IF NOT EXISTS job_run (
    run_id      TEXT PRIMARY KEY,
    job         TEXT NOT NULL,
    batch_id    TEXT,
    started_at  TIMESTAMP WITH TIME ZONE NOT NULL,
    finished_at TIMESTAMP WITH TIME ZONE,
    status      TEXT NOT NULL,
    rows_in     BIGINT,
    rows_out    BIGINT,
    error       TEXT
);

-- What each named transform did to each batch. Dropped and flagged are
-- separate columns because they mean different things: a dropped row is gone
-- and in quarantine, a flagged row is still a fact and still counts.
CREATE TABLE IF NOT EXISTS transform_stat (
    run_id    TEXT NOT NULL,
    batch_id  TEXT NOT NULL,
    seq       INTEGER NOT NULL,
    transform TEXT NOT NULL,
    policy    TEXT NOT NULL,
    rows_in   BIGINT NOT NULL,
    rows_out  BIGINT NOT NULL,
    dropped   BIGINT NOT NULL,
    flagged   BIGINT NOT NULL,
    detail    TEXT,
    PRIMARY KEY (run_id, seq)
);

CREATE TABLE IF NOT EXISTS dim_customer (
    customer_key     TEXT PRIMARY KEY,
    country          TEXT,
    first_order_date DATE,
    last_order_date  DATE,
    updated_at       TIMESTAMP WITH TIME ZONE
);

-- The incremental input: one row per customer, as of the last day applied.
-- Only mergeable aggregates live here. Anything that needs a window or a
-- distinct count is recomputed from facts and is not stored.
CREATE TABLE IF NOT EXISTS customer_state (
    customer_key      TEXT PRIMARY KEY,
    through_date      DATE NOT NULL,
    orders            BIGINT NOT NULL DEFAULT 0,
    monetary_net      NUMERIC(18,4) NOT NULL DEFAULT 0,
    monetary_gross    NUMERIC(18,4) NOT NULL DEFAULT 0,
    credit_value      NUMERIC(18,4) NOT NULL DEFAULT 0,
    credit_lines      BIGINT NOT NULL DEFAULT 0,
    units             BIGINT NOT NULL DEFAULT 0,
    first_order_date  DATE,
    last_order_date   DATE,
    updated_at        TIMESTAMP WITH TIME ZONE
);

CREATE TABLE IF NOT EXISTS customer_product_state (
    customer_key     TEXT NOT NULL,
    stock_code       TEXT NOT NULL,
    first_order_date DATE,
    last_order_date  DATE,
    PRIMARY KEY (customer_key, stock_code)
);

CREATE TABLE IF NOT EXISTS customer_month_state (
    customer_key   TEXT NOT NULL,
    business_month TEXT NOT NULL,
    PRIMARY KEY (customer_key, business_month)
);

-- The precomputed read model. Keyed by the three things that make a snapshot
-- meaningful: who, as of when, and under which definitions.
CREATE TABLE IF NOT EXISTS feature_snapshot (
    customer_key            TEXT NOT NULL,
    as_of                   DATE NOT NULL,
    feature_set_version     TEXT NOT NULL,
    country                 TEXT,
    first_order_date        DATE,
    last_order_date         DATE,
    recency_days            INTEGER,
    frequency_orders        BIGINT,
    monetary_net            NUMERIC(18,4),
    monetary_gross          NUMERIC(18,4),
    credit_value            NUMERIC(18,4),
    units                   BIGINT,
    avg_order_value         NUMERIC(18,4),
    tenure_days             INTEGER,
    active_months           INTEGER,
    distinct_products       INTEGER,
    credit_lines            BIGINT,
    return_rate             NUMERIC(10,6),
    revenue_last_90d        NUMERIC(18,4),
    revenue_prior_90d       NUMERIC(18,4),
    trend_ratio             NUMERIC(10,6),
    rfm_recency_score       INTEGER,
    rfm_frequency_score     INTEGER,
    rfm_monetary_score      INTEGER,
    rfm_score               INTEGER,
    segment                 TEXT,
    computed_at             TIMESTAMP WITH TIME ZONE,
    PRIMARY KEY (customer_key, as_of, feature_set_version)
);

CREATE INDEX IF NOT EXISTS feature_snapshot_by_segment
    ON feature_snapshot (as_of, feature_set_version, segment);

CREATE TABLE IF NOT EXISTS feature_run (
    run_id              TEXT PRIMARY KEY,
    as_of               DATE NOT NULL,
    feature_set_version TEXT NOT NULL,
    mode                TEXT NOT NULL,
    customers           BIGINT NOT NULL,
    window_from         DATE,
    duration_ms         BIGINT,
    computed_at         TIMESTAMP WITH TIME ZONE
);
