BEGIN;

-- La tabla de versiones no es accesible por los roles públicos, pero RLS
-- agrega defensa en profundidad y evita que una exposición futura la publique.
ALTER TABLE fincheck.schema_migrations ENABLE ROW LEVEL SECURITY;

-- Estas funciones sólo usan built-ins de pg_catalog. Fijar el search_path evita
-- que un objeto homónimo creado en otro esquema altere su resolución.
ALTER FUNCTION fincheck.current_user_id()
    SET search_path = pg_catalog, pg_temp;
ALTER FUNCTION fincheck.current_is_admin()
    SET search_path = pg_catalog, pg_temp;
ALTER FUNCTION fincheck.set_request_context(uuid, boolean)
    SET search_path = pg_catalog, pg_temp;
ALTER FUNCTION fincheck.prevent_audit_mutation()
    SET search_path = pg_catalog, pg_temp;

-- Las funciones de trigger no necesitan ejecución directa para funcionar.
REVOKE ALL ON FUNCTION fincheck.audit_row_change() FROM PUBLIC;
REVOKE ALL ON FUNCTION fincheck.prevent_audit_mutation() FROM PUBLIC;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0006_database_hardening')
ON CONFLICT (version) DO NOTHING;

COMMIT;
