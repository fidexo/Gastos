from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "db" / "migrations" / "0001_fincheck_foundation.sql"
ROLE_MIGRATION = ROOT / "db" / "migrations" / "0002_fincheck_backend_role.sql"
ADMIN_TEST_MIGRATION = ROOT / "db" / "migrations" / "0003_allow_admin_role_testing.sql"
IDENTITY_MIGRATION = ROOT / "db" / "migrations" / "0004_identity_lookup_and_rate_limit.sql"
APP_ROLE_MIGRATION = ROOT / "db" / "migrations" / "0005_fincheck_app_membership.sql"
HARDENING_MIGRATION = ROOT / "db" / "migrations" / "0006_database_hardening.sql"
MIGRATION_HISTORY_BACKFILL = ROOT / "db" / "migrations" / "0016_backfill_schema_migration_history.sql"
USER_PRIVILEGE_MIGRATION = ROOT / "db" / "migrations" / "0017_protect_user_privilege_fields.sql"
PLACEHOLDER_CLAIM_MIGRATION = ROOT / "db" / "migrations" / "0019_users_placeholder_claim.sql"
EXPECTED_EMAIL_MIGRATION = ROOT / "db" / "migrations" / "0020_expected_email_no_pisa_usuario_real.sql"
ASIGNAR_EMAIL_MIGRATION = ROOT / "db" / "migrations" / "0029_asignar_email_integrante.sql"
SCHEMA_AUDIT_MIGRATION = ROOT / "db" / "migrations" / "0039_schema_audit_hardening.sql"
AUDIT_TRIGGERS_MIGRATION = ROOT / "db" / "migrations" / "0040_missing_audit_triggers.sql"
DISPLAY_NAME_MIGRATION = ROOT / "db" / "migrations" / "0046_users_display_name_contract.sql"
CLOSE_ARCHIVED_VERSIONS_MIGRATION = ROOT / "db" / "migrations" / "0058_close_versions_for_already_archived_concepts.sql"
MIGRATIONS_DIR = ROOT / "db" / "migrations"
WORKFLOW = ROOT / ".github" / "workflows" / "database-backup.yml"
DATABASE_README = ROOT / "db" / "README.md"
RLS_SMOKE_TEST = ROOT / "db" / "verification" / "rls_smoke_test.sql"
IDENTITY_SMOKE_TEST = ROOT / "db" / "verification" / "identity_functions_smoke_test.sql"


def _sql() -> str:
    return MIGRATION.read_text(encoding="utf-8")


def _role_sql() -> str:
    return ROLE_MIGRATION.read_text(encoding="utf-8")


def test_foundation_migration_is_transactional_and_versioned():
    sql = _sql()
    assert sql.lstrip().startswith("BEGIN;")
    assert sql.rstrip().endswith("COMMIT;")
    assert "0001_fincheck_foundation" in sql


def test_private_and_shared_core_tables_force_rls():
    sql = _sql()
    rls_block_start = sql.index("FOREACH v_table IN ARRAY ARRAY[", sql.index("is_group_member"))
    rls_block_end = sql.index("] LOOP", rls_block_start)
    forced = set(re.findall(r"'([a-z_]+)'", sql[rls_block_start:rls_block_end]))
    required = {
        "users", "access_attempts", "transactions", "oauth_connections", "external_events",
        "groups", "group_members", "shared_expenses",
        "shared_expense_participants", "audit_events",
    }
    assert required <= forced
    assert "ALTER TABLE fincheck.%I FORCE ROW LEVEL SECURITY" in sql


def test_external_events_have_deterministic_source_identity():
    sql = _sql()
    assert "UNIQUE (user_id, provider, external_account_id, external_event_id)" in sql
    assert "UNIQUE (event_id, transaction_id)" in sql
    assert "WHERE e.id = external_event_id" not in sql


