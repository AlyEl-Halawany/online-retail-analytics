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
