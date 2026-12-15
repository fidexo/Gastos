BEGIN;

-- Idempotencia real para el migrador Sheets->Postgres (scripts/migrar_gastos_bot.py
-- y los que sigan): reinsertar el mismo lote con ON CONFLICT DO NOTHING nunca
-- duplica. Parcial porque las transacciones cargadas por la app (no por un
-- migrador) no tienen source_ref.
CREATE UNIQUE INDEX IF NOT EXISTS transactions_user_source_ref_uq
    ON fincheck.transactions (user_id, source, source_ref)
    WHERE source_ref IS NOT NULL;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0008_transactions_source_ref_unique')
ON CONFLICT (version) DO NOTHING;

COMMIT;