def test_private_foreign_keys_cannot_cross_user_boundaries():
    sql = _sql()
    assert "FOREIGN KEY (account_id, user_id) REFERENCES fincheck.accounts(id, user_id)" in sql
    assert "FOREIGN KEY (card_id, user_id) REFERENCES fincheck.cards(id, user_id)" in sql
    assert "FOREIGN KEY (statement_id, user_id) REFERENCES fincheck.card_statements(id, user_id)" in sql
    assert "FOREIGN KEY (event_id, user_id) REFERENCES fincheck.external_events(id, user_id)" in sql
    assert "FOREIGN KEY (transaction_id, user_id) REFERENCES fincheck.transactions(id, user_id)" in sql
    assert "validate_owned_or_base_category" in sql


def test_shared_records_only_reference_active_group_members():
    sql = _sql()
    assert "CREATE OR REPLACE FUNCTION fincheck.validate_shared_members()" in sql
    assert "gm.status = 'active'" in sql
    for table in ("shared_expenses", "shared_expense_participants", "shared_settlements"):
        assert f"'{table}'" in sql


def test_activation_bootstraps_user_in_one_database_function():
    sql = _sql()
    start = sql.index("CREATE OR REPLACE FUNCTION fincheck.activate_user")
    end = sql.index("REVOKE ALL ON FUNCTION fincheck.activate_user", start)
    body = sql[start:end]
    assert "INSERT INTO fincheck.users" in body
    assert "INSERT INTO fincheck.user_profiles" in body
    assert "INSERT INTO fincheck.onboarding_steps" in body
    assert "ON CONFLICT" in body
    assert "SECURITY DEFINER" in body


def test_audit_log_is_append_only_and_shared_edits_are_audited():
    sql = _sql()
    assert "BEFORE UPDATE OR DELETE ON fincheck.audit_events" in sql
    assert "audit_events is append-only" in sql
    assert "'shared_expenses'" in sql
    assert "'shared_expense_participants'" in sql
    assert "v_new := v_new - 'access_token_encrypted' - 'refresh_token_encrypted'" in sql
    assert "v_new := v_new - 'raw_payload'" in sql
    assert "REVOKE INSERT, UPDATE, DELETE ON fincheck.audit_events FROM PUBLIC" in sql
    assert "OR group_id IS NOT NULL" in sql


def test_admin_policy_does_not_grant_private_financial_access():
    sql = _sql()
    assert "id = fincheck.current_user_id() OR fincheck.current_is_admin()" in sql
    for table in ("transactions", "oauth_connections", "external_events"):
        table_start = sql.index(f"CREATE TABLE IF NOT EXISTS fincheck.{table}")
        table_end = sql.find("CREATE TABLE IF NOT EXISTS", table_start + 1)
        assert "user_id uuid NOT NULL" in sql[table_start:table_end]
    assert "current_is_admin()" not in sql[sql.index("DO $$", sql.index("CREATE POLICY profiles_owner_all")):]


def test_backup_is_encrypted_and_restored_before_upload():
    workflow = WORKFLOW.read_text(encoding="utf-8")
    assert workflow.index("Restore into disposable PostgreSQL") < workflow.index("Encrypt dump")
    assert workflow.index("Encrypt dump") < workflow.index("Upload encrypted backup")
    assert "--schema=fincheck" in workflow
    assert "fincheck.dump.gpg" in workflow
    assert "path: fincheck.dump.gpg" in workflow
    assert "path: fincheck.dump\n" not in workflow
    assert workflow.count("postgres:17") >= 4
    assert "CREATE EXTENSION IF NOT EXISTS pgcrypto" in workflow
    assert "CREATE EXTENSION IF NOT EXISTS pg_trgm" in workflow
    assert "ULTIMA_MIGRACION=" in workflow
    assert "db/migrations/*.sql" in workflow
    assert "--no-acl" not in workflow
    assert "CREATE ROLE fincheck_backend NOLOGIN NOBYPASSRLS" in workflow
    assert "CREATE ROLE fincheck_app LOGIN INHERIT NOBYPASSRLS CONNECTION LIMIT 5" in workflow
    assert "GRANT fincheck_backend TO fincheck_app" in workflow
    assert "pg_has_role('fincheck_app', 'fincheck_backend', 'MEMBER')" in workflow
    assert "has_schema_privilege('public', 'fincheck', 'USAGE')" in workflow


