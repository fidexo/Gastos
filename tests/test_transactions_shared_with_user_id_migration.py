from pathlib import Path



MIGRATION = (
    Path(__file__).parents[1]
    / "db"
    / "migrations"
    / "0047_transactions_shared_with_user_id.sql"
)


def test_migration_es_transaccional_aditiva_y_versionada():
    sql = MIGRATION.read_text(encoding="utf-8")

    assert sql.startswith("BEGIN;")
    assert sql.rstrip().endswith("COMMIT;")
    assert "ADD COLUMN IF NOT EXISTS shared_with_user_id uuid" in sql
    assert "FOREIGN KEY (shared_with_user_id) REFERENCES fincheck.users(id)" in sql
    assert "VALIDATE CONSTRAINT transactions_shared_with_user_id_fkey" in sql
    assert "CREATE INDEX IF NOT EXISTS transactions_shared_with_user_id_idx" in sql
    assert "0047_transactions_shared_with_user_id" in sql
    assert "DROP COLUMN" not in sql


def test_backfill_solo_acepta_uuid_existente_o_nombre_activo_unico():
    sql = MIGRATION.read_text(encoding="utf-8")

    assert "THEN trim(t.shared_with)::uuid" in sql
    assert "ELSE NULL" in sql
    assert "WHERE status = 'active'" in sql
    assert "lower(trim(display_name))" in sql
    assert "HAVING count(DISTINCT id) = 1" in sql
    assert "shared_with_user_id IS NULL" in sql
    assert "no resueltas (conservadas)" in sql


def test_indice_unico_de_lumps_usa_la_fk_nueva():
    sql = MIGRATION.read_text(encoding="utf-8")

    assert "transactions_active_additional_lump_user_uq" in sql
    assert "shared_with_user_id" in sql
    assert "source IN ('gastos_tc', 'sheets_gastos_tc')" in sql
    assert "external_ref LIKE 'lump-%'" in sql
    assert "deleted_at IS NULL" in sql

