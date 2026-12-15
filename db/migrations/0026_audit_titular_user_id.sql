BEGIN;

-- Bug real de producción (26-ago-26): TODO insert/update en
-- fincheck.card_signatures (migración 0024) y fincheck.pdf_line_patterns
-- (migración 0025) fallaba con `psycopg.errors.CheckViolation: new row
-- for relation "audit_events" violates check constraint
-- "audit_events_check"` -- confirmado en los logs de Cloud Run mientras
-- Martin intentaba clasificar sus tarjetas de Visa por primera vez desde
-- que se deployó el feature. Causa: fincheck.audit_row_change() (0001)
-- solo sabe leer "user_id"/"group_id" de la fila (más un puñado de casos
-- especiales por tabla) -- ninguna de las dos tablas nuevas tiene esas
-- columnas, tienen "titular_user_id" en su lugar. v_owner/v_group
-- quedaban NULL los dos, violando el CHECK (owner_user_id IS NOT NULL OR
-- group_id IS NOT NULL) de audit_events -- la transacción entera (insert +
-- trigger) hacía rollback, así que NINGÚN tageo de tarjeta llegó a
-- guardarse nunca, pese a que el endpoint devolvía (o debería haber
-- devuelto) éxito. Mismo problema, mismo fix, para el guardado de
-- patrones aprendidos de PDF (Etapa 2 del checklist de completitud) --
-- todavía no había fallado en producción porque recién hoy se activó el
-- fallback a Claude para Visa.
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
    ELSIF TG_TABLE_NAME IN ('card_signatures', 'pdf_line_patterns') THEN
        v_owner := COALESCE((v_new ->> 'titular_user_id')::uuid, (v_old ->> 'titular_user_id')::uuid);
    END IF;

    -- El historial prueba que una conexión cambió, pero no duplica secretos
    -- ni payloads externos potencialmente sensibles en otra tabla.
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

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0026_audit_titular_user_id')
ON CONFLICT (version) DO NOTHING;

COMMIT;
