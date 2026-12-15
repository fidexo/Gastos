BEGIN;

SET LOCAL lock_timeout = '5s';

-- Bug real de la migración 0054 (14-sep-26, encontrado al investigar por
-- qué "garage" de Martin aparecía como fila fantasma en Mis Pagos sin
-- poder editarse/archivarse): el backfill de esa migración
-- ("INSERT ... SELECT id, label, bucket, DATE '2026-08-01', NULL FROM
-- manual_charge_concepts") creó una versión "vigente" (valid_until NULL)
-- para TODO concepto existente en ese momento, sin filtrar por
-- archived_at. Un concepto archivado ANTES de la 0054 (garage: archivado
-- 3-sep-26, la 0054 corrió el 13-sep-26) quedó con una versión abierta que
-- nunca se cierra sola -- services/resumen_db.py no filtra por
-- archived_at (confía en la vigencia de la versión, ver 0054), así que ese
-- concepto sigue sumando a RESUMEN/Mis Pagos pese a estar archivado. El
-- catálogo self-service (manual_charge_concepts_db.py::listar_activos) SÍ
-- filtra archived_at IS NULL, así que ese mismo concepto no aparece ahí --
-- de ahí la fila fantasma sin ✏️/🗑️.
--
-- Mismo criterio que ManualChargeConceptsStore._cerrar_version_vigente
-- (lo que debería haber pasado si el concepto se archivara HOY, con la
-- 0057/0058 ya aplicadas): si la versión abierta nació el mismo período en
-- que se archivó, se borra (ningún mes calculado depende de ella); si
-- nació antes, se cierra desde ese período en adelante -- los meses
-- anteriores al archivado conservan el concepto tal como estaba entonces.
DELETE FROM fincheck.manual_charge_concept_versions v
USING fincheck.manual_charge_concepts c
WHERE v.concept_id = c.id
  AND v.valid_until IS NULL
  AND c.archived_at IS NOT NULL
  AND v.valid_from >= date_trunc('month', c.archived_at)::date;

UPDATE fincheck.manual_charge_concept_versions v
   SET valid_until = date_trunc('month', c.archived_at)::date
  FROM fincheck.manual_charge_concepts c
 WHERE v.concept_id = c.id
   AND v.valid_until IS NULL
   AND c.archived_at IS NOT NULL
   AND v.valid_from < date_trunc('month', c.archived_at)::date;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0058_close_versions_for_already_archived_concepts')
ON CONFLICT (version) DO NOTHING;

COMMIT;
