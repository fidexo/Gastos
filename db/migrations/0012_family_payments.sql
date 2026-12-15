-- Bloque 4 de la migración a Postgres (ver artifact "Ruta a Postgres",
-- 18-ago-26, y Skills/fincheck-supabase-migration/SKILL.md): espejo de
-- PAGOS (deuda de tarjeta familiar con Papá/Tomas, services/pagos.py) --
-- explícitamente DISTINTO del ledger compartido Martin/Dani
-- (fincheck.shared_expenses) y de las transacciones personales
-- (fincheck.transactions). Sin tabla previa, primera vez que este dato
-- entra a Postgres.
--
-- Sin id natural en Sheets (PAGOS no tiene columna id, ni Papelera --
-- services/pagos.py::borrar_pago hace un hard delete real buscando por
-- quien+monto+tipo+concepto). source_ref = fecha+quien+concepto+tipo
-- (la fecha incluye segundos, generada en el momento de la escritura --
-- suficiente para ser único en la práctica).
CREATE TABLE IF NOT EXISTS fincheck.family_payments (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES fincheck.users(id),
    source_ref text NOT NULL,
    occurred_on date NOT NULL,
    period text NOT NULL,
    quien text NOT NULL,
    concepto text,
    amount numeric(18,2) NOT NULL,
    tipo text NOT NULL,
    nota text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    deleted_at timestamptz,
    UNIQUE (user_id, source_ref)
);

ALTER TABLE fincheck.family_payments ENABLE ROW LEVEL SECURITY;
ALTER TABLE fincheck.family_payments FORCE ROW LEVEL SECURITY;

CREATE POLICY owner_all ON fincheck.family_payments
    FOR ALL USING (user_id = fincheck.current_user_id());

CREATE TRIGGER audit_change
    AFTER INSERT OR UPDATE OR DELETE ON fincheck.family_payments
    FOR EACH ROW EXECUTE FUNCTION fincheck.audit_row_change();

CREATE INDEX IF NOT EXISTS family_payments_user_period_idx
    ON fincheck.family_payments (user_id, period) WHERE deleted_at IS NULL;

-- Sin esto la tabla queda solo accesible por 'postgres' -- las migraciones
-- anteriores heredaban el grant de ALTER DEFAULT PRIVILEGES (migración
-- 0002), pero corriendo esta vía MCP (rol 'postgres') no se hereda solo,
-- hay que otorgarlo explícito (encontrado en vivo al verificar grants
-- antes de escribir el mirror, no en producción).
GRANT INSERT, SELECT, UPDATE, DELETE ON fincheck.family_payments TO fincheck_backend;
