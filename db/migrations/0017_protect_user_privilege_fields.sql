BEGIN;

CREATE OR REPLACE FUNCTION fincheck.protect_user_privilege_fields()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    IF NOT fincheck.current_is_admin() THEN
        NEW.is_admin := OLD.is_admin;
        NEW.status := OLD.status;
    END IF;

    RETURN NEW;
END;
$$;

REVOKE ALL ON FUNCTION fincheck.protect_user_privilege_fields() FROM PUBLIC;

DROP TRIGGER IF EXISTS protect_user_privilege_fields ON fincheck.users;
CREATE TRIGGER protect_user_privilege_fields
    BEFORE UPDATE OF is_admin, status ON fincheck.users
    FOR EACH ROW EXECUTE FUNCTION fincheck.protect_user_privilege_fields();

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0017_protect_user_privilege_fields')
ON CONFLICT (version) DO NOTHING;

COMMIT;
