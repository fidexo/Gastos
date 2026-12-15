BEGIN;

SET LOCAL lock_timeout = '5s';

-- Unificación mail/PDF (11-dic-26, pedido de Martin: "que ese gasto sea UNO,
-- no DOS"; recomendación de Codex: vincular en vez de borrar). Hasta hoy,
-- cuando el resumen confirmaba un consumo cargado por mail, la fila del mail
-- iba a la papelera y se creaba otra para el PDF, sin guardar la relación (la
-- Papelera la adivinaba por mes+monto+comercio). Desde ahora la fila del mail
-- se adopta como la del resumen; cuando eso no se puede, y para los pares
-- viejos, la copia del mail queda en la papelera apuntando al consumo que la
-- reemplazó. No se borra nada: es reversible y la Papelera deja de mostrarla.
ALTER TABLE fincheck.transactions
    ADD COLUMN IF NOT EXISTS replaced_by_transaction_id uuid
        REFERENCES fincheck.transactions(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS replaced_reason text,
    ADD COLUMN IF NOT EXISTS replaced_at timestamptz;

ALTER TABLE fincheck.transactions
    DROP CONSTRAINT IF EXISTS transactions_replaced_by_not_self;
ALTER TABLE fincheck.transactions
    ADD CONSTRAINT transactions_replaced_by_not_self
        CHECK (replaced_by_transaction_id IS NULL OR replaced_by_transaction_id <> id);

CREATE INDEX IF NOT EXISTS transactions_replaced_by_idx
    ON fincheck.transactions (replaced_by_transaction_id)
    WHERE replaced_by_transaction_id IS NOT NULL;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0072_transactions_replaced_by')
ON CONFLICT (version) DO NOTHING;

COMMIT;
