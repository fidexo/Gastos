BEGIN;

-- Identificador externo estable del movimiento en su sistema de origen.
-- Es nullable y no se completa historicamente: las filas existentes siguen
-- validas sin external_ref, mientras que los nuevos espejos pueden impedir
-- duplicados dentro de una misma fuente.
ALTER TABLE fincheck.transactions
    ADD COLUMN IF NOT EXISTS external_ref text;

CREATE UNIQUE INDEX IF NOT EXISTS transactions_source_external_ref_uq
    ON fincheck.transactions (source, external_ref)
    WHERE source IS NOT NULL AND external_ref IS NOT NULL;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0030_transactions_external_ref')
ON CONFLICT (version) DO NOTHING;

COMMIT;
