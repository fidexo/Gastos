BEGIN;

SET LOCAL lock_timeout = '5s';

-- B1 de la auditoría de arquitectura (8-sep-26, desligar Sheets): dedup
-- durable de los watchers MP/Gmail de usuarios secundarios, reemplaza la
-- hoja "_VISTOS_WEBAPP" (ago-14, services/sheets.py). Checkpoint técnico
-- interno del watcher, no dato de usuario -- mismo criterio que
-- access_attempts/economic_indicators (0040): sin trigger de auditoría.
CREATE TABLE IF NOT EXISTS fincheck.watcher_seen_items (
    user_id uuid NOT NULL REFERENCES fincheck.users(id) ON DELETE CASCADE,
    service text NOT NULL,
    external_id text NOT NULL,
    seen_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, service, external_id)
);

ALTER TABLE fincheck.watcher_seen_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE fincheck.watcher_seen_items FORCE ROW LEVEL SECURITY;

CREATE POLICY owner_all ON fincheck.watcher_seen_items
    FOR ALL USING (user_id = fincheck.current_user_id());

GRANT INSERT, SELECT, DELETE ON fincheck.watcher_seen_items TO fincheck_backend;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0050_watcher_seen_items')
ON CONFLICT (version) DO NOTHING;

COMMIT;