def test_backup_documents_ipv4_compatible_supabase_connection():
    readme = DATABASE_README.read_text(encoding="utf-8")
    assert "Session pooler" in readme
    assert re.search(r"puerto\s+5432", readme)
    assert "FINCHECK_DATABASE_BACKUP_URL" in readme
    assert "FINCHECK_BACKUP_ENCRYPTION_KEY" in readme


def test_backend_role_is_non_login_and_cannot_bypass_rls():
    sql = _role_sql()
    assert sql.lstrip().startswith("BEGIN;")
    assert sql.rstrip().endswith("COMMIT;")
    assert "NOLOGIN" in sql
    assert "NOBYPASSRLS" in sql
    assert "NOSUPERUSER" in sql
    assert "0002_fincheck_backend_role" in sql


def test_backend_role_cannot_mutate_audit_or_access_attempts_directly():
    sql = _role_sql()
    assert "GRANT SELECT ON fincheck.access_attempts TO fincheck_backend" in sql
    assert "GRANT SELECT ON fincheck.audit_events TO fincheck_backend" in sql
    assert "INSERT, UPDATE, DELETE ON fincheck.audit_events" not in sql
    assert "INSERT, UPDATE, DELETE ON fincheck.access_attempts" not in sql


def test_sensitive_functions_are_not_public_and_only_backend_can_execute():
    sql = _role_sql()
    signatures = (
        "current_user_id()",
        "current_is_admin()",
        "set_request_context(uuid, boolean)",
        "activate_user(text, text, text)",
        "record_access_attempt(text, text, text, boolean)",
        "is_group_member(uuid)",
    )
    for signature in signatures:
        assert f"REVOKE ALL ON FUNCTION fincheck.{signature} FROM PUBLIC" in sql
        assert f"GRANT EXECUTE ON FUNCTION fincheck.{signature} TO fincheck_backend" in sql


def test_rls_smoke_test_is_transactional_and_rolls_back_fixture_data():
    sql = RLS_SMOKE_TEST.read_text(encoding="utf-8")
    assert sql.lstrip().startswith("BEGIN;")
    assert "SET LOCAL ROLE fincheck_backend" in sql
    assert "ROLLBACK;" in sql
    assert sql.index("ROLLBACK;") < sql.index("SELECT\n    CASE")
    assert "smoke-1@example.test" in sql
    assert "smoke-2@example.test" in sql


def test_rls_smoke_test_covers_private_shared_and_audit_boundaries():
    sql = RLS_SMOKE_TEST.read_text(encoding="utf-8")
    assert "non-admin user changed own is_admin/status" in sql
    assert "non-sensitive self update was unexpectedly blocked" in sql
    assert "user 2 can see user 1 private transaction" in sql
    assert "cross-user account reference unexpectedly succeeded" in sql
    assert "user 2 cannot see shared group expense" in sql
    assert "user 2 cannot edit shared group expense" in sql
    assert "backend role unexpectedly inserted audit data directly" in sql
    assert "admin metadata access leaked another user private finance" in sql


def test_user_privilege_fields_are_protected_from_self_update():
    sql = USER_PRIVILEGE_MIGRATION.read_text(encoding="utf-8")
    assert sql.lstrip().startswith("BEGIN;")
    assert sql.rstrip().endswith("COMMIT;")
    assert "0017_protect_user_privilege_fields" in sql
    assert "NOT fincheck.current_is_admin()" in sql
    assert "NEW.is_admin := OLD.is_admin" in sql
    assert "NEW.status := OLD.status" in sql
    assert "BEFORE UPDATE OF is_admin, status ON fincheck.users" in sql
    assert "REVOKE ALL ON FUNCTION fincheck.protect_user_privilege_fields() FROM PUBLIC" in sql


