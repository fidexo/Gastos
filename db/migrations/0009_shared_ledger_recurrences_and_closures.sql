BEGIN;

-- Ledger compartido (reemplazo de Splitwise, ver Skills/fincheck-supabase-migration)
-- migra de Google Sheets (LEDGER_COMPARTIDO) a estas tablas -- 0001 ya creó
-- groups/group_members/shared_expenses/shared_expense_participants/
-- shared_settlements, pero sin recurrencias ni cierres de mes (columnas S-W
-- del Sheet: periodo, serie_id, ocurrencia_n, ocurrencias_total,
-- recurrencia_tipo no tenían dónde aterrizar). Esta migración es aditiva,
-- no toca ninguna columna/constraint ya existente de 0001.

ALTER TABLE fincheck.shared_expenses
    ADD COLUMN IF NOT EXISTS period text,
    ADD COLUMN IF NOT EXISTS occurrence_n integer,
    ADD COLUMN IF NOT EXISTS occurrences_total integer,
    ADD COLUMN IF NOT EXISTS origen text;

COMMENT ON COLUMN fincheck.shared_expenses.period IS
    'Mes de imputación de la deuda ("ago-26"), puede diferir de occurred_on -- un consumo de tarjeta de julio puede resumir/imputarse a agosto, mismo criterio que GASTOS BOT/mes_imputado_bna.';

-- Plantilla de gasto recurrente (cuota fija N veces, o mensual indefinido).
-- participant_ids siempre longitud 2 (pagador + una contraparte) -- mismo
-- límite que finance/split_ledger.py::validar_gasto ya exige para gastos
-- sueltos, no se amplía acá.
CREATE TABLE IF NOT EXISTS fincheck.shared_recurrences (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    group_id uuid NOT NULL REFERENCES fincheck.groups(id),
    description text NOT NULL,
    category text NOT NULL DEFAULT '',
    currency char(3) NOT NULL DEFAULT 'ARS',
    paid_by uuid NOT NULL REFERENCES fincheck.users(id),
    participant_ids uuid[] NOT NULL,
    split_mode text NOT NULL CHECK (split_mode IN ('equal', 'exact', 'percentage')),
    splits jsonb,
    recurrence_type text NOT NULL CHECK (recurrence_type IN ('mensual', 'fija')),
    total_occurrences integer,
    created_by uuid NOT NULL REFERENCES fincheck.users(id),
    archived_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK (
        (recurrence_type = 'mensual' AND total_occurrences IS NULL) OR
        (recurrence_type = 'fija' AND total_occurrences IS NOT NULL AND total_occurrences > 0)
    ),
    CHECK (array_length(participant_ids, 1) = 2)
);

ALTER TABLE fincheck.shared_expenses
    ADD COLUMN IF NOT EXISTS recurrence_id uuid REFERENCES fincheck.shared_recurrences(id);

-- Cierre de un período (moneda + contraparte + mes): saldar y, si queda
-- saldo a favor, trasladarlo como un shared_expenses nuevo al mes
-- siguiente (carried_forward_expense_id). Nunca se borra un cierre --
-- revertir lo marca (reverted_at/reverted_by), mismo criterio que la
-- papelera del resto del proyecto (nunca destruir historial).
CREATE TABLE IF NOT EXISTS fincheck.shared_period_closures (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    group_id uuid NOT NULL REFERENCES fincheck.groups(id),
    currency char(3) NOT NULL DEFAULT 'ARS',
    counterpart_user_id uuid NOT NULL REFERENCES fincheck.users(id),
    period text NOT NULL,
    net_amount numeric(18,2) NOT NULL,
    closed_by uuid NOT NULL REFERENCES fincheck.users(id),
    closed_at timestamptz NOT NULL DEFAULT now(),
    carried_forward_expense_id uuid REFERENCES fincheck.shared_expenses(id),
    reverted_at timestamptz,
    reverted_by uuid REFERENCES fincheck.users(id)
);

