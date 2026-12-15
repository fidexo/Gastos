-- Bloque 4 (segunda mitad) de la migración a Postgres: espejo de CARGAS
-- MANUALES (layout columna-por-mes en Sheets, ver services/sheets.py::
-- actualizar_carga_manual/registrar_traslado_cargas_manuales y
-- finance/constants.py::FILAS_CARGAS_MANUALES). A diferencia de PAGOS,
-- acá no hay historial de escrituras que preservar -- cada celda de
-- Sheets es un valor ÚNICO por (concepto, mes), pisado en cada edición,
-- así que la clave natural es (user_id, concept, period) directo, sin
-- necesidad de un source_ref inventado.
CREATE TABLE IF NOT EXISTS fincheck.manual_charges (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES fincheck.users(id),
    concept text NOT NULL,
    period text NOT NULL,
    amount numeric(18,2) NOT NULL DEFAULT 0,
    confirmed boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, concept, period)
);

ALTER TABLE fincheck.manual_charges ENABLE ROW LEVEL SECURITY;
ALTER TABLE fincheck.manual_charges FORCE ROW LEVEL SECURITY;

CREATE POLICY owner_all ON fincheck.manual_charges
    FOR ALL USING (user_id = fincheck.current_user_id());

CREATE TRIGGER audit_change
    AFTER INSERT OR UPDATE OR DELETE ON fincheck.manual_charges
    FOR EACH ROW EXECUTE FUNCTION fincheck.audit_row_change();

GRANT INSERT, SELECT, UPDATE, DELETE ON fincheck.manual_charges TO fincheck_backend;