def test_migration_history_backfill_is_transactional_and_only_records_versions():
    sql = MIGRATION_HISTORY_BACKFILL.read_text(encoding="utf-8")
    assert sql.lstrip().startswith("BEGIN;")
    assert sql.rstrip().endswith("COMMIT;")
    for version in (
        "0012_family_payments",
        "0013_manual_charges",
        "0014_users_group_co_member_read",
        "0016_backfill_schema_migration_history",
    ):
        assert f"('{version}')" in sql
    for ddl in ("CREATE ", "ALTER ", "DROP ", "TRUNCATE "):
        assert ddl not in sql


def test_placeholder_claim_migration_creates_bilateral_groups_and_admin_context():
    sql = PLACEHOLDER_CLAIM_MIGRATION.read_text(encoding="utf-8")
    assert sql.lstrip().startswith("BEGIN;")
    assert sql.rstrip().endswith("COMMIT;")
    assert "0019_users_placeholder_claim" in sql
    # nullable google_subject/email + columnas del placeholder/reclamo
    assert "ALTER COLUMN google_subject DROP NOT NULL" in sql
    assert "ALTER COLUMN email DROP NOT NULL" in sql
    assert "ADD COLUMN IF NOT EXISTS claimed_at" in sql
    assert "ADD COLUMN IF NOT EXISTS expected_email" in sql
    # crear_persona_bilateral: grupo NUEVO y separado, nunca el del actor
    # (bug real encontrado antes de aplicar: compartir el grupo existente
    # filtraria saldos de una relacion a la otra via RLS).
    assert "CREATE OR REPLACE FUNCTION fincheck.crear_persona_bilateral" in sql
    assert "INSERT INTO fincheck.groups" in sql
    assert "'disabled'" in sql
    # activate_user() se eleva a si misma para poder cambiar status al
    # reclamar -- si no, el trigger de la migracion 0017 lo revierte.
    assert "fincheck.set_request_context('00000000-0000-0000-0000-000000000000'::uuid, true)" in sql
    assert "status = 'active'" in sql


def test_database_readme_lists_every_migration_in_order():
    readme = DATABASE_README.read_text(encoding="utf-8")
    migrations = sorted((ROOT / "db" / "migrations").glob("*.sql"))
    commands = [f"-f db/migrations/{migration.name}" for migration in migrations]
    positions = [readme.index(command) for command in commands]
    assert positions == sorted(positions)


def test_display_name_es_nombre_completo_no_vacio_y_sin_default_vacio():
    sql = DISPLAY_NAME_MIGRATION.read_text(encoding="utf-8")
    assert "ALTER COLUMN display_name DROP DEFAULT" in sql
    assert "CHECK (btrim(display_name) <> '')" in sql
    assert "Nombre completo canonico" in sql
    assert sql.lstrip().startswith("BEGIN;")
    assert sql.rstrip().endswith("COMMIT;")


def test_supabase_admin_can_assume_backend_role_only_for_verification():
    sql = ADMIN_TEST_MIGRATION.read_text(encoding="utf-8")
    assert sql.lstrip().startswith("BEGIN;")
    assert sql.rstrip().endswith("COMMIT;")
    assert "GRANT fincheck_backend TO postgres" in sql
    assert "GRANT postgres TO fincheck_backend" not in sql
    assert "0003_allow_admin_role_testing" in sql


_GUARD = "    IF p_actor_user_id IS DISTINCT FROM fincheck.current_user_id() THEN\n" \
         "        RAISE EXCEPTION 'p_actor_user_id must match the authenticated session';\n" \
         "    END IF;\n"


