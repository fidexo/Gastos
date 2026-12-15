BEGIN;

-- La revision compatible con shared_with_user_id debe estar sirviendo antes
-- de aplicar este retiro. Fallar rapido es preferible a bloquear escrituras.
SET LOCAL lock_timeout = '5s';

-- Resolver unicamente las etiquetas legacy confirmadas contra produccion.
-- Los UUID son literales a proposito: esta lista cerrada no admite fuzzy match.
UPDATE fincheck.transactions
SET shared_with_user_id = CASE lower(trim(shared_with))
    WHEN 'dani' THEN 'ba08d6d4-088d-51f4-80e7-5fbf885bf5ee'::uuid
    WHEN 'daniela' THEN 'ba08d6d4-088d-51f4-80e7-5fbf885bf5ee'::uuid
    WHEN 'martin' THEN '41bfbfa0-6f02-5c97-82b9-39c7f5a1de14'::uuid
    WHEN 'papá' THEN '2b4bae40-0888-5685-bbd7-0d56454d2e2e'::uuid
    WHEN 'papa' THEN '2b4bae40-0888-5685-bbd7-0d56454d2e2e'::uuid
    WHEN 'bea' THEN 'a105373c-0a61-5b61-9bdc-2de655cb6909'::uuid
    WHEN 'patricia' THEN '87294f5f-e34a-5db2-acda-8811db388605'::uuid
END
WHERE shared_with_user_id IS NULL
  AND lower(trim(shared_with)) IN (
      'dani',
      'daniela',
      'martin',
      'papá',
      'papa',
      'bea',
      'patricia'
  );

-- No descartar ningun texto no vacio que siga sin resolverse. Las etiquetas
-- vacias se dejan en NULL porque no representan gastos compartidos reales.
DO $$
DECLARE
    v_no_resueltas bigint;
BEGIN
    IF EXISTS (
        SELECT 1
        FROM information_schema.columns
        WHERE table_schema = 'fincheck'
          AND table_name = 'transactions'
          AND column_name = 'shared_with'
    ) THEN
        EXECUTE $sql$
            SELECT count(*)
            FROM fincheck.transactions
            WHERE shared_with_user_id IS NULL
              AND trim(COALESCE(shared_with, '')) <> ''
        $sql$ INTO v_no_resueltas;

        IF v_no_resueltas <> 0 THEN
            RAISE EXCEPTION
                'No se puede retirar transactions.shared_with: % fila(s) no resuelta(s)',
                v_no_resueltas;
        END IF;
    END IF;
END $$;

DROP INDEX IF EXISTS fincheck.transactions_active_additional_lump_uq;

ALTER TABLE fincheck.transactions
    DROP COLUMN IF EXISTS shared_with;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0048_drop_transactions_shared_with')
ON CONFLICT (version) DO NOTHING;

COMMIT;
