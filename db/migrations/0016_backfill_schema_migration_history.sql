BEGIN;

INSERT INTO fincheck.schema_migrations(version)
VALUES
    ('0012_family_payments'),
    ('0013_manual_charges'),
    ('0014_users_group_co_member_read')
ON CONFLICT (version) DO NOTHING;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0016_backfill_schema_migration_history')
ON CONFLICT (version) DO NOTHING;

COMMIT;
