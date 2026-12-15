BEGIN;

-- Bloque 2 de la migracion a Postgres (ver artifact "Ruta a Postgres",
-- 18-ago-26, y Skills/fincheck-supabase-migration/SKILL.md): tabla de
-- overrides ("adelantos") de PROYECCION -- el unico dato que la hoja
-- PROYECCION guarda de verdad (todo lo demas es formula). Sheets:
-- PROYECCION!A81:C199, servicios/sheets.py::guardar_override_proyeccion/
-- eliminar_fila_proyeccion. Un "adelanto" precarga el monto YA CONOCIDO
-- de un egreso fijo (Depto, Expensas, Edenor, Metrogas, ABL, Seguros,
-- Internet, Celular, Gimnasio, Club -- ver finance/constants.py::
-- PROYECCION_CONCEPTOS_FIJOS) para un mes futuro, en vez de dejar que la
-- proyeccion lo estime por inflacion.
--
-- Clave natural (user_id, concept, period): el flujo real (bot y webapp)
-- siempre hace upsert por concepto+mes, nunca crea una segunda fila para
-- el mismo par -- coincide con el UNIQUE de acá. Sheets tolera filas
-- manuales duplicadas (alguien las agrega a mano fuera del bot; la
-- formula real usa SUMAR.SI.CONJUNTO/SUMIFS, que suma TODAS); el backfill
-- (scripts/backfill_proyeccion_overrides.py) las colapsa sumandolas antes
-- de insertar, para no violar el UNIQUE con el mismo resultado neto que
-- ya calcula la formula.
CREATE TABLE IF NOT EXISTS fincheck.proyeccion_overrides (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES fincheck.users(id),
    concept text NOT NULL,
    period date NOT NULL,
    amount numeric(18,2) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, concept, period)
);

ALTER TABLE fincheck.proyeccion_overrides ENABLE ROW LEVEL SECURITY;
ALTER TABLE fincheck.proyeccion_overrides FORCE ROW LEVEL SECURITY;

CREATE POLICY owner_all ON fincheck.proyeccion_overrides
    FOR ALL USING (user_id = fincheck.current_user_id());

CREATE TRIGGER audit_change
    AFTER INSERT OR UPDATE OR DELETE ON fincheck.proyeccion_overrides
    FOR EACH ROW EXECUTE FUNCTION fincheck.audit_row_change();

GRANT INSERT, SELECT, UPDATE, DELETE ON fincheck.proyeccion_overrides TO fincheck_backend;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0022_proyeccion_overrides')
ON CONFLICT (version) DO NOTHING;

COMMIT;
