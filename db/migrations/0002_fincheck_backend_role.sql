BEGIN;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'fincheck_backend') THEN
        CREATE ROLE fincheck_backend
            NOLOGIN
            NOSUPERUSER
            NOCREATEDB
            NOCREATEROLE
            NOINHERIT
            NOBYPASSRLS;
    END IF;
END $$;

GRANT USAGE ON SCHEMA fincheck TO fincheck_backend;

GRANT SELECT ON fincheck.schema_migrations TO fincheck_backend;
GRANT SELECT, UPDATE ON fincheck.users TO fincheck_backend;
GRANT SELECT ON fincheck.access_attempts TO fincheck_backend;
GRANT SELECT ON fincheck.audit_events TO fincheck_backend;

GRANT SELECT, INSERT, UPDATE, DELETE ON
    fincheck.user_profiles,
    fincheck.onboarding_steps,
    fincheck.categories,
    fincheck.merchant_category_rules,
    fincheck.accounts,
    fincheck.cards,
    fincheck.card_statements,
    fincheck.transactions,
    fincheck.transaction_installments,
    fincheck.recurrence_rules,
    fincheck.projection_overrides,
    fincheck.oauth_connections,
    fincheck.external_events,
    fincheck.external_event_links,
    fincheck.dedup_candidates,
    fincheck.groups,
    fincheck.group_members,
    fincheck.shared_expenses,
    fincheck.shared_expense_participants,
    fincheck.shared_settlements,
    fincheck.notifications
TO fincheck_backend;

REVOKE ALL ON FUNCTION fincheck.current_user_id() FROM PUBLIC;
REVOKE ALL ON FUNCTION fincheck.current_is_admin() FROM PUBLIC;
REVOKE ALL ON FUNCTION fincheck.set_request_context(uuid, boolean) FROM PUBLIC;
REVOKE ALL ON FUNCTION fincheck.activate_user(text, text, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION fincheck.record_access_attempt(text, text, text, boolean) FROM PUBLIC;
REVOKE ALL ON FUNCTION fincheck.is_group_member(uuid) FROM PUBLIC;

GRANT EXECUTE ON FUNCTION fincheck.current_user_id() TO fincheck_backend;
GRANT EXECUTE ON FUNCTION fincheck.current_is_admin() TO fincheck_backend;
GRANT EXECUTE ON FUNCTION fincheck.set_request_context(uuid, boolean) TO fincheck_backend;
GRANT EXECUTE ON FUNCTION fincheck.activate_user(text, text, text) TO fincheck_backend;
GRANT EXECUTE ON FUNCTION fincheck.record_access_attempt(text, text, text, boolean) TO fincheck_backend;
GRANT EXECUTE ON FUNCTION fincheck.is_group_member(uuid) TO fincheck_backend;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0002_fincheck_backend_role')
ON CONFLICT (version) DO NOTHING;

COMMIT;
