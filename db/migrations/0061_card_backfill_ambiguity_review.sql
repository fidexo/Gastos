BEGIN;

SET LOCAL lock_timeout = '5s';

-- 0055/0056 resolvieron card_id sólo por user_id + network. Si había más
-- de una tarjeta activa de esa red, PostgreSQL podía elegir cualquiera en
-- UPDATE ... FROM. No se corrige card_id a ciegas: esta tabla deja una cola
-- operativa con la evidencia necesaria para revisar cada caso.
CREATE TABLE IF NOT EXISTS fincheck.card_backfill_ambiguity_review (
    transaction_id uuid PRIMARY KEY
        REFERENCES fincheck.transactions(id) ON DELETE CASCADE,
    user_id uuid NOT NULL
        REFERENCES fincheck.users(id),
    selected_card_id uuid NOT NULL
        REFERENCES fincheck.cards(id),
    source_backfills text[] NOT NULL,
    detected_movement_ids jsonb NOT NULL,
    candidate_card_ids jsonb NOT NULL,
    reason text NOT NULL CHECK (reason = 'multiple_active_cards_for_network'),
    created_at timestamptz NOT NULL DEFAULT now(),
    resolved_at timestamptz,
    resolved_card_id uuid REFERENCES fincheck.cards(id),
    resolution_note text
);

CREATE INDEX IF NOT EXISTS card_backfill_ambiguity_review_unresolved_idx
    ON fincheck.card_backfill_ambiguity_review (user_id, created_at)
    WHERE resolved_at IS NULL;

-- Cola manual sin caller productivo; el backend no debe modificarla.
REVOKE ALL ON fincheck.card_backfill_ambiguity_review FROM fincheck_backend;

-- Los dos backfills fueron específicos de este usuario y las tablas fuente
-- fuerzan RLS. applied_at permite reconstruir la ventana de actividad real:
-- una tarjeta era candidata si ya existía y aún no estaba archivada cuando
-- corrió cada migración.
SELECT fincheck.set_request_context(
    '41bfbfa0-6f02-5c97-82b9-39c7f5a1de14'::uuid,
    true
);

WITH migration_times AS (
    SELECT
        migration.version,
        migration.applied_at,
        (
            SELECT max(previous.applied_at)
            FROM fincheck.schema_migrations previous
            WHERE previous.applied_at < migration.applied_at
        ) AS window_start
    FROM fincheck.schema_migrations migration
    WHERE migration.version IN (
        '0055_card_aliases_sinonimos_y_backfill',
        '0056_backfill_card_id_via_alias'
    )
),
backfill_updates AS (
    SELECT
        (audit.after_data ->> 'id')::uuid AS transaction_id,
        (audit.after_data ->> 'user_id')::uuid AS user_id,
        (audit.after_data ->> 'card_id')::uuid AS selected_card_id,
        audit.after_data ->> 'description' AS description,
        migration.version AS source_backfill,
        migration.applied_at
    FROM fincheck.audit_events audit
    JOIN migration_times migration
      ON audit.occurred_at > COALESCE(migration.window_start, '-infinity'::timestamptz)
     AND audit.occurred_at <= migration.applied_at
    WHERE audit.entity_type = 'transactions'
      AND audit.action = 'update'
      AND audit.before_data ->> 'card_id' IS NULL
      AND audit.after_data ->> 'card_id' IS NOT NULL
      AND audit.after_data ->> 'source' = 'mails_bna'
      AND audit.after_data ->> 'deleted_at' IS NULL
),
target_networks AS (
    SELECT DISTINCT
        backfill_update.transaction_id,
        backfill_update.user_id,
        backfill_update.selected_card_id,
        dm.id AS detected_movement_id,
        upper(dm.card) AS network,
        backfill_update.source_backfill,
        backfill_update.applied_at
    FROM backfill_updates backfill_update
    JOIN fincheck.detected_movements dm
      ON dm.user_id = backfill_update.user_id
     AND dm.detail = backfill_update.description
     AND dm.card IS NOT NULL
    JOIN fincheck.cards selected
      ON selected.id = backfill_update.selected_card_id
     AND selected.user_id = backfill_update.user_id
     AND upper(selected.network) = upper(dm.card)
    WHERE backfill_update.source_backfill = '0055_card_aliases_sinonimos_y_backfill'

    UNION ALL

    SELECT DISTINCT
        backfill_update.transaction_id,
        backfill_update.user_id,
        backfill_update.selected_card_id,
        dm.id,
        ca.network,
        backfill_update.source_backfill,
        backfill_update.applied_at
    FROM backfill_updates backfill_update
    JOIN fincheck.detected_movements dm
      ON dm.user_id = backfill_update.user_id
     AND dm.detail = backfill_update.description
     AND dm.card IS NOT NULL
    JOIN fincheck.card_aliases ca
      ON ca.alias_normalized = lower(trim(dm.card))
     AND ca.active
    JOIN fincheck.cards selected
      ON selected.id = backfill_update.selected_card_id
     AND selected.user_id = backfill_update.user_id
     AND selected.network = ca.network
    WHERE backfill_update.source_backfill = '0056_backfill_card_id_via_alias'
),
candidates AS (
    SELECT DISTINCT
        target.transaction_id,
        target.user_id,
        target.selected_card_id,
        target.detected_movement_id,
        target.source_backfill,
        card.id AS candidate_card_id
    FROM target_networks target
    JOIN fincheck.cards card
      ON card.user_id = target.user_id
     AND upper(card.network) = upper(target.network)
     AND card.created_at <= target.applied_at
     AND (card.archived_at IS NULL OR card.archived_at > target.applied_at)
),
ambiguous AS (
    SELECT
        transaction_id,
        user_id,
        selected_card_id,
        array_agg(DISTINCT source_backfill ORDER BY source_backfill)
            AS source_backfills,
        jsonb_agg(DISTINCT detected_movement_id) AS detected_movement_ids,
        jsonb_agg(DISTINCT candidate_card_id) AS candidate_card_ids
    FROM candidates
    GROUP BY transaction_id, user_id, selected_card_id
    HAVING count(DISTINCT candidate_card_id) > 1
)
INSERT INTO fincheck.card_backfill_ambiguity_review (
    transaction_id,
    user_id,
    selected_card_id,
    source_backfills,
    detected_movement_ids,
    candidate_card_ids,
    reason
)
SELECT
    transaction_id,
    user_id,
    selected_card_id,
    source_backfills,
    detected_movement_ids,
    candidate_card_ids,
    'multiple_active_cards_for_network'
FROM ambiguous
ON CONFLICT (transaction_id) DO UPDATE SET
    selected_card_id = EXCLUDED.selected_card_id,
    source_backfills = EXCLUDED.source_backfills,
    detected_movement_ids = EXCLUDED.detected_movement_ids,
    candidate_card_ids = EXCLUDED.candidate_card_ids,
    reason = EXCLUDED.reason;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0061_card_backfill_ambiguity_review')
ON CONFLICT (version) DO NOTHING;

COMMIT;