def _function_body(sql: str, function_name: str) -> str:
    """Cuerpo entre `AS $$` y `$$;` de la PRIMERA definicion de
    `function_name` en `sql` -- asume que no hay otro `$$` sin relacion en
    el archivo (cierto para estas migraciones, sin dollar-quoting anidado)."""
    start = sql.index(f"FUNCTION fincheck.{function_name}(")
    body_start = sql.index("AS $$", start) + len("AS $$")
    body_end = sql.index("$$;", body_start)
    return sql[body_start:body_end]


def test_schema_audit_migration_adds_indexes_and_binds_actor_to_session():
    sql = SCHEMA_AUDIT_MIGRATION.read_text(encoding="utf-8")
    assert sql.lstrip().startswith("BEGIN;")
    assert sql.rstrip().endswith("COMMIT;")
    assert "0039_schema_audit_hardening" in sql
    # lock_timeout corto: revisar db/migrations/0039... comment -- CREATE/DROP
    # INDEX no concurrentes en produccion, mejor fallar rapido que encolarse.
    assert "SET LOCAL lock_timeout = '5s';" in sql
    # Indices nuevos (hallazgos #1-#3 de la auditoria de esquema, 2-sep-26) --
    # nombre Y definicion completa (tabla + columnas), no solo el nombre:
    # `CREATE INDEX IF NOT EXISTS` no garantiza la forma si el nombre ya
    # existiera con otra definicion.
    assert (
        "CREATE INDEX IF NOT EXISTS group_members_user_id_idx\n"
        "    ON fincheck.group_members (user_id);"
    ) in sql
    assert (
        "CREATE INDEX IF NOT EXISTS shared_expenses_group_id_idx\n"
        "    ON fincheck.shared_expenses (group_id);"
    ) in sql
    assert (
        "CREATE INDEX IF NOT EXISTS shared_settlements_group_id_idx\n"
        "    ON fincheck.shared_settlements (group_id);"
    ) in sql
    assert (
        "CREATE INDEX IF NOT EXISTS transaction_installments_user_due_period_idx\n"
        "    ON fincheck.transaction_installments (user_id, due_period);"
    ) in sql
    # Indice redundante de 0008 (hallazgo #7): se dropea, el de 0001 alcanza.
    assert "DROP INDEX IF EXISTS fincheck.transactions_user_source_ref_uq;" in sql

    # p_actor_user_id atado a la sesion autenticada (hallazgo #4) en las dos
    # funciones SECURITY DEFINER -- una guarda por funcion, no una sola vez.
    assert sql.count(_GUARD) == 2
    for function_name, signature, old_migration in (
        ("crear_persona_bilateral", "(uuid, text, text)", EXPECTED_EMAIL_MIGRATION),
        ("asignar_email_integrante", "(uuid, uuid, text)", ASIGNAR_EMAIL_MIGRATION),
    ):
        assert f"CREATE OR REPLACE FUNCTION fincheck.{function_name}(" in sql
        assert "SECURITY DEFINER" in sql
        assert "SET search_path = fincheck, pg_temp" in sql
        assert f"REVOKE ALL ON FUNCTION fincheck.{function_name}{signature} FROM PUBLIC;" in sql
        assert f"GRANT EXECUTE ON FUNCTION fincheck.{function_name}{signature} TO fincheck_backend;" in sql
        # El resto del cuerpo tiene que ser IDENTICO a la version vigente
        # (0020/0029) -- la unica adicion permitida es la guarda nueva,
        # insertada como primera sentencia. Un diff mecanico en vez de leer
        # a ojo, para no confiar en que "se ve igual".
        old_sql = old_migration.read_text(encoding="utf-8")
        old_body = _function_body(old_sql, function_name)
        new_body = _function_body(sql, function_name)
        # La guarda es la PRIMERA sentencia ejecutable (justo despues de
        # BEGIN), y quitandola el cuerpo vuelve a ser identico al vigente.
        assert f"BEGIN\n{_GUARD}" in new_body
        assert new_body.replace(_GUARD, "", 1) == old_body