-- validate_shared_members() (0001) ganaba una rama nueva para
-- shared_recurrences -- mismo chequeo que ya hace para shared_expenses,
-- extendido a los participantes de la plantilla.
CREATE OR REPLACE FUNCTION fincheck.validate_shared_members()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = fincheck, pg_temp
AS $$
DECLARE
    v_group_id uuid;
    v_user_ids uuid[];
    v_user_id uuid;
BEGIN
    IF TG_TABLE_NAME = 'shared_expenses' THEN
        v_group_id := NEW.group_id;
        v_user_ids := ARRAY[NEW.paid_by, NEW.created_by];
    ELSIF TG_TABLE_NAME = 'shared_settlements' THEN
        v_group_id := NEW.group_id;
        v_user_ids := ARRAY[NEW.paid_by, NEW.paid_to, NEW.created_by];
    ELSIF TG_TABLE_NAME = 'shared_recurrences' THEN
        v_group_id := NEW.group_id;
        v_user_ids := ARRAY[NEW.paid_by, NEW.created_by] || NEW.participant_ids;
    ELSE
        SELECT e.group_id INTO v_group_id
        FROM fincheck.shared_expenses e
        WHERE e.id = NEW.expense_id;
        v_user_ids := ARRAY[NEW.user_id];
    END IF;

    FOREACH v_user_id IN ARRAY v_user_ids LOOP
        IF NOT EXISTS (
            SELECT 1 FROM fincheck.group_members gm
            WHERE gm.group_id = v_group_id
              AND gm.user_id = v_user_id
              AND gm.status = 'active'
        ) THEN
            RAISE EXCEPTION 'shared record references a non-active group member';
        END IF;
    END LOOP;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS validate_shared_members ON fincheck.shared_recurrences;
CREATE TRIGGER validate_shared_members
BEFORE INSERT OR UPDATE ON fincheck.shared_recurrences
FOR EACH ROW EXECUTE FUNCTION fincheck.validate_shared_members();

-- audit_row_change() (0001) ya extrae group_id genéricamente de cualquier
-- fila que tenga esa columna -- shared_recurrences y shared_period_closures
-- la tienen, no hace falta tocar la función, solo engancharles el trigger.
DO $$
DECLARE
    v_table text;
BEGIN
    FOREACH v_table IN ARRAY ARRAY['shared_recurrences', 'shared_period_closures'] LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS audit_change ON fincheck.%I', v_table);
        EXECUTE format(
            'CREATE TRIGGER audit_change AFTER INSERT OR UPDATE OR DELETE ON fincheck.%I '
            'FOR EACH ROW EXECUTE FUNCTION fincheck.audit_row_change()', v_table
        );
    END LOOP;
END $$;

DO $$
DECLARE
    v_table text;
BEGIN
    FOREACH v_table IN ARRAY ARRAY['shared_recurrences', 'shared_period_closures'] LOOP
        EXECUTE format('ALTER TABLE fincheck.%I ENABLE ROW LEVEL SECURITY', v_table);
        EXECUTE format('ALTER TABLE fincheck.%I FORCE ROW LEVEL SECURITY', v_table);
    END LOOP;
END $$;

CREATE POLICY shared_recurrences_members_all ON fincheck.shared_recurrences FOR ALL
    USING (fincheck.is_group_member(group_id)) WITH CHECK (fincheck.is_group_member(group_id));

CREATE POLICY shared_period_closures_members_all ON fincheck.shared_period_closures FOR ALL
    USING (fincheck.is_group_member(group_id)) WITH CHECK (fincheck.is_group_member(group_id));

GRANT SELECT, INSERT, UPDATE, DELETE ON
    fincheck.shared_recurrences,
    fincheck.shared_period_closures
TO fincheck_backend;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0009_shared_ledger_recurrences_and_closures')
ON CONFLICT (version) DO NOTHING;

COMMIT;
