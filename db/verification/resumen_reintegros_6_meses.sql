-- Tanda 2A / Bloque 2: verificacion read-only de Reintegro Dani/Bea.
-- Ejecutar via Supabase MCP execute_sql. No escribe ni cambia contexto/RLS.
-- Ajustar solo desde_mes si se quieren otros seis meses cerrados.
WITH parametros AS (
    SELECT
        date '2026-03-01' AS desde_mes,
        '41bfbfa0-6f02-5c97-82b9-39c7f5a1de14'::uuid AS martin_id,
        'ba08d6d4-088d-51f4-80e7-5fbf885bf5ee'::uuid AS daniela_id,
        'a105373c-0a61-5b61-9bdc-2de655cb6909'::uuid AS bea_id
),
meses AS (
    SELECT generate_series(
        p.desde_mes, p.desde_mes + interval '5 months', interval '1 month'
    )::date AS mes
    FROM parametros p
)
SELECT
    m.mes,
    COALESCE(SUM(s.amount) FILTER (WHERE s.paid_by = p.daniela_id), 0) AS reintegro_dani_pg,
    COALESCE(SUM(s.amount) FILTER (WHERE s.paid_by = p.bea_id), 0) AS reintegro_bea_pg,
    COUNT(s.id) AS partes_activas_incluidas
FROM meses m
CROSS JOIN parametros p
LEFT JOIN fincheck.shared_settlements s
    ON s.occurred_on >= m.mes
   AND s.occurred_on < (m.mes + interval '1 month')::date
   AND s.paid_to = p.martin_id
   AND s.paid_by IN (p.daniela_id, p.bea_id)
   AND s.currency = 'ARS'
   AND s.deleted_at IS NULL
   -- NO excluir source_ref='sw-*' -- verificado ago-21: el 100% de los
   -- pagos historicos de Dani/Bea tienen ese prefijo (import Splitwise),
   -- excluirlos daba reintegro=0 siempre pese a que Sheets muestra montos
   -- reales (ver services/resumen_db.py::_sumar_reintegros_compartidos).
GROUP BY m.mes
ORDER BY m.mes;

-- En Google Sheets MCP leer, con UNFORMATTED_VALUE:
-- spreadsheetId: <SHEET_ID>
-- range: SPLITWISE_MENSUAL!A9:F1000
-- Comparar A=mes, C=Bea pagos, F=Daniela pagos contra las dos sumas PG.
