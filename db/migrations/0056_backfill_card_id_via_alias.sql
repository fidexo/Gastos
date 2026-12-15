BEGIN;

SET LOCAL lock_timeout = '5s';

-- Corrige un gap real de la migración 0055 (14-sep-26): el backfill de ahí
-- matcheaba dm.card contra cards.network EN CRUDO (upper(c.network) =
-- upper(dm.card)) -- funcionaba para "VISA" (coincide literal con el
-- network real), pero no para "MASTER" (el network real de la tarjeta es
-- "MC", no "MASTER"). Quedaron 2 transacciones de Martin sin card_id
-- (MERPAGO*MOVISAPPMOVIL $79.111, PAYU*AR*UBER $5.321, ambas 01-oct-26).
-- Esta vez resuelve pasando por fincheck.card_aliases (ya sembrado por
-- 0055 con "master"->MC), igual que resolver_card_alias en Python.
SELECT fincheck.set_request_context('41bfbfa0-6f02-5c97-82b9-39c7f5a1de14'::uuid, true);

UPDATE fincheck.transactions t
SET card_id = c.id
FROM fincheck.detected_movements dm
JOIN fincheck.card_aliases ca
  ON ca.alias_normalized = lower(trim(dm.card)) AND ca.active
JOIN fincheck.cards c
  ON c.user_id = dm.user_id AND c.archived_at IS NULL AND c.network = ca.network
WHERE t.source = 'mails_bna' AND t.card_id IS NULL AND t.deleted_at IS NULL
  AND dm.user_id = t.user_id AND dm.card IS NOT NULL
  AND dm.detail = t.description;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0056_backfill_card_id_via_alias')
ON CONFLICT (version) DO NOTHING;

COMMIT;
