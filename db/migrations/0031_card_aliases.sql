BEGIN;

-- Alias observados en Sheets/PDF -> red canonica de fincheck.cards. No se
-- precarga el diccionario historico de Python: las filas nacen cuando el
-- usuario identifica una tarjeta mediante el flujo normal de card_signatures.
-- `bank` permite desambiguar un mismo alias por emisor; NULL representa el
-- alias generico que hoy producen los flujos sin banco emisor explicito.
CREATE TABLE IF NOT EXISTS fincheck.card_aliases (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    titular_user_id uuid NOT NULL REFERENCES fincheck.users(id),
    alias_normalized text NOT NULL CHECK (
        alias_normalized = lower(btrim(alias_normalized))
        AND alias_normalized <> ''
    ),
    network text NOT NULL CHECK (btrim(network) <> ''),
    bank text CHECK (bank IS NULL OR btrim(bank) <> ''),
    active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE NULLS NOT DISTINCT (alias_normalized, bank)
);

ALTER TABLE fincheck.card_aliases ENABLE ROW LEVEL SECURITY;
ALTER TABLE fincheck.card_aliases FORCE ROW LEVEL SECURITY;

-- El mapping es global: una grafia significa la misma red para todos los
-- titulares. titular_user_id conserva quien lo enseno para auditoria.
CREATE POLICY authenticated_all ON fincheck.card_aliases
    FOR ALL
    USING (fincheck.current_user_id() IS NOT NULL)
    WITH CHECK (fincheck.current_user_id() IS NOT NULL);

-- Repite deliberadamente el cuerpo vigente de 0026 y agrega card_aliases a
-- la rama titular_user_id. Sin esto el trigger deja owner/group en NULL y
-- revierte cada tageo por el CHECK de audit_events (incidente real de 0026).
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
    ELSIF TG_TABLE_NAME IN ('card_signatures', 'pdf_line_patterns', 'card_aliases') THEN
        v_owner := COALESCE((v_new ->> 'titular_user_id')::uuid, (v_old ->> 'titular_user_id')::uuid);
    END IF;

    IF TG_TABLE_NAME = 'oauth_connections' THEN
        v_new := v_new - 'access_token_encrypted' - 'refresh_token_encrypted';
        v_old := v_old - 'access_token_encrypted' - 'refresh_token_encrypted';
    ELSIF TG_TABLE_NAME = 'external_events' THEN
        v_new := v_new - 'raw_payload';
        v_old := v_old - 'raw_payload';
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

CREATE TRIGGER audit_change
    AFTER INSERT OR UPDATE OR DELETE ON fincheck.card_aliases
    FOR EACH ROW EXECUTE FUNCTION fincheck.audit_row_change();

GRANT INSERT, SELECT, UPDATE, DELETE ON fincheck.card_aliases TO fincheck_backend;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0031_card_aliases')
ON CONFLICT (version) DO NOTHING;

COMMIT;
