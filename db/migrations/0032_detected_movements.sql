BEGIN;

CREATE TABLE IF NOT EXISTS fincheck.detected_movements (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES fincheck.users(id),
    external_id text NOT NULL CHECK (btrim(external_id) <> ''),
    source text NOT NULL CHECK (btrim(source) <> ''),
    movement_type text NOT NULL CHECK (btrim(movement_type) <> ''),
    detail text NOT NULL DEFAULT '',
    amount numeric(18, 2) NOT NULL,
    status text NOT NULL DEFAULT 'PENDIENTE' CHECK (
        status IN ('PENDIENTE', 'CARGADO', 'IGNORADO', 'CARGADO_SIN_LEDGER')
    ),
    detected_at timestamptz NOT NULL DEFAULT now(),
    resolved_at timestamptz,
    occurred_on date,
    suggested_period text,
    suggested_category text,
    ledger_pending jsonb,
    card text,
    last4 text,
    installments integer NOT NULL DEFAULT 1 CHECK (installments >= 1),
    installment_number integer NOT NULL DEFAULT 1 CHECK (
        installment_number >= 1 AND installment_number <= installments
    ),
    telegram_notice_status text CHECK (telegram_notice_status IN ('PENDIENTE', 'ENVIADO')),
    telegram_notified_at timestamptz,
    total_amount numeric(18, 2),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, external_id)
);

CREATE INDEX IF NOT EXISTS detected_movements_user_status_idx
    ON fincheck.detected_movements (user_id, status, detected_at DESC);
CREATE INDEX IF NOT EXISTS detected_movements_dedup_idx
    ON fincheck.detected_movements (user_id, occurred_on, amount);

ALTER TABLE fincheck.detected_movements ENABLE ROW LEVEL SECURITY;
ALTER TABLE fincheck.detected_movements FORCE ROW LEVEL SECURITY;

CREATE POLICY owner_all ON fincheck.detected_movements
    FOR ALL TO fincheck_backend
    USING (user_id = fincheck.current_user_id())
    WITH CHECK (user_id = fincheck.current_user_id());

CREATE TRIGGER audit_change
    AFTER INSERT OR UPDATE OR DELETE ON fincheck.detected_movements
    FOR EACH ROW EXECUTE FUNCTION fincheck.audit_row_change();

GRANT INSERT, SELECT, UPDATE, DELETE ON fincheck.detected_movements TO fincheck_backend;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0032_detected_movements')
ON CONFLICT (version) DO NOTHING;

COMMIT;
