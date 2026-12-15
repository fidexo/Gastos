BEGIN;

-- Supabase's postgres role is an administrator but not an unrestricted
-- PostgreSQL superuser. Membership allows an administrator in SQL Editor to
-- SET ROLE and verify the exact permissions used by the application.
-- On plain Postgres without a 'postgres' role this is skipped.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'postgres') THEN
        EXECUTE 'GRANT fincheck_backend TO postgres';
    END IF;
END $$;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0003_allow_admin_role_testing')
ON CONFLICT (version) DO NOTHING;

COMMIT;
