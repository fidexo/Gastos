from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "db" / "migrations" / "0052_mutual_connection_requests.sql"


def _sql() -> str:
    return MIGRATION.read_text(encoding="utf-8")


def _function(sql: str, name: str) -> str:
    start = sql.index(f"FUNCTION fincheck.{name}(")
    body_start = sql.index("AS $$", start)
    return sql[body_start:sql.index("$$;", body_start)]


def test_connection_requests_schema_rls_and_audit_are_complete():
    sql = _sql()
    assert sql.lstrip().startswith("BEGIN;")
    assert sql.rstrip().endswith("COMMIT;")
    assert "ADD COLUMN IF NOT EXISTS merged_into_user_id uuid REFERENCES fincheck.users(id)" in sql
    assert "'merged'" in sql
    assert "CREATE TABLE IF NOT EXISTS fincheck.connection_requests" in sql
    assert "connection_requests_pending_placeholder_uq" in sql
    assert "ALTER TABLE fincheck.connection_requests ENABLE ROW LEVEL SECURITY" in sql
    assert "real_user_id = fincheck.current_user_id()" in sql
    assert "initiated_by = fincheck.current_user_id()" in sql
    assert "CREATE TRIGGER audit_change" in sql
    assert "ELSIF TG_TABLE_NAME = 'connection_requests' THEN" in sql


def test_activate_user_never_claims_placeholder_and_creates_request_after_real_identity():
    body = _function(_sql(), "activate_user")
    insert_pos = body.index("INSERT INTO fincheck.users")
    lookup_pos = body.index("SELECT id INTO v_placeholder_user_id")

    assert insert_pos < lookup_pos
    assert "SET google_subject = trim(p_google_subject)" not in body
    assert "WHERE claimed_at IS NULL AND lower(trim(expected_email)) = v_email" not in body
    assert "INSERT INTO fincheck.connection_requests" in body
    assert "initiated_by" in body
    assert "v_placeholder_user_id, v_user_id, NULL," in body
    assert "v_relationship_actor_user_id" in body


def test_asignar_email_requires_explicit_confirmation_before_insert():
    body = _function(_sql(), "asignar_email_integrante")
    preview = body.index("IF NOT p_confirmar_conexion THEN")
    insert = body.index("INSERT INTO fincheck.connection_requests")

    assert preview < insert
    assert "'confirmation_required'" in body
    assert "p_actor_user_id IS DISTINCT FROM fincheck.current_user_id()" in body
    assert "actor and persona do not share an active group" in body


def test_fusion_prechecks_every_collision_before_any_reassignment():
    body = _function(_sql(), "fusionar_integrante")
    first_update = body.index("UPDATE fincheck.group_members")
    collision_messages = [
        "colision de membresia",
        "colision de gasto",
        "colision de pago",
        "colision de recurrencia",
        "colision de transaccion adicional",
    ]
    for message in collision_messages:
        assert body.index(message) < first_update


def test_fusion_reassigns_all_nine_mapped_references_and_archives_last():
    body = _function(_sql(), "fusionar_integrante")
    expected_updates = {
        "group_members": "SET user_id = p_real_user_id",
        "shared_expenses": "SET paid_by = p_real_user_id",
        "shared_expense_participants": "SET user_id = p_real_user_id",
        "shared_settlements": "paid_to = CASE WHEN paid_to = v_placeholder",
        "shared_recurrences": "participant_ids = array_replace(participant_ids, v_placeholder, p_real_user_id)",
        "shared_period_closures": "SET counterpart_user_id = p_real_user_id",
        "card_signatures": "SET persona_user_id = p_real_user_id",
        "transactions": "SET shared_with_user_id = p_real_user_id",
    }
    for table, assignment in expected_updates.items():
        assert re.search(rf"UPDATE fincheck\.{table}\s+", body)
        assert assignment in body

    archive_pos = body.index("SET status = 'merged'")
    accept_pos = body.index("SET status = 'accepted'")
    assert archive_pos < accept_pos
    assert "merged_into_user_id = p_real_user_id" in body


def test_resolution_functions_are_target_only_and_not_public():
    sql = _sql()
    for name in ("fusionar_integrante", "rechazar_conexion"):
        body = _function(sql, name)
        assert "p_real_user_id IS DISTINCT FROM fincheck.current_user_id()" in body
        assert f"REVOKE ALL ON FUNCTION fincheck.{name}(uuid, uuid) FROM PUBLIC;" in sql
        assert f"GRANT EXECUTE ON FUNCTION fincheck.{name}(uuid, uuid) TO fincheck_backend;" in sql
