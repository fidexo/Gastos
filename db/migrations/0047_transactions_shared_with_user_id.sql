BEGIN;

-- La revision de Cloud Run vigente todavia lee/escribe shared_with hasta que
-- se despliegue el codigo de este corte. Por eso esta migracion es aditiva:
-- la columna text y su indice 0036 se retiran en una migracion posterior,
-- despues de verificar el despliegue. ALTER TABLE toma un lock breve; fallar
-- rapido es preferible a bloquear escrituras de transacciones.
SET LOCAL lock_timeout = '5s';

ALTER TABLE fincheck.transactions
    ADD COLUMN IF NOT EXISTS shared_with_user_id uuid;

-- Grupo (a): UUID textual valido que ademas referencia una identidad real.
UPDATE fincheck.transactions t
SET shared_with_user_id = u.id
FROM fincheck.users u
WHERE t.shared_with_user_id IS NULL
  AND u.id = CASE
      WHEN trim(COALESCE(t.shared_with, '')) ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
      THEN trim(t.shared_with)::uuid
      ELSE NULL
  END;

-- Grupo (b): nombre visible que resuelve a exactamente un usuario activo.
WITH nombres_unicos AS (
    SELECT lower(trim(display_name)) AS nombre_normalizado, min(id::text)::uuid AS user_id
    FROM fincheck.users
    WHERE status = 'active' AND trim(COALESCE(display_name, '')) <> ''
    GROUP BY lower(trim(display_name))
    HAVING count(DISTINCT id) = 1
)
UPDATE fincheck.transactions t
SET shared_with_user_id = n.user_id
FROM nombres_unicos n
WHERE t.shared_with_user_id IS NULL
  AND trim(COALESCE(t.shared_with, '')) <> ''
  AND lower(trim(t.shared_with)) = n.nombre_normalizado;

-- Grupo (c) queda deliberadamente en NULL. Los NOTICE permiten reportar el
-- resultado al aplicar sin forzar una conversion ambigua o inexistente.
DO $$
DECLARE
    v_uuid bigint;
    v_nombre_unico bigint;
    v_no_resueltas bigint;
BEGIN
    SELECT count(*) INTO v_uuid
    FROM fincheck.transactions
    WHERE shared_with_user_id IS NOT NULL
      AND trim(COALESCE(shared_with, '')) ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$';

    SELECT count(*) INTO v_nombre_unico
    FROM fincheck.transactions
    WHERE shared_with_user_id IS NOT NULL
      AND trim(COALESCE(shared_with, '')) <> ''
      AND trim(shared_with) !~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$';

    SELECT count(*) INTO v_no_resueltas
    FROM fincheck.transactions
    WHERE trim(COALESCE(shared_with, '')) <> ''
      AND shared_with_user_id IS NULL;

    RAISE NOTICE 'transactions.shared_with grupo (a), UUID valido: %', v_uuid;
    RAISE NOTICE 'transactions.shared_with grupo (b), nombre activo unico: %', v_nombre_unico;
    RAISE NOTICE 'transactions.shared_with grupo (c), no resueltas (conservadas): %', v_no_resueltas;
END $$;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'transactions_shared_with_user_id_fkey'
          AND conrelid = 'fincheck.transactions'::regclass
    ) THEN
        ALTER TABLE fincheck.transactions
            ADD CONSTRAINT transactions_shared_with_user_id_fkey
            FOREIGN KEY (shared_with_user_id) REFERENCES fincheck.users(id)
            NOT VALID;
    END IF;
END $$;

ALTER TABLE fincheck.transactions
    VALIDATE CONSTRAINT transactions_shared_with_user_id_fkey;

CREATE INDEX IF NOT EXISTS transactions_shared_with_user_id_idx
    ON fincheck.transactions (shared_with_user_id)
    WHERE shared_with_user_id IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS transactions_active_additional_lump_user_uq
    ON fincheck.transactions (
        user_id,
        (date_trunc('month', occurred_on::timestamp)::date),
        (upper(split_part(external_ref, '-', 2))),
        shared_with_user_id
    )
    WHERE source IN ('gastos_tc', 'sheets_gastos_tc')
      AND external_ref LIKE 'lump-%'
      AND shared_with_user_id IS NOT NULL
      AND deleted_at IS NULL;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0047_transactions_shared_with_user_id')
ON CONFLICT (version) DO NOTHING;

COMMIT;
