BEGIN;

SET LOCAL lock_timeout = '5s';

-- Hallazgo #6 de la auditoria de esquema (2-sep-26, ver skill
-- fincheck-supabase-migration): 9 tablas quedaron afuera del trigger de
-- auditoria desde 0001 -- nadie las agrego al loop original ni las
-- engancho individualmente despues (a diferencia de family_payments,
-- card_signatures, etc., que sí lo hicieron en su propia migracion).
-- Cambios en tarjetas/cuentas/perfil/categorias propias/reglas de
-- clasificacion no dejaban rastro en audit_events.
--
-- Deliberadamente afuera de este fix (ya documentado en otras
-- migraciones, no un olvido): access_attempts (log de seguridad, no dato
-- de usuario), audit_events (el log mismo), economic_indicators (0021,
-- dato de mercado global) y card_pending (0027, ambos justificados ahi).
CREATE OR REPLACE FUNCTION fincheck.audit_row_change()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = fincheck, pg_temp
AS $$
DECLARE
    v_new jsonb := CASE WHEN TG_OP = 'DELETE' THEN NULL ELSE to_jsonb(NEW) END;
    v_old jsonb := CASE WHEN TG_OP = 'INSERT' THEN NULL ELSE to_jsonb(OLD) END;
    v_owner uuid;
    v_group uuid;
    v_entity_id text;
BEGIN
    v_owner := COALESCE((v_new ->> 'user_id')::uuid, (v_old ->> 'user_id')::uuid);
    v_group := COALESCE((v_new ->> 'group_id')::uuid, (v_old ->> 'group_id')::uuid);
    v_entity_id := COALESCE(
        v_new ->> 'id', v_old ->> 'id',
        v_new ->> 'expense_id', v_old ->> 'expense_id',
        v_new ->> 'event_id', v_old ->> 'event_id'
    );

    IF TG_TABLE_NAME = 'groups' THEN
        v_group := COALESCE((v_new ->> 'id')::uuid, (v_old ->> 'id')::uuid);
    ELSIF TG_TABLE_NAME = 'group_members' THEN
        v_entity_id := concat_ws(':',
            COALESCE(v_new ->> 'group_id', v_old ->> 'group_id'),
            COALESCE(v_new ->> 'user_id', v_old ->> 'user_id')
        );
    ELSIF TG_TABLE_NAME = 'external_event_links' THEN
        SELECT e.user_id INTO v_owner
        FROM fincheck.external_events e
        WHERE e.id = COALESCE(
            (v_new ->> 'event_id')::uuid,
            (v_old ->> 'event_id')::uuid
        );
    ELSIF TG_TABLE_NAME = 'shared_expense_participants' THEN
        SELECT e.group_id INTO v_group
        FROM fincheck.shared_expenses e
        WHERE e.id = COALESCE(
            (v_new ->> 'expense_id')::uuid,
            (v_old ->> 'expense_id')::uuid
        );
    ELSIF TG_TABLE_NAME IN ('card_signatures', 'pdf_line_patterns', 'card_aliases', 'pdf_master_resumen_identity') THEN
        v_owner := COALESCE((v_new ->> 'titular_user_id')::uuid, (v_old ->> 'titular_user_id')::uuid);
    ELSIF TG_TABLE_NAME = 'users' THEN
        -- users no tiene columna user_id -- la fila ES el usuario, su
        -- propio id es el owner.
        v_owner := COALESCE((v_new ->> 'id')::uuid, (v_old ->> 'id')::uuid);
    ELSIF TG_TABLE_NAME = 'user_profiles' THEN
        -- PK = user_id, sin columna id propia -- el default de arriba
        -- deja entity_id vacio.
        v_entity_id := COALESCE(v_new ->> 'user_id', v_old ->> 'user_id');
    ELSIF TG_TABLE_NAME = 'onboarding_steps' THEN
        -- PK compuesta (user_id, step_key), mismo caso que group_members.
        v_entity_id := concat_ws(':',
            COALESCE(v_new ->> 'user_id', v_old ->> 'user_id'),
            COALESCE(v_new ->> 'step_key', v_old ->> 'step_key')
        );
    END IF;

    IF TG_TABLE_NAME = 'oauth_connections' THEN
        v_new := v_new - 'access_token_encrypted' - 'refresh_token_encrypted';
        v_old := v_old - 'access_token_encrypted' - 'refresh_token_encrypted';
    ELSIF TG_TABLE_NAME = 'external_events' THEN
        v_new := v_new - 'raw_payload';
        v_old := v_old - 'raw_payload';
    END IF;

    -- categorias base (is_base=true, user_id NULL) son dato de referencia
    -- global sembrado UNA sola vez por la migracion 0007 -- runtime nunca
    -- las toca (services/personal_data_db.py: "is_base=false siempre").
    -- Sin owner ni group_id legitimo, el CHECK de audit_events
    -- (owner_user_id IS NOT NULL OR group_id IS NOT NULL) rechazaria el
    -- INSERT del log y reventaria la escritura real de la fila -- mismo
    -- patron de incidente que ya paso con card_signatures/card_aliases
    -- (ver 0026, 0031, 0038). Se saltea el log para esas filas puntuales
    -- en vez de arriesgar eso; las categorias propias de cada usuario
    -- (user_id NOT NULL, el caso real de uso) se auditan igual que
    -- cualquier otra tabla.
    IF TG_TABLE_NAME = 'categories' AND v_owner IS NULL AND v_group IS NULL THEN
        RETURN COALESCE(NEW, OLD);
    END IF;

    INSERT INTO fincheck.audit_events (
        actor_user_id, owner_user_id, group_id, entity_type, entity_id,
        action, before_data, after_data
    ) VALUES (
        fincheck.current_user_id(), v_owner, v_group, TG_TABLE_NAME,
        COALESCE(v_entity_id, ''), lower(TG_OP), v_old, v_new
    );
    RETURN COALESCE(NEW, OLD);
END;
$$;

DO $$
DECLARE
    v_table text;
BEGIN
    FOREACH v_table IN ARRAY ARRAY[
        'users', 'user_profiles', 'onboarding_steps', 'categories',
        'merchant_category_rules', 'accounts', 'cards', 'card_statements',
        'notifications'
    ] LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS audit_change ON fincheck.%I', v_table);
        EXECUTE format(
            'CREATE TRIGGER audit_change AFTER INSERT OR UPDATE OR DELETE ON fincheck.%I '
            'FOR EACH ROW EXECUTE FUNCTION fincheck.audit_row_change()', v_table
        );
    END LOOP;
END $$;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0040_missing_audit_triggers')
ON CONFLICT (version) DO NOTHING;

COMMIT;
