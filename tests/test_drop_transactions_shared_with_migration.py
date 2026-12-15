from pathlib import Path


MIGRATION = (
    Path(__file__).parents[1]
    / "db"
    / "migrations"
    / "0048_drop_transactions_shared_with.sql"
)


def test_migration_es_transaccional_segura_y_versionada():
    sql = MIGRATION.read_text(encoding="utf-8")

    assert sql.startswith("BEGIN;")
    assert sql.rstrip().endswith("COMMIT;")
    assert "SET LOCAL lock_timeout = '5s'" in sql
    assert "shared_with_user_id IS NULL" in sql
    assert "IF v_no_resueltas <> 0" in sql
    assert "RAISE EXCEPTION" in sql
    assert "DROP INDEX IF EXISTS fincheck.transactions_active_additional_lump_uq" in sql
    assert "DROP COLUMN IF EXISTS shared_with" in sql
    assert "0048_drop_transactions_shared_with" in sql


def test_migration_backfill_solo_etiquetas_confirmadas_con_uuid_literal():
    sql = MIGRATION.read_text(encoding="utf-8")

    assert "SET shared_with_user_id = CASE lower(trim(shared_with))" in sql
    assert (
        "WHEN 'dani' THEN "
        "'ba08d6d4-088d-51f4-80e7-5fbf885bf5ee'::uuid"
    ) in sql
    assert (
        "WHEN 'daniela' THEN "
        "'ba08d6d4-088d-51f4-80e7-5fbf885bf5ee'::uuid"
    ) in sql
    assert (
        "WHEN 'martin' THEN "
        "'41bfbfa0-6f02-5c97-82b9-39c7f5a1de14'::uuid"
    ) in sql
    assert (
        "WHEN 'papá' THEN "
        "'2b4bae40-0888-5685-bbd7-0d56454d2e2e'::uuid"
    ) in sql
    assert (
        "WHEN 'papa' THEN "
        "'2b4bae40-0888-5685-bbd7-0d56454d2e2e'::uuid"
    ) in sql
    assert (
        "WHEN 'bea' THEN "
        "'a105373c-0a61-5b61-9bdc-2de655cb6909'::uuid"
    ) in sql
    assert (
        "WHEN 'patricia' THEN "
        "'87294f5f-e34a-5db2-acda-8811db388605'::uuid"
    ) in sql
    assert "AND lower(trim(shared_with)) IN (" in sql


def test_migration_excluye_texto_vacio_del_guard():
    sql = MIGRATION.read_text(encoding="utf-8")

    assert "AND trim(COALESCE(shared_with, '')) <> ''" in sql
    assert "WHERE shared_with IS NOT NULL\n" not in sql


def test_migration_no_retira_el_contrato_uuid_vigente():
    sql = MIGRATION.read_text(encoding="utf-8")

    assert "DROP COLUMN IF EXISTS shared_with_user_id" not in sql
    assert "transactions_active_additional_lump_user_uq" not in sql
    assert "transactions_shared_with_user_id_fkey" not in sql
