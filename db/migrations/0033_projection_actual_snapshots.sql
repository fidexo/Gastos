BEGIN;

CREATE TABLE IF NOT EXISTS fincheck.projection_actual_snapshots (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES fincheck.users(id),
    period date NOT NULL CHECK (period = date_trunc('month', period)::date),
    detail jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(detail) = 'array'),
    projected_expenses numeric(18, 2),
    actual_expenses numeric(18, 2),
    deviation numeric(18, 2),
    actual_balance numeric(18, 2),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, period)
);

ALTER TABLE fincheck.projection_actual_snapshots ENABLE ROW LEVEL SECURITY;
ALTER TABLE fincheck.projection_actual_snapshots FORCE ROW LEVEL SECURITY;

CREATE POLICY owner_all ON fincheck.projection_actual_snapshots
    FOR ALL TO fincheck_backend
    USING (user_id = fincheck.current_user_id())
    WITH CHECK (user_id = fincheck.current_user_id());

CREATE TRIGGER audit_change
    AFTER INSERT OR UPDATE OR DELETE ON fincheck.projection_actual_snapshots
    FOR EACH ROW EXECUTE FUNCTION fincheck.audit_row_change();

GRANT INSERT, SELECT, UPDATE, DELETE
    ON fincheck.projection_actual_snapshots TO fincheck_backend;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0033_projection_actual_snapshots')
ON CONFLICT (version) DO NOTHING;

COMMIT;
