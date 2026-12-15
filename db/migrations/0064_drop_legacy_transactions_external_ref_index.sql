BEGIN;

SET LOCAL lock_timeout = '5s';

-- 0037 agrego el indice por usuario (user_id, source, external_ref) y dejo el
-- legado (source, external_ref) solo como via de rollback del codigo. El
-- codigo vigente ya usa unicamente el indice por usuario como arbitro del
-- ON CONFLICT, asi que el legado ya no protege nada y si bloquea: dos
-- usuarios que importan el mismo external_ref (ej. "lump-<tarjeta>-<mes>-<persona>")
-- chocan en un indice global y el segundo alta falla sin que el arbitro lo
-- absorba. Se retira solo si el indice por usuario existe y es valido.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_index
        WHERE indexrelid = to_regclass('fincheck.transactions_user_source_external_ref_uq')
          AND indisvalid
    ) THEN
        RAISE EXCEPTION 'transactions_user_source_external_ref_uq no existe o no es valido';
    END IF;
END $$;

DROP INDEX IF EXISTS fincheck.transactions_source_external_ref_uq;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0064_drop_legacy_transactions_external_ref_index')
ON CONFLICT (version) DO NOTHING;

COMMIT;
