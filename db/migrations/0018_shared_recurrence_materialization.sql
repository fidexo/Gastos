BEGIN;

-- #6: la plantilla debe conservar los datos necesarios para materializar
-- ocurrencias futuras sin volver a consultar Google Sheets.
ALTER TABLE fincheck.shared_recurrences
    ADD COLUMN IF NOT EXISTS amount numeric(18,2),
    ADD COLUMN IF NOT EXISTS amount_type text,
    ADD COLUMN IF NOT EXISTS start_period text;

ALTER TABLE fincheck.shared_recurrences
    ADD CONSTRAINT shared_recurrences_amount_type_ck
    CHECK (amount_type IS NULL OR amount_type IN ('cuota', 'total'));

COMMENT ON COLUMN fincheck.shared_recurrences.amount IS
    'Importe ingresado para la serie; amount_type indica si es por cuota o total.';
COMMENT ON COLUMN fincheck.shared_recurrences.amount_type IS
    'Modalidad del importe del contrato HTTP/Sheets: cuota o total.';
COMMENT ON COLUMN fincheck.shared_recurrences.start_period IS
    'Primer periodo de la serie en formato mmm-aa (por ejemplo, ago-26).';

-- Además del bloqueo FOR UPDATE del materializador, esta clave protege
-- contra dos procesos que intenten insertar la misma ocurrencia a la vez.
CREATE UNIQUE INDEX IF NOT EXISTS shared_expenses_recurrence_occurrence_uq
    ON fincheck.shared_expenses (recurrence_id, occurrence_n)
    WHERE recurrence_id IS NOT NULL AND occurrence_n IS NOT NULL;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0018_shared_recurrence_materialization')
ON CONFLICT (version) DO NOTHING;

COMMIT;
