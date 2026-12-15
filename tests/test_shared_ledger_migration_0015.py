from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "db" / "migrations" / "0015_shared_ledger_settlement_atomicity.sql"


def _sql() -> str:
    return MIGRATION.read_text(encoding="utf-8")


def test_migration_is_transactional_and_versioned():
    sql = _sql()
    assert sql.lstrip().startswith("BEGIN;")
    assert sql.rstrip().endswith("COMMIT;")
    assert "0015_shared_ledger_settlement_atomicity" in sql


def test_settlements_gain_real_period_and_request_idempotency():
    sql = _sql()
    assert "ADD COLUMN IF NOT EXISTS period text" in sql
    assert "ADD COLUMN IF NOT EXISTS idempotency_key text" in sql
    assert "ADD COLUMN IF NOT EXISTS idempotency_part integer" in sql
    assert "shared_settlements_group_idempotency_part_uq" in sql
    assert "WHERE idempotency_key IS NOT NULL" in sql


def test_only_one_active_closure_exists_for_a_symmetric_pair():
    sql = _sql()
    assert "shared_period_closures_active_pair_period_currency_uq" in sql
    assert "LEAST(closed_by, counterpart_user_id)" in sql
    assert "GREATEST(closed_by, counterpart_user_id)" in sql
    assert "WHERE reverted_at IS NULL" in sql
