-- Postgres-only hardening for the audit log. Applied after app_schema.sql when
-- the state store is Postgres.
--
-- The hash chain detects tampering after the fact; these triggers refuse it in
-- the first place. DuckDB has no triggers, so on the file-backed path the chain
-- is the only guard, which is why the chain is not optional there.

CREATE OR REPLACE FUNCTION audit_event_no_mutation() RETURNS trigger AS $fn$
BEGIN
    RAISE EXCEPTION 'audit_event is append-only: % is not permitted', TG_OP;
END;
$fn$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS audit_event_no_update ON audit_event;
CREATE TRIGGER audit_event_no_update
    BEFORE UPDATE OR DELETE ON audit_event
    FOR EACH ROW EXECUTE FUNCTION audit_event_no_mutation();

DROP TRIGGER IF EXISTS audit_event_no_truncate ON audit_event;
CREATE TRIGGER audit_event_no_truncate
    BEFORE TRUNCATE ON audit_event
    FOR EACH STATEMENT EXECUTE FUNCTION audit_event_no_mutation();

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
