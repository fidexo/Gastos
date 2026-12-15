BEGIN;

-- La identidad externa pertenece al usuario que importo el movimiento.
-- El indice legado (source, external_ref) se conserva durante este release
-- para permitir rollback del codigo; se retirara en una migracion posterior,
-- solo despues del soak productivo y de eliminar revisiones antiguas.
CREATE UNIQUE INDEX IF NOT EXISTS transactions_user_source_external_ref_uq
    ON fincheck.transactions (user_id, source, external_ref)
    WHERE source IS NOT NULL AND external_ref IS NOT NULL;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0037_transactions_user_source_external_ref_index')
ON CONFLICT (version) DO NOTHING;

COMMIT;
