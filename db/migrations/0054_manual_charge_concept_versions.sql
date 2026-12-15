BEGIN;

SET LOCAL lock_timeout = '5s';

-- Historial de label/bucket por período (13-sep-26, hallazgo de auditoría
-- cruzada: archivar o renombrar un concepto de "Cargar manual" reescribía
-- resúmenes de meses PASADOS, porque services/resumen_db.py::
-- _calcular_resumen_minimo filtraba fincheck.manual_charge_concepts.
-- archived_at IS NULL sin acotar por período -- afectaba CUALQUIER mes
-- que se recalculara, no solo desde hoy en adelante).
--
-- Cada fila es un rango [valid_from, valid_until) de vigencia de un
-- label/bucket concretos para un concepto. `archivar`/`renombrar`
-- (services/manual_charge_concepts_db.py) cierran la versión vigente y
-- abren una nueva desde el período del cambio -- los meses anteriores
-- conservan el label/bucket tal como estaban en ese momento.
--
-- Sin solapamiento se garantiza por construcción en la aplicación (un
-- solo escritor, siempre cierra la vigente en el mismo período en que
-- abre la siguiente) más este índice: a lo sumo una versión ABIERTA
-- (valid_until IS NULL) por concepto -- suficiente para el patrón de
-- acceso real de hoy, sin depender de una extensión de Postgres
-- (btree_gist) para un EXCLUDE completo que ningún otro escritor necesita.
CREATE TABLE IF NOT EXISTS fincheck.manual_charge_concept_versions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    concept_id uuid NOT NULL REFERENCES fincheck.manual_charge_concepts(id),
    label text NOT NULL,
    bucket text NOT NULL CHECK (bucket IN ('fijo', 'ingreso')),
    valid_from date NOT NULL,
    valid_until date,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK (valid_until IS NULL OR valid_until > valid_from)
);

CREATE UNIQUE INDEX IF NOT EXISTS manual_charge_concept_versions_una_abierta_uq
    ON fincheck.manual_charge_concept_versions (concept_id)
    WHERE valid_until IS NULL;

CREATE INDEX IF NOT EXISTS manual_charge_concept_versions_concept_idx
    ON fincheck.manual_charge_concept_versions (concept_id, valid_from);

ALTER TABLE fincheck.manual_charge_concept_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE fincheck.manual_charge_concept_versions FORCE ROW LEVEL SECURITY;

CREATE POLICY owner_all ON fincheck.manual_charge_concept_versions
    FOR ALL USING (
        concept_id IN (
            SELECT id FROM fincheck.manual_charge_concepts
            WHERE user_id = fincheck.current_user_id()
        )
    );

-- Sin trigger de auditoría genérico a propósito: fincheck.audit_row_change()
-- (0040) no tiene columna user_id/titular_user_id ni un caso especial para
-- esta tabla -- v_owner y v_group quedarían NULL, y el CHECK de
-- audit_events (owner_user_id IS NOT NULL OR group_id IS NOT NULL)
-- rechazaría el INSERT del log y reventaría cada escritura real acá,
-- mismo incidente ya documentado con card_signatures/card_aliases (0026,
-- 0031). El cambio de label/bucket que importa auditar ya queda registrado
-- en fincheck.manual_charge_concepts (misma transacción, sí tiene su
-- propio trigger con user_id real) -- esta tabla es solo el índice
-- histórico derivado, no una segunda fuente de dato nueva.
GRANT INSERT, SELECT, UPDATE, DELETE ON fincheck.manual_charge_concept_versions TO fincheck_backend;

-- Backfill: una versión abierta por cada concepto ya existente, vigente
-- desde RESUMEN_DESDE (2026-08-01, services/resumen_db.py) -- ningún
-- resumen calculable hoy es anterior a esa fecha, así que no hace falta
-- reconstruir un historial de cambios de label/bucket previos.
INSERT INTO fincheck.manual_charge_concept_versions (concept_id, label, bucket, valid_from, valid_until)
SELECT id, label, bucket, DATE '2026-08-01', NULL
FROM fincheck.manual_charge_concepts
ON CONFLICT DO NOTHING;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0054_manual_charge_concept_versions')
ON CONFLICT (version) DO NOTHING;

COMMIT;
