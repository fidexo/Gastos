BEGIN;

SET LOCAL lock_timeout = '5s';

-- fincheck.schema_migrations tiene RLS activado desde 0006 (hardening
-- general) pero nunca tuvo ninguna policy -- sin policy, RLS bloquea
-- TODA lectura sin importar el GRANT de tabla (0002 ya da SELECT a
-- fincheck_backend, pero eso no alcanza con RLS encendido y 0 policies).
-- Encontrado 3-sep-26 al armar scripts/verificar_migraciones_aplicadas.py
-- (deploy.ps1): el chequeo reportaba TODAS las migraciones como
-- "sin aplicar" -- incluida esta misma, ya aplicada -- porque la query
-- SELECT version FROM schema_migrations devolvía 0 filas siempre.
--
-- Contenido no sensible (nombre de archivo + timestamp de cada
-- migración, nada de datos de usuario) y sin sesión de usuario detrás
-- de una conexión de infraestructura (scripts de deploy/CI, no login de
-- la app) -- a diferencia de otras tablas con policy admin-only
-- (access_attempts_admin_read), acá no hay ningún fincheck.current_user_id()
-- disponible para exigir. Lectura abierta, sin condición.
CREATE POLICY schema_migrations_read ON fincheck.schema_migrations
    FOR SELECT USING (true);

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0045_schema_migrations_read_policy')
ON CONFLICT (version) DO NOTHING;

COMMIT;