# Tablas sin auditoria por decision documentada en su propia migracion --
# no un olvido. Cualquier tabla nueva que no este ni aca ni enganchada a
# audit_change en algun FOREACH/CREATE TRIGGER individual hace fallar
# test_every_table_has_an_audit_trigger_or_a_documented_exception, que es
# el chequeo pensado para no repetir el hallazgo #6 (9 tablas quedaron
# sin auditoria durante mas de una semana sin que nadie lo notara).
TABLAS_SIN_AUDITORIA_DOCUMENTADAS = {
    "audit_events",  # el log mismo -- auditar el log es circular.
    "access_attempts",  # log de seguridad de intentos de login, no dato de usuario.
    "economic_indicators",  # 0021: dato de mercado global, no de un usuario.
    "card_pending",  # 0027: justificado ahi -- estado transitorio, no ledger final.
    "schema_migrations",  # 0001: versionado de infraestructura, no dato de usuario.
    "watcher_seen_items",  # 0050: checkpoint tecnico de dedup del watcher, no dato de usuario.
    "manual_charge_concept_versions",  # 0054: sin user_id/titular_user_id ni caso especial en
    # audit_row_change() -- v_owner/v_group quedarian NULL y el CHECK de audit_events
    # (owner_user_id IS NOT NULL OR group_id IS NOT NULL) reventaria cada escritura, mismo
    # incidente ya documentado con card_signatures/card_aliases (0026, 0031). El cambio de
    # label/bucket que importa auditar ya queda en manual_charge_concepts (misma transaccion,
    # si tiene su propio trigger con user_id real) -- esta tabla es solo el indice historico
    # derivado, no una segunda fuente de dato nueva.
    "family_payment_concept_backfill_review",  # 0059: cola operativa de revision manual del
    # backfill de identidad de concepto, sin caller productivo (REVOKE ALL FROM
    # fincheck_backend) -- ningun usuario final la escribe ni la lee, no es un dato de usuario
    # nuevo que auditar, es un artefacto de la migracion misma.
    "card_backfill_ambiguity_review",  # 0061: cola operativa de revision manual de los
    # backfills 0055/0056 (card_id ambiguo por usuario+red), sin caller productivo
    # (REVOKE ALL FROM fincheck_backend) -- mismo criterio que
    # family_payment_concept_backfill_review (0059): artefacto de la migracion, no un dato
    # de usuario nuevo que auditar.
}


def _tablas_creadas(sql: str) -> set[str]:
    return set(re.findall(r"CREATE TABLE IF NOT EXISTS fincheck\.(\w+)", sql))


def _tablas_con_audit_change(sql: str) -> set[str]:
    tablas = set()
    for bloque in re.finditer(r"FOREACH v_table IN ARRAY ARRAY\[(.*?)\]\s*LOOP", sql, re.DOTALL):
        tablas.update(re.findall(r"'(\w+)'", bloque.group(1)))
    tablas.update(re.findall(
        r"CREATE TRIGGER audit_change\s+AFTER[^;]*?ON fincheck\.(\w+)", sql, re.DOTALL,
    ))
    return tablas


def test_every_table_has_an_audit_trigger_or_a_documented_exception():
    """Barre TODAS las migraciones (no solo 0040) -- si alguien agrega una
    tabla nueva con datos de usuario y se olvida de engancharle
    audit_change (el bug real que motivo esta migracion, hallazgo #6 de
    la auditoria de esquema 2-sep-26), este test lo agarra sin depender
    de que alguien se acuerde de correr una auditoria de nuevo."""
    todas_las_tablas: set[str] = set()
    tablas_auditadas: set[str] = set()
    for migracion in sorted(MIGRATIONS_DIR.glob("*.sql")):
        sql = migracion.read_text(encoding="utf-8")
        todas_las_tablas |= _tablas_creadas(sql)
        tablas_auditadas |= _tablas_con_audit_change(sql)

    sin_cubrir = todas_las_tablas - tablas_auditadas - TABLAS_SIN_AUDITORIA_DOCUMENTADAS
    assert not sin_cubrir, (
        f"Tablas sin trigger de auditoria y sin excepcion documentada: {sorted(sin_cubrir)} -- "
        "engancha audit_change o agregala a TABLAS_SIN_AUDITORIA_DOCUMENTADAS con la razon."
    )
    # Las 9 del hallazgo #6 tienen que estar cubiertas AHORA (antes de
    # 0040 no lo estaban -- si este assert empieza a fallar solo, alguien
    # rompio el enganche de 0040, no que "ya no hiciera falta").
    hallazgo_6 = {
        "users", "user_profiles", "onboarding_steps", "categories",
        "merchant_category_rules", "accounts", "cards", "card_statements",
        "notifications",
    }
    assert hallazgo_6 <= tablas_auditadas


