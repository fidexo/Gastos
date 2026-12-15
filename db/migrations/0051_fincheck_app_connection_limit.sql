BEGIN;

-- fincheck_app quedo con CONNECTION LIMIT 5 desde 0005 (hardening inicial
-- del rol) -- correcto como techo de seguridad en ese momento, pero
-- insuficiente hoy: produccion (Cloud Run), el scheduler de watchers
-- MP/Gmail (corre cada 1-2 min) y cualquier trabajo de desarrollo/test
-- local comparten ese mismo limite. Confirmado por logs (9-sep-26): "too
-- many connections for role fincheck_app" viene pasando de forma
-- intermitente desde al menos el 21-ago, incluyendo 500 reales en
-- /api/movimientos-pendientes/{id}/aceptar. Sigue siendo un techo propio
-- de la app (no un limite de plan/facturacion de Supabase) -- 20 da
-- margen real sin acercarse a la capacidad real del pooler.
ALTER ROLE fincheck_app
    CONNECTION LIMIT 20;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0051_fincheck_app_connection_limit')
ON CONFLICT (version) DO NOTHING;

COMMIT;
