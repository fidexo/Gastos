BEGIN;

SET LOCAL lock_timeout = '5s';

-- merchant_name (fincheck.transactions/external_events, 0001) se pensó como
-- campo normalizado de comercio para habilitar búsqueda difusa (trigram,
-- transactions_merchant_trgm_idx) separada del texto libre de
-- `description` -- nunca se llegó a construir del lado de la app: ningún
-- productor la escribe, ningún consumidor la lee (grep exhaustivo sobre
-- services/, webapp/, scripts/), queda siempre en su default ''. Verificado
-- contra pg_stat_statements (3-sep-26) que las únicas consultas que la
-- tocan son el propio Table Editor de Supabase navegando la tabla y las
-- sentencias DDL de las migraciones -- ningún reporte externo real
-- depende de ella. Debatido con Codex y Gemini (los dos coincidieron en
-- borrar antes que dejar una columna/índice que sugiere una feature que
-- no existe): si en el futuro hace falta búsqueda difusa por comercio,
-- se diseña como feature completa (normalización, escritor en cada alta,
-- endpoint), no reactivando este campo huérfano.
DROP INDEX IF EXISTS fincheck.transactions_merchant_trgm_idx;
ALTER TABLE fincheck.transactions DROP COLUMN IF EXISTS merchant_name;
ALTER TABLE fincheck.external_events DROP COLUMN IF EXISTS merchant_name;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0044_drop_unused_merchant_name')
ON CONFLICT (version) DO NOTHING;

COMMIT;
