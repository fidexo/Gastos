BEGIN;

DO $$
DECLARE
    v_role record;
BEGIN
    SELECT * INTO v_role FROM pg_roles WHERE rolname = 'fincheck_app';
    IF NOT FOUND THEN
        RAISE EXCEPTION 'fincheck_app must be created as a LOGIN role before migration 0005';
    END IF;
    IF NOT v_role.rolcanlogin
       OR v_role.rolsuper
       OR v_role.rolcreatedb
       OR v_role.rolcreaterole
       OR v_role.rolreplication
       OR v_role.rolbypassrls THEN
        RAISE EXCEPTION 'fincheck_app has unsafe role attributes';
    END IF;
END $$;

ALTER ROLE fincheck_app
    INHERIT
    CONNECTION LIMIT 5;

GRANT fincheck_backend TO fincheck_app;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0005_fincheck_app_membership')
ON CONFLICT (version) DO NOTHING;

COMMIT;
