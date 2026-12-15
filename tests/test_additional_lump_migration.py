from pathlib import Path


MIGRATION = (
    Path(__file__).parents[1]
    / "db"
    / "migrations"
    / "0036_unique_active_additional_lumps.sql"
)


def test_migration_is_transactional_partial_and_versioned():
    sql = MIGRATION.read_text(encoding="utf-8")

    assert sql.startswith("BEGIN;")
    assert sql.rstrip().endswith("COMMIT;")
    assert "CREATE UNIQUE INDEX IF NOT EXISTS transactions_active_additional_lump_uq" in sql
    assert "date_trunc('month', occurred_on::timestamp)::date" in sql
    assert "upper(split_part(external_ref, '-', 2))" in sql
    assert "shared_with" in sql
    assert "source IN ('gastos_tc', 'sheets_gastos_tc')" in sql
    assert "external_ref LIKE 'lump-%'" in sql
    assert "shared_with IS NOT NULL" in sql
    assert "deleted_at IS NULL" in sql
    assert "0036_unique_active_additional_lumps" in sql
