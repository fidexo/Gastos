BEGIN;

-- Un resumen representa un unico snapshot por adicional, red y periodo.
-- La identidad es shared_with (UUID), nunca el nombre impreso en el PDF.
-- Las filas en papelera quedan fuera para conservar el borrado recuperable.
CREATE UNIQUE INDEX IF NOT EXISTS transactions_active_additional_lump_uq
    ON fincheck.transactions (
        user_id,
        (date_trunc('month', occurred_on::timestamp)::date),
        (upper(split_part(external_ref, '-', 2))),
        shared_with
    )
    WHERE source IN ('gastos_tc', 'sheets_gastos_tc')
      AND external_ref LIKE 'lump-%'
      AND shared_with IS NOT NULL
      AND deleted_at IS NULL;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0036_unique_active_additional_lumps')
ON CONFLICT (version) DO NOTHING;

COMMIT;
