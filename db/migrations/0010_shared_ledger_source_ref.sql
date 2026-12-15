BEGIN;

-- Período de transición (18-ago-26): Sheets sigue siendo la fuente de
-- verdad, cada escritura del ledger se espeja a Postgres en segundo plano
-- (ver webapp/backend/shared_ledger_mirror.py). source_ref guarda el id de
-- LEDGER_COMPARTIDO ("lg-xxxx") / la clave de cierre Sheets, para poder
-- encontrar/actualizar/borrar la fila espejo correcta en una edición
-- posterior sin depender de un uuid que el lado Sheets no conoce -- mismo
-- patrón que fincheck.transactions.source_ref (migración 0008) para el
-- migrador Sheets->Postgres de gastos personales.

ALTER TABLE fincheck.shared_expenses ADD COLUMN IF NOT EXISTS source_ref text;
ALTER TABLE fincheck.shared_settlements ADD COLUMN IF NOT EXISTS source_ref text;
ALTER TABLE fincheck.shared_recurrences ADD COLUMN IF NOT EXISTS source_ref text;
ALTER TABLE fincheck.shared_period_closures ADD COLUMN IF NOT EXISTS source_ref text;

CREATE UNIQUE INDEX IF NOT EXISTS shared_expenses_group_source_ref_uq
    ON fincheck.shared_expenses (group_id, source_ref) WHERE source_ref IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS shared_settlements_group_source_ref_uq
    ON fincheck.shared_settlements (group_id, source_ref) WHERE source_ref IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS shared_recurrences_group_source_ref_uq
    ON fincheck.shared_recurrences (group_id, source_ref) WHERE source_ref IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS shared_period_closures_group_source_ref_uq
    ON fincheck.shared_period_closures (group_id, source_ref) WHERE source_ref IS NOT NULL;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0010_shared_ledger_source_ref')
ON CONFLICT (version) DO NOTHING;

COMMIT;
