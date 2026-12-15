BEGIN;

SET LOCAL lock_timeout = '5s';

-- "Proyectado vs Real" se elimino de la app el 28-nov-26 (commit a68872c):
-- no queda codigo que lea ni escriba esta tabla. Estaba congelada en ago-26
-- (solo la alimento un backfill unico desde la hoja PROY vs REAL).
DROP TABLE IF EXISTS fincheck.projection_actual_snapshots;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0068_drop_projection_actual_snapshots')
ON CONFLICT (version) DO NOTHING;

COMMIT;
