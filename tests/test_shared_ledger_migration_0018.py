from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "db" / "migrations" / "0018_shared_recurrence_materialization.sql"


def test_migracion_agrega_datos_de_plantilla_e_idempotencia_de_ocurrencia():
    sql = MIGRATION.read_text(encoding="utf-8")
    assert "ADD COLUMN IF NOT EXISTS amount numeric(18,2)" in sql
    assert "ADD COLUMN IF NOT EXISTS amount_type text" in sql
    assert "ADD COLUMN IF NOT EXISTS start_period text" in sql
    assert "amount_type IN ('cuota', 'total')" in sql
    assert "(recurrence_id, occurrence_n)" in sql
    assert "0018_shared_recurrence_materialization" in sql
