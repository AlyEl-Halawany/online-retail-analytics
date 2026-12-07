-- The model registry and the drift record.
--
-- Kept out of app_schema.sql on purpose: this is the scoring side's own state,
-- it is owned by the trainer rather than by the request path, and two other
-- branches are editing the application schema.

CREATE TABLE IF NOT EXISTS model_version (
    model_version   TEXT PRIMARY KEY,
    -- What produced it. 'logistic_churn' is a fitted model; 'rule_baseline' is
    -- the rule-based RFM source the tier shipped with, registered so the gate
    -- has something real to beat.
    kind            TEXT NOT NULL,
    target          TEXT NOT NULL,
    -- candidate | promoted | retired | rejected | insufficient_history
    status          TEXT NOT NULL,
    as_of           DATE,
    training_start  DATE,
    training_end    DATE,
    holdout_as_of   DATE,
    train_rows      INTEGER,
    holdout_rows    INTEGER,
    -- JSON: auc, log_loss, brier, base_rate, by_as_of. NULL when the candidate
    -- could not be validated, which is different from scoring badly.
    metrics         TEXT,
    incumbent_version TEXT,
    incumbent_metrics TEXT,
    -- JSON: the rule the decision was made by, so a reader can re-apply it.
    gate            TEXT,
    delta_auc       NUMERIC(8, 4),
    -- promoted | rejected | insufficient_history
    decision        TEXT,
    decision_reason TEXT,
    -- JSON: coefficients, scaler, feature list, reference distribution bins.
    -- NULL for a candidate that was never fitted.
    artifact        TEXT,
    run_id          TEXT,
    computed_at     TIMESTAMP WITH TIME ZONE NOT NULL,
    promoted_at     TIMESTAMP WITH TIME ZONE,
    promoted_by     TEXT
);
CREATE INDEX IF NOT EXISTS model_version_status ON model_version (status, computed_at);

CREATE TABLE IF NOT EXISTS model_drift (
    model_version  TEXT NOT NULL,
    as_of          DATE NOT NULL,
    run_id         TEXT NOT NULL,
    -- JSON: one entry per feature, each with its psi, the reference and current
    -- proportions, and the bin edges used.
    feature_psi    TEXT NOT NULL,
    prediction_psi NUMERIC(10, 6),
    max_feature_psi NUMERIC(10, 6),
    status         TEXT NOT NULL,
    reference_as_of DATE,
    -- JSON: the thresholds and what they mean, carried with the number so the
    -- reader never has to look up a convention.
    thresholds     TEXT,
    rows           INTEGER,
    computed_at    TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (model_version, as_of)
);
CREATE INDEX IF NOT EXISTS model_drift_recent ON model_drift (as_of DESC);
