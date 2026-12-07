-- Postgres-only hardening for the model registry. Applied after
-- model_schema.sql when the state store is Postgres.
--
-- The registry is a record of decisions, so the decision itself is immutable:
-- a verdict can be read again, never edited. Status may move (a candidate
-- becomes promoted, a promoted version becomes retired), because that is the
-- registry doing its job rather than rewriting history.

CREATE OR REPLACE FUNCTION model_version_decision_is_final() RETURNS trigger AS $fn$
BEGIN
    IF NEW.decision IS DISTINCT FROM OLD.decision
       OR NEW.metrics IS DISTINCT FROM OLD.metrics
       OR NEW.gate IS DISTINCT FROM OLD.gate
       OR NEW.delta_auc IS DISTINCT FROM OLD.delta_auc
       OR NEW.computed_at IS DISTINCT FROM OLD.computed_at THEN
        RAISE EXCEPTION 'model_version % : the decision, its metrics and its gate are final', OLD.model_version;
    END IF;
    RETURN NEW;
END;
$fn$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS model_version_decision_final ON model_version;
CREATE TRIGGER model_version_decision_final
    BEFORE UPDATE ON model_version
    FOR EACH ROW EXECUTE FUNCTION model_version_decision_is_final();

CREATE OR REPLACE FUNCTION model_registry_no_delete() RETURNS trigger AS $fn$
BEGIN
    RAISE EXCEPTION '% is a record: % is not permitted', TG_TABLE_NAME, TG_OP;
END;
$fn$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS model_version_no_delete ON model_version;
CREATE TRIGGER model_version_no_delete
    BEFORE DELETE ON model_version
    FOR EACH ROW EXECUTE FUNCTION model_registry_no_delete();

DROP TRIGGER IF EXISTS model_drift_no_delete ON model_drift;
CREATE TRIGGER model_drift_no_delete
    BEFORE DELETE ON model_drift
    FOR EACH ROW EXECUTE FUNCTION model_registry_no_delete();