def test_audit_triggers_migration_handles_users_and_categories_edge_cases():
    sql = AUDIT_TRIGGERS_MIGRATION.read_text(encoding="utf-8")
    assert sql.lstrip().startswith("BEGIN;")
    assert sql.rstrip().endswith("COMMIT;")
    assert "0040_missing_audit_triggers" in sql
    assert "SET LOCAL lock_timeout = '5s';" in sql
    # users no tiene columna user_id -- el owner tiene que salir de su
    # propio id, si no toda fila de audit_events para 'users' quedaria
    # con owner_user_id NULL.
    assert "ELSIF TG_TABLE_NAME = 'users' THEN" in sql
    assert "v_owner := COALESCE((v_new ->> 'id')::uuid, (v_old ->> 'id')::uuid);" in sql
    # categorias base (user_id NULL) tienen que saltear el INSERT a
    # audit_events -- si no, el CHECK (owner_user_id IS NOT NULL OR
    # group_id IS NOT NULL) rompe la escritura real de la fila (mismo
    # incidente que card_signatures/card_aliases, ver 0026/0031/0038).
    assert "IF TG_TABLE_NAME = 'categories' AND v_owner IS NULL AND v_group IS NULL THEN" in sql
    guard_idx = sql.index("IF TG_TABLE_NAME = 'categories' AND v_owner IS NULL AND v_group IS NULL THEN")
    insert_idx = sql.index("INSERT INTO fincheck.audit_events")
    assert guard_idx < insert_idx, "la guarda de categorias tiene que evaluarse ANTES del insert al log"
    # Lista exacta enganchada en el FOREACH de esta migracion.
    foreach_start = sql.index("FOREACH v_table IN ARRAY ARRAY[")
    foreach_end = sql.index("] LOOP", foreach_start)
    enganchadas = set(re.findall(r"'(\w+)'", sql[foreach_start:foreach_end]))
    assert enganchadas == {
        "users", "user_profiles", "onboarding_steps", "categories",
        "merchant_category_rules", "accounts", "cards", "card_statements",
        "notifications",
    }


def test_identity_lookup_and_rate_limit_are_security_definer_and_private():
    sql = IDENTITY_MIGRATION.read_text(encoding="utf-8")
    assert sql.lstrip().startswith("BEGIN;")
    assert sql.rstrip().endswith("COMMIT;")
    assert "CREATE OR REPLACE FUNCTION fincheck.lookup_user_identity" in sql
    assert "CREATE OR REPLACE FUNCTION fincheck.activation_attempt_allowed" in sql
    assert "count(*) < 5" in sql
    assert "count(*) < 20" in sql
    assert "interval '15 minutes'" in sql
    for signature in (
        "lookup_user_identity(text, text)",
        "activation_attempt_allowed(text, text)",
    ):
        assert f"REVOKE ALL ON FUNCTION fincheck.{signature} FROM PUBLIC" in sql
        assert f"GRANT EXECUTE ON FUNCTION fincheck.{signature} TO fincheck_backend" in sql


