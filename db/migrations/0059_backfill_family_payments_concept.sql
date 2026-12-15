BEGIN;

SET LOCAL lock_timeout = '5s';

-- Fix de identidad de concepto en Mis Pagos (15-sep-26, auditoría cruzada +
-- pedido explícito de Martin: "fixear también para atrás, así no perdemos
-- nada en el camino"). Hasta este cambio, fincheck.family_payments.concepto
-- (para tipo='pago_propio') guardaba el LABEL visible del concepto en el
-- momento del pago (ej. "Depto"), no su identidad estable. Eso rompía en
-- dos casos reales: (a) dos conceptos activos del mismo usuario que
-- terminan con el mismo label (nada lo impedía) colapsaban en una sola
-- entrada de fijos_por_concepto y sus pagos se mezclaban; (b) el código
-- nuevo (services/resumen_db.py, services/mis_pagos.py) matchea por
-- manual_charge_concepts.concept (el slug estable, nunca lo toca
-- renombrar()), no por label.
--
-- Esta migración traduce family_payments.concepto de label histórico a
-- concept para las filas que se puedan resolver sin adivinar. Lo que no se
-- pueda resolver con evidencia suficiente queda con el label viejo (no
-- matchea nada nuevo, así que ese pago simplemente vuelve a aparecer como
-- pendiente hasta resolverse) y una fila en la tabla de revisión de abajo
-- -- ningún pago se borra ni se reasigna a ciegas.
CREATE TABLE IF NOT EXISTS fincheck.family_payment_concept_backfill_review (
    payment_id uuid PRIMARY KEY
        REFERENCES fincheck.family_payments(id) ON DELETE CASCADE,
    user_id uuid NOT NULL
        REFERENCES fincheck.users(id),
    legacy_label text NOT NULL,
    payment_period text NOT NULL,
    occurred_on date NOT NULL,
    reason text NOT NULL CHECK (
        reason IN (
            'invalid_period',
            'no_historical_label_match',
            'ambiguous_nearest_version',
            'reserved_card_label_collision'
        )
    ),
    candidate_concepts jsonb NOT NULL DEFAULT '[]'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    resolved_at timestamptz,
    resolved_concept text
);

CREATE INDEX IF NOT EXISTS family_payment_concept_backfill_review_unresolved_idx
    ON fincheck.family_payment_concept_backfill_review (user_id, payment_period)
    WHERE resolved_at IS NULL;

-- Sin caller productivo: es una cola operativa para revisar/corregir a
-- mano (Martin o quien migre), no algo que el backend lea o escriba.
REVOKE ALL ON fincheck.family_payment_concept_backfill_review
    FROM fincheck_backend;

-- Universo legacy a traducir: pagos propios con concepto todavía sin
-- resolver a un concept real del usuario. target_month traduce el period
-- texto ("sep-26", formato mmm-aa que la app siempre escribe acá -- nunca
-- pasó por Sheets/gspread, así que no hace falta el caso "sept" de 4
-- letras que sí existe en finance.utils.parse_fecha) al primer día del mes,
-- mismo ancla que usa el código (occurred_on = periodo) para resolver qué
-- versión de un concepto regía.
CREATE TEMP TABLE _fp_legacy ON COMMIT DROP AS
SELECT
    fp.id AS payment_id,
    fp.user_id,
    fp.concepto AS legacy_label,
    fp.period AS payment_period,
    fp.occurred_on,
    fp.concepto IN ('Visa', 'Master', 'MP', 'Amex')
        AS reserved_card_label,
    CASE
        WHEN lower(fp.period) ~
             '^(ene|feb|mar|abr|may|jun|jul|ago|sep|oct|nov|dic)-[0-9]{2}$'
        THEN make_date(
            2000 + split_part(lower(fp.period), '-', 2)::integer,
            CASE split_part(lower(fp.period), '-', 1)
                WHEN 'ene' THEN 1
                WHEN 'feb' THEN 2
                WHEN 'mar' THEN 3
                WHEN 'abr' THEN 4
                WHEN 'may' THEN 5
                WHEN 'jun' THEN 6
                WHEN 'jul' THEN 7
                WHEN 'ago' THEN 8
                WHEN 'sep' THEN 9
                WHEN 'oct' THEN 10
                WHEN 'nov' THEN 11
                WHEN 'dic' THEN 12
            END,
            1
        )
        ELSE NULL
    END AS target_month
FROM fincheck.family_payments fp
WHERE fp.tipo = 'pago_propio'
  AND fp.concepto IS NOT NULL
  -- Incluye filas soft-deleted (deleted_at IS NOT NULL): si algún día se
  -- restauran, también tienen que tener ya la identidad nueva.
  AND NOT EXISTS (
      SELECT 1
      FROM fincheck.manual_charge_concepts existing_concept
      WHERE existing_concept.user_id = fp.user_id
        AND existing_concept.concept = fp.concepto
  );

-- Candidatos: versiones históricas del mismo usuario cuyo label coincide
-- EXACTO con el valor legacy guardado. Sin normalizar ni fuzzy matching a
-- propósito -- una diferencia de texto real queda para revisión manual, no
-- se adivina.
CREATE TEMP TABLE _fp_candidates ON COMMIT DROP AS
SELECT
    legacy.payment_id,
    concept_row.concept,
    version_row.id AS version_id,
    version_row.label,
    version_row.valid_from,
    version_row.valid_until,
    CASE
        WHEN legacy.target_month IS NULL THEN NULL
        WHEN legacy.target_month >= version_row.valid_from
         AND (
             version_row.valid_until IS NULL
             OR legacy.target_month < version_row.valid_until
         )
        THEN 0
        WHEN legacy.target_month < version_row.valid_from
        THEN version_row.valid_from - legacy.target_month
        ELSE legacy.target_month - version_row.valid_until + 1
    END AS distance_days
FROM _fp_legacy legacy
JOIN fincheck.manual_charge_concepts concept_row
  ON concept_row.user_id = legacy.user_id
JOIN fincheck.manual_charge_concept_versions version_row
  ON version_row.concept_id = concept_row.id
 AND version_row.bucket = 'fijo'
 AND version_row.label = legacy.legacy_label;

-- Actualiza SOLO si: (1) el período es válido, (2) no es un identificador
-- reservado de tarjeta (Visa/Master/MP/Amex -- un concepto manual llamado
-- igual que una tarjeta es ambiguo, se manda a revisión), (3) hay un único
-- concepto a la menor distancia de vigencia. Distancia 0 = la versión
-- regía en ese período exacto (caso normal). Distancia > 0 resuelve un
-- label reusado en momentos distintos por el MISMO concepto (rename ida y
-- vuelta), nunca por dos concepto_id distintos empatados.
WITH candidate_minimum AS (
    SELECT
        payment_id,
        min(distance_days) AS minimum_distance
    FROM _fp_candidates
    WHERE distance_days IS NOT NULL
    GROUP BY payment_id
),
nearest AS (
    SELECT
        candidate.payment_id,
        candidate.concept
    FROM _fp_candidates candidate
    JOIN candidate_minimum minimum
      ON minimum.payment_id = candidate.payment_id
     AND minimum.minimum_distance = candidate.distance_days
),
unique_nearest AS (
    SELECT
        payment_id,
        min(concept) AS concept
    FROM nearest
    GROUP BY payment_id
    HAVING count(*) = 1
),
safe_updates AS (
    SELECT
        unique_nearest.payment_id,
        unique_nearest.concept
    FROM unique_nearest
    JOIN _fp_legacy legacy
      ON legacy.payment_id = unique_nearest.payment_id
    WHERE legacy.target_month IS NOT NULL
      AND NOT legacy.reserved_card_label
)
UPDATE fincheck.family_payments payment
   SET concepto = safe_updates.concept,
       updated_at = now()
  FROM safe_updates
 WHERE payment.id = safe_updates.payment_id;

-- Todo lo que sigue con el label viejo (no se pudo resolver, o se excluyó
-- a propósito) se registra para revisión manual.
WITH remaining AS (
    SELECT legacy.*
    FROM _fp_legacy legacy
    JOIN fincheck.family_payments payment
      ON payment.id = legacy.payment_id
    WHERE payment.concepto = legacy.legacy_label
      AND (
          NOT legacy.reserved_card_label
          OR EXISTS (
              SELECT 1
              FROM _fp_candidates candidate
              WHERE candidate.payment_id = legacy.payment_id
          )
      )
),
candidate_summary AS (
    SELECT
        candidate.payment_id,
        count(*) AS candidate_count,
        count(*) FILTER (
            WHERE candidate.distance_days = minimum.minimum_distance
        ) AS nearest_count,
        jsonb_agg(
            jsonb_build_object(
                'concept', candidate.concept,
                'version_id', candidate.version_id,
                'label', candidate.label,
                'valid_from', candidate.valid_from,
                'valid_until', candidate.valid_until,
                'distance_days', candidate.distance_days
            )
            ORDER BY
                candidate.distance_days NULLS LAST,
                candidate.valid_from,
                candidate.concept
        ) AS candidates
    FROM _fp_candidates candidate
    LEFT JOIN (
        SELECT
            payment_id,
            min(distance_days) AS minimum_distance
        FROM _fp_candidates
        WHERE distance_days IS NOT NULL
        GROUP BY payment_id
    ) minimum
      ON minimum.payment_id = candidate.payment_id
    GROUP BY candidate.payment_id
)
INSERT INTO fincheck.family_payment_concept_backfill_review (
    payment_id,
    user_id,
    legacy_label,
    payment_period,
    occurred_on,
    reason,
    candidate_concepts
)
SELECT
    remaining.payment_id,
    remaining.user_id,
    remaining.legacy_label,
    remaining.payment_period,
    remaining.occurred_on,
    CASE
        WHEN remaining.reserved_card_label
         AND COALESCE(summary.candidate_count, 0) > 0
            THEN 'reserved_card_label_collision'
        WHEN remaining.target_month IS NULL
            THEN 'invalid_period'
        WHEN COALESCE(summary.candidate_count, 0) = 0
            THEN 'no_historical_label_match'
        ELSE 'ambiguous_nearest_version'
    END,
    COALESCE(summary.candidates, '[]'::jsonb)
FROM remaining
LEFT JOIN candidate_summary summary
  ON summary.payment_id = remaining.payment_id
ON CONFLICT (payment_id) DO UPDATE SET
    user_id = EXCLUDED.user_id,
    legacy_label = EXCLUDED.legacy_label,
    payment_period = EXCLUDED.payment_period,
    occurred_on = EXCLUDED.occurred_on,
    reason = EXCLUDED.reason,
    candidate_concepts = EXCLUDED.candidate_concepts,
    resolved_at = NULL,
    resolved_concept = NULL;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0059_backfill_family_payments_concept')
ON CONFLICT (version) DO NOTHING;

COMMIT;
