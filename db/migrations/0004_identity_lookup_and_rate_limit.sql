BEGIN;

CREATE OR REPLACE FUNCTION fincheck.lookup_user_identity(
    p_google_subject text,
    p_email text
)
RETURNS TABLE (
    id uuid,
    email text,
    display_name text,
    status text,
    is_admin boolean
)
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = fincheck, pg_temp
AS $$
    SELECT u.id, u.email, u.display_name, u.status, u.is_admin
    FROM fincheck.users u
    WHERE u.google_subject = trim(p_google_subject)
      AND u.email_normalized = lower(trim(p_email))
    LIMIT 1
$$;

CREATE OR REPLACE FUNCTION fincheck.activation_attempt_allowed(
    p_google_subject text,
    p_ip_hash text
)
RETURNS boolean
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = fincheck, pg_temp
AS $$
    SELECT
        (
            SELECT count(*) < 5
            FROM fincheck.access_attempts a
            WHERE a.succeeded = false
              AND a.attempted_at >= now() - interval '15 minutes'
              AND a.google_subject = trim(p_google_subject)
        )
        AND
        (
            SELECT count(*) < 20
            FROM fincheck.access_attempts a
            WHERE a.succeeded = false
              AND a.attempted_at >= now() - interval '15 minutes'
              AND a.ip_hash = trim(p_ip_hash)
        )
$$;

REVOKE ALL ON FUNCTION fincheck.lookup_user_identity(text, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION fincheck.activation_attempt_allowed(text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION fincheck.lookup_user_identity(text, text) TO fincheck_backend;
GRANT EXECUTE ON FUNCTION fincheck.activation_attempt_allowed(text, text) TO fincheck_backend;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0004_identity_lookup_and_rate_limit')
ON CONFLICT (version) DO NOTHING;

COMMIT;
