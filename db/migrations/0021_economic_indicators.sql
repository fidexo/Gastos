BEGIN;

-- Bloque 2 de la migracion a Postgres (ver artifact "Ruta a Postgres",
-- 18-ago-26, y Skills/fincheck-supabase-migration/SKILL.md): destino para
-- los indicadores BCRA (Dolar oficial/blue/MEP, Inflacion mensual) que hoy
-- RESUMEN muestra pero que NO son formulas de Sheets -- los escribe
-- services/scheduler.py::sync_bcra_job (cron diario 08:00) directo como
-- valores, vía services/sheets.py::_sync_actualizar_indicador_bcra (solo
-- si la celda esta vacia, nunca pisa un valor ya escrito).
--
-- A diferencia de TODO lo demas en el esquema, esta data es GLOBAL de
-- mercado (el dolar blue de hoy es el mismo para Martin, Dani, o
-- cualquier usuario futuro) -- por eso la tabla NO tiene user_id, ni
-- policy de "owner". Lectura: cualquier sesion autenticada. Escritura:
-- solo admin (el cron corre con el contexto de Martin, ya marcado
-- is_admin=true desde el 21-ago-26, migracion previa de esta misma
-- sesion) -- evita que un usuario cualquiera pueda alterar un dato de
-- mercado que ve todo el mundo.
CREATE TABLE IF NOT EXISTS fincheck.economic_indicators (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    indicator text NOT NULL CHECK (indicator IN ('dolar_oficial', 'dolar_blue', 'dolar_mep', 'inflacion_mensual')),
    period date NOT NULL,
    value numeric(18,4) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (indicator, period)
);

ALTER TABLE fincheck.economic_indicators ENABLE ROW LEVEL SECURITY;
ALTER TABLE fincheck.economic_indicators FORCE ROW LEVEL SECURITY;

CREATE POLICY economic_indicators_read ON fincheck.economic_indicators
    FOR SELECT USING (fincheck.current_user_id() IS NOT NULL);
CREATE POLICY economic_indicators_admin_write ON fincheck.economic_indicators
    FOR ALL USING (fincheck.current_is_admin()) WITH CHECK (fincheck.current_is_admin());

-- Sin trigger de auditoria: fincheck.audit_row_change() exige
-- owner_user_id O group_id (CHECK de audit_events), y esta tabla no tiene
-- ninguno de los dos a proposito (dato global, sin dueño) -- mismo
-- criterio que 'categories' (tambien tiene filas globales user_id IS
-- NULL), que tampoco esta en la lista de tablas auditadas de 0001.

CREATE INDEX IF NOT EXISTS economic_indicators_period_idx
    ON fincheck.economic_indicators (period);

-- Sin esto la tabla queda solo accesible por 'postgres' -- crear una tabla
-- via apply_migration (rol 'postgres') no hereda el grant de fincheck_backend
-- automaticamente (gotcha real de Bloque 4, ver SKILL.md).
GRANT INSERT, SELECT, UPDATE, DELETE ON fincheck.economic_indicators TO fincheck_backend;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0021_economic_indicators')
ON CONFLICT (version) DO NOTHING;

COMMIT;
