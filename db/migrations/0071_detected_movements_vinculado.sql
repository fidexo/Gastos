BEGIN;

SET LOCAL lock_timeout = '5s';

-- Vincular un movimiento detectado con un gasto fijo de Mis Pagos (ej.
-- expensas) lo dejaba IGNORADO, igual que rechazarlo: el historial lo
-- mostraba como "Rechazado" (pedido de Martin, 10-dic-26). Estado propio
-- y a qué concepto/mes quedó vinculado.
ALTER TABLE fincheck.detected_movements
    DROP CONSTRAINT IF EXISTS detected_movements_status_check;
ALTER TABLE fincheck.detected_movements
    ADD CONSTRAINT detected_movements_status_check CHECK (
        status IN ('PENDIENTE', 'CARGADO', 'IGNORADO', 'CARGADO_SIN_LEDGER', 'VINCULADO')
    );

ALTER TABLE fincheck.detected_movements
    ADD COLUMN IF NOT EXISTS linked_concept text,
    ADD COLUMN IF NOT EXISTS linked_period text;

-- Los vínculos que ya registraron su pago (desde el 10-dic-26 el pago lleva
-- source_ref 'propio:vinculo:<external_id>'). Los anteriores no se pueden
-- distinguir de un rechazo y quedan IGNORADO.
UPDATE fincheck.detected_movements dm
   SET status = 'VINCULADO', linked_concept = fp.concepto, linked_period = fp.period,
       updated_at = now()
  FROM fincheck.family_payments fp
 WHERE dm.status = 'IGNORADO'
   AND fp.user_id = dm.user_id
   AND fp.source_ref = 'propio:vinculo:' || dm.external_id
   AND fp.deleted_at IS NULL;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0071_detected_movements_vinculado')
ON CONFLICT (version) DO NOTHING;

COMMIT;
