-- The CLV read model. Kept in its own file, applied right after app_schema.sql
-- by api.db.store.Db.apply_schema, so the analytics workstream can add tables
-- without editing the script another workstream is changing.
--
-- One row per published run and one row per scored customer. Nothing here is
-- computed at request time: the request path reads what the CLV run published,
-- and a customer with no row is unknown, not zero.

CREATE TABLE IF NOT EXISTS clv_run (
    as_of               DATE PRIMARY KEY,
    model               TEXT NOT NULL,
    model_version       TEXT NOT NULL,
    feature_set_version TEXT NOT NULL,
    features_at         TEXT NOT NULL,
    horizon_days        INTEGER NOT NULL,
    customers_scored    INTEGER NOT NULL,
    customers_excluded  INTEGER NOT NULL,
    holdout_window      TEXT NOT NULL,
    holdout_customers   INTEGER NOT NULL,
    backtest_mae        NUMERIC(18,4) NOT NULL,
    backtest_rmse       NUMERIC(18,4) NOT NULL,
    backtest_spearman   NUMERIC(9,6),
    backtest_capture    NUMERIC(9,6),
    backtest_bias_share NUMERIC(9,6),
    baseline_model      TEXT NOT NULL,
    baseline_mae        NUMERIC(18,4) NOT NULL,
    evaluation          TEXT NOT NULL,
    caveat              TEXT NOT NULL,
    run_id              TEXT,
    computed_at         TIMESTAMP WITH TIME ZONE
);

CREATE TABLE IF NOT EXISTS clv_customer (
    as_of              DATE NOT NULL,
    customer_id        TEXT NOT NULL,
    expected_90d_value NUMERIC(18,4) NOT NULL,
    p_alive            NUMERIC(9,6) NOT NULL,
    PRIMARY KEY (as_of, customer_id)
);

CREATE INDEX IF NOT EXISTS clv_customer_customer ON clv_customer (customer_id);
