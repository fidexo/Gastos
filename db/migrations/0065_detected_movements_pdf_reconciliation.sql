BEGIN;

SET LOCAL lock_timeout = '5s';

-- Si un consumo del PDF matchea una transaccion creada desde un mail pero
-- la conciliacion no puede terminar, el nuevo movimiento PENDIENTE necesita
-- conservar esa relacion para que aceptar/reprocesar pueda migrar el ledger
-- y archivar la transaccion del mail de forma idempotente. Ninguna columna
-- existente expresa esta correlacion sin mezclar contratos.
ALTER TABLE fincheck.detected_movements
    ADD COLUMN reconciliation_transaction_id uuid NULL
    REFERENCES fincheck.transactions(id);

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0065_detected_movements_pdf_reconciliation')
ON CONFLICT (version) DO NOTHING;

COMMIT;
