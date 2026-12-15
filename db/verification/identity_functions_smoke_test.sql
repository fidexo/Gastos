BEGIN;
SET LOCAL ROLE fincheck_backend;

DO $$
DECLARE
    v_allowed boolean;
    v_count integer;
BEGIN
    SELECT fincheck.activation_attempt_allowed(
        'verification-subject', 'verification-ip-hash'
    ) INTO v_allowed;
    IF v_allowed IS NOT TRUE THEN
        RAISE EXCEPTION 'fresh identity should be allowed to attempt activation';
    END IF;

    SELECT count(*) INTO v_count
    FROM fincheck.lookup_user_identity(
        'verification-subject', 'nobody@example.test'
    );
    IF v_count <> 0 THEN
        RAISE EXCEPTION 'identity lookup returned an unexpected user';
    END IF;
END $$;

RESET ROLE;
ROLLBACK;

BEGIN;
SET LOCAL ROLE fincheck_backend;

DO $$
DECLARE
    v_user_id uuid;
    v_profile_count integer;
    v_step_count integer;
    v_visible_categories integer;
BEGIN
    SELECT fincheck.activate_user(
        'verification-onboarding-subject', 'verification-onboarding@example.test', 'Test Onboarding'
    ) INTO v_user_id;

    -- La app real llama esto por request antes de leer datos propios (ver
    -- db/README.md); sin esto la RLS oculta hasta las filas recien creadas.
    PERFORM fincheck.set_request_context(v_user_id, false);

    SELECT count(*) INTO v_profile_count
    FROM fincheck.user_profiles WHERE user_id = v_user_id;
    IF v_profile_count <> 1 THEN
        RAISE EXCEPTION 'activate_user should create exactly one profile row, got %', v_profile_count;
    END IF;

    SELECT count(*) INTO v_step_count
    FROM fincheck.onboarding_steps WHERE user_id = v_user_id AND status = 'pending';
    IF v_step_count <> 9 THEN
        RAISE EXCEPTION 'activate_user should seed 9 pending onboarding steps, got %', v_step_count;
    END IF;

    SELECT count(*) INTO v_visible_categories
    FROM fincheck.categories WHERE is_base = true OR user_id = v_user_id;
    IF v_visible_categories <> 18 THEN
        RAISE EXCEPTION 'expected 18 base categories visible to a fresh user, got %', v_visible_categories;
    END IF;
END $$;

RESET ROLE;
ROLLBACK;

WITH checks AS (
    SELECT
        'migration_version' AS check_name,
        EXISTS (
            SELECT 1 FROM fincheck.schema_migrations
            WHERE version = '0004_identity_lookup_and_rate_limit'
        ) AS ok
    UNION ALL
    SELECT
        'base_categories_seeded',
        (SELECT count(*) FROM fincheck.categories WHERE is_base = true) = 18
    UNION ALL
    SELECT
        'backend_execute_grants',
        count(*) = 2
    FROM information_schema.routine_privileges
    WHERE specific_schema = 'fincheck'
      AND routine_name IN ('lookup_user_identity', 'activation_attempt_allowed')
      AND grantee = 'fincheck_backend'
      AND privilege_type = 'EXECUTE'
    UNION ALL
    SELECT
        'functions_not_public',
        count(*) = 0
    FROM information_schema.routine_privileges
    WHERE specific_schema = 'fincheck'
      AND routine_name IN ('lookup_user_identity', 'activation_attempt_allowed')
      AND grantee = 'PUBLIC'
      AND privilege_type = 'EXECUTE'
)
SELECT check_name, CASE WHEN ok THEN 'OK' ELSE 'REVIEW' END AS status
FROM checks
ORDER BY check_name;