def test_identity_function_smoke_test_runs_as_backend_and_rolls_back():
    sql = IDENTITY_SMOKE_TEST.read_text(encoding="utf-8")
    assert sql.lstrip().startswith("BEGIN;")
    assert "SET LOCAL ROLE fincheck_backend" in sql
    assert "activation_attempt_allowed" in sql
    assert "lookup_user_identity" in sql
    assert "RESET ROLE;\nROLLBACK;" in sql
    assert "functions_not_public" in sql


def test_app_login_role_is_hardened_and_inherits_only_backend_role():
    sql = APP_ROLE_MIGRATION.read_text(encoding="utf-8")
    assert sql.lstrip().startswith("BEGIN;")
    assert sql.rstrip().endswith("COMMIT;")
    for attribute in (
        "rolcanlogin", "rolsuper", "rolcreatedb", "rolcreaterole", "rolreplication",
        "rolbypassrls", "INHERIT",
    ):
        assert attribute in sql
    assert "unsafe role attributes" in sql
    assert "CONNECTION LIMIT 5" in sql
    assert "GRANT fincheck_backend TO fincheck_app" in sql
    assert "GRANT postgres TO fincheck_app" not in sql
    assert "0005_fincheck_app_membership" in sql


def test_database_hardening_closes_advisor_findings_without_broad_grants():
    sql = HARDENING_MIGRATION.read_text(encoding="utf-8")
    assert sql.lstrip().startswith("BEGIN;")
    assert sql.rstrip().endswith("COMMIT;")
    assert "ALTER TABLE fincheck.schema_migrations ENABLE ROW LEVEL SECURITY" in sql
    for signature in (
        "current_user_id()",
        "current_is_admin()",
        "set_request_context(uuid, boolean)",
        "prevent_audit_mutation()",
    ):
        assert f"ALTER FUNCTION fincheck.{signature}" in sql
    assert sql.count("SET search_path = pg_catalog, pg_temp") == 4
    assert "REVOKE ALL ON FUNCTION fincheck.audit_row_change() FROM PUBLIC" in sql
    assert "REVOKE ALL ON FUNCTION fincheck.prevent_audit_mutation() FROM PUBLIC" in sql
    assert "GRANT" not in sql
    assert "0006_database_hardening" in sql


def test_migration_0058_touches_only_open_versions_of_archived_concepts():
    """Cobertura, auditoría 16-sep-26 (Codex): la 0058 tiene 2 ramas con
    resultado distinto según fecha (DELETE vs UPDATE, mismo criterio que
    ManualChargeConceptsStore._cerrar_version_vigente) y no tenía ningún
    test -- una regresión que invirtiera los operadores >=/< o que se
    olvidara del filtro archived_at IS NOT NULL tocaría versiones de
    conceptos todavía activos sin que ningún test lo detectara."""
    sql = CLOSE_ARCHIVED_VERSIONS_MIGRATION.read_text(encoding="utf-8")
    assert sql.lstrip().startswith("BEGIN;")
    assert sql.rstrip().endswith("COMMIT;")
    assert "0058_close_versions_for_already_archived_concepts" in sql

    delete_stmt, update_stmt = sql.split("DELETE FROM", 1)[1].split("UPDATE", 1)

    # Ambas ramas exigen archived_at IS NOT NULL y valid_until IS NULL --
    # nunca tocan versiones abiertas de un concepto todavía activo.
    for rama in (delete_stmt, update_stmt):
        assert "c.archived_at IS NOT NULL" in rama
        assert "v.valid_until IS NULL" in rama

    # La versión nace el mismo período del archivado (o después) -> se
    # borra, nunca sumó a ningún mes real.
    assert "v.valid_from >= date_trunc('month', c.archived_at)::date" in delete_stmt
    # La versión nace ANTES del archivado -> se cierra desde ese período,
    # conservando los meses anteriores tal como estaban.
    assert "v.valid_from < date_trunc('month', c.archived_at)::date" in update_stmt
    assert "SET valid_until = date_trunc('month', c.archived_at)::date" in update_stmt
