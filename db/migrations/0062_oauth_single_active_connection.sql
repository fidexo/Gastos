BEGIN;

SET LOCAL lock_timeout = '5s';

-- Conserva como activa la conexión más reciente si ya hubiera duplicados
-- históricos; las demás quedan revocadas antes de imponer el contrato.
WITH ranked AS (
    SELECT id, row_number() OVER (
        PARTITION BY user_id, provider
        ORDER BY updated_at DESC, created_at DESC, id DESC
    ) AS position
    FROM fincheck.oauth_connections
    WHERE status = 'active'
)
UPDATE fincheck.oauth_connections AS connection
SET status = 'revoked', updated_at = now()
FROM ranked
WHERE connection.id = ranked.id AND ranked.position > 1;

CREATE UNIQUE INDEX IF NOT EXISTS oauth_connections_one_active_per_provider_uq
    ON fincheck.oauth_connections (user_id, provider)
    WHERE status = 'active';

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0062_oauth_single_active_connection')
ON CONFLICT (version) DO NOTHING;

COMMIT;
