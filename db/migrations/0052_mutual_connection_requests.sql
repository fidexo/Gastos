BEGIN;

SET LOCAL lock_timeout = '5s';

ALTER TABLE fincheck.users
    ADD COLUMN IF NOT EXISTS merged_into_user_id uuid REFERENCES fincheck.users(id);

ALTER TABLE fincheck.users DROP CONSTRAINT IF EXISTS users_status_check;
ALTER TABLE fincheck.users
    ADD CONSTRAINT users_status_check
    CHECK (status IN ('active', 'blocked', 'disabled', 'merged'));

COMMENT ON COLUMN fincheck.users.merged_into_user_id IS
    'Cuenta real que heredo las referencias de este placeholder archivado. Solo se completa con status=merged.';

ALTER TABLE fincheck.users DROP CONSTRAINT IF EXISTS users_merged_target_ck;
ALTER TABLE fincheck.users
    ADD CONSTRAINT users_merged_target_ck CHECK (
        (status = 'merged' AND merged_into_user_id IS NOT NULL AND claimed_at IS NULL)
        OR (status <> 'merged' AND merged_into_user_id IS NULL)
    );

CREATE INDEX IF NOT EXISTS users_merged_into_user_id_idx
    ON fincheck.users (merged_into_user_id)
    WHERE merged_into_user_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS fincheck.connection_requests (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    placeholder_user_id uuid NOT NULL REFERENCES fincheck.users(id),
    real_user_id uuid NOT NULL REFERENCES fincheck.users(id),
    initiated_by uuid REFERENCES fincheck.users(id),
    relationship_actor_user_id uuid NOT NULL REFERENCES fincheck.users(id),
    status text NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'accepted', 'declined')),
    created_at timestamptz NOT NULL DEFAULT now(),
    resolved_at timestamptz,
    resolved_by uuid REFERENCES fincheck.users(id),
    CHECK (placeholder_user_id <> real_user_id),
    CHECK (
        (status = 'pending' AND resolved_at IS NULL AND resolved_by IS NULL)
        OR (status <> 'pending' AND resolved_at IS NOT NULL AND resolved_by IS NOT NULL)
    )
);

CREATE UNIQUE INDEX IF NOT EXISTS connection_requests_pending_placeholder_uq
    ON fincheck.connection_requests (placeholder_user_id)
    WHERE status = 'pending';
CREATE INDEX IF NOT EXISTS connection_requests_real_user_id_idx
    ON fincheck.connection_requests (real_user_id);
CREATE INDEX IF NOT EXISTS connection_requests_initiated_by_idx
    ON fincheck.connection_requests (initiated_by)
    WHERE initiated_by IS NOT NULL;
CREATE INDEX IF NOT EXISTS connection_requests_relationship_actor_idx
    ON fincheck.connection_requests (relationship_actor_user_id);

ALTER TABLE fincheck.connection_requests ENABLE ROW LEVEL SECURITY;
ALTER TABLE fincheck.connection_requests FORCE ROW LEVEL SECURITY;

CREATE POLICY connection_requests_visible ON fincheck.connection_requests
    FOR SELECT
    USING (
        real_user_id = fincheck.current_user_id()
        OR initiated_by = fincheck.current_user_id()
        OR relationship_actor_user_id = fincheck.current_user_id()
    );

-- Las escrituras pasan exclusivamente por las funciones SECURITY DEFINER
-- de abajo, que atan el actor al contexto autenticado.
GRANT SELECT ON fincheck.connection_requests TO fincheck_backend;

-- La version vigente del auditor necesita una rama explicita: esta tabla no
-- tiene user_id/group_id y, sin owner, el CHECK de audit_events abortaria la
-- propia escritura.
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
        v_owner := COALESCE((v_new ->> 'id')::uuid, (v_old ->> 'id')::uuid);
    ELSIF TG_TABLE_NAME = 'user_profiles' THEN
        v_entity_id := COALESCE(v_new ->> 'user_id', v_old ->> 'user_id');
    ELSIF TG_TABLE_NAME = 'onboarding_steps' THEN
        v_entity_id := concat_ws(':',
            COALESCE(v_new ->> 'user_id', v_old ->> 'user_id'),
            COALESCE(v_new ->> 'step_key', v_old ->> 'step_key')
        );
    ELSIF TG_TABLE_NAME = 'connection_requests' THEN
        v_owner := COALESCE((v_new ->> 'real_user_id')::uuid, (v_old ->> 'real_user_id')::uuid);
    END IF;

    IF TG_TABLE_NAME = 'oauth_connections' THEN
        v_new := v_new - 'access_token_encrypted' - 'refresh_token_encrypted';
        v_old := v_old - 'access_token_encrypted' - 'refresh_token_encrypted';
    ELSIF TG_TABLE_NAME = 'external_events' THEN
        v_new := v_new - 'raw_payload';
        v_old := v_old - 'raw_payload';
    END IF;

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

DROP TRIGGER IF EXISTS audit_change ON fincheck.connection_requests;
CREATE TRIGGER audit_change
    AFTER INSERT OR UPDATE OR DELETE ON fincheck.connection_requests
    FOR EACH ROW EXECUTE FUNCTION fincheck.audit_row_change();

-- Caso A: una primera llamada con confirmar=false solo revela la identidad
-- destino. La segunda llamada explicita crea (o reutiliza) el pedido.
DROP FUNCTION IF EXISTS fincheck.asignar_email_integrante(uuid, uuid, text);
CREATE FUNCTION fincheck.asignar_email_integrante(
    p_actor_user_id uuid,
    p_persona_user_id uuid,
    p_expected_email text DEFAULT NULL,
    p_confirmar_conexion boolean DEFAULT false
)
RETURNS TABLE (resultado text, real_user_id uuid, real_display_name text, connection_request_id uuid)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = fincheck, pg_temp
AS $$
DECLARE
    v_expected_email text := NULLIF(lower(trim(COALESCE(p_expected_email, ''))), '');
    v_real fincheck.users%ROWTYPE;
    v_pending fincheck.connection_requests%ROWTYPE;
BEGIN
    IF p_actor_user_id IS DISTINCT FROM fincheck.current_user_id() THEN
        RAISE EXCEPTION 'p_actor_user_id must match the authenticated session';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM fincheck.users WHERE id = p_actor_user_id AND status = 'active'
    ) THEN
        RAISE EXCEPTION 'actor is not an active user';
    END IF;
    IF NOT EXISTS (
        SELECT 1
        FROM fincheck.group_members gm_actor
        JOIN fincheck.group_members gm_persona ON gm_persona.group_id = gm_actor.group_id
        WHERE gm_actor.user_id = p_actor_user_id
          AND gm_actor.status = 'active'
          AND gm_persona.user_id = p_persona_user_id
          AND gm_persona.status = 'active'
    ) THEN
        RAISE EXCEPTION 'actor and persona do not share an active group';
    END IF;

    PERFORM 1 FROM fincheck.users
    WHERE id = p_persona_user_id AND claimed_at IS NULL AND status = 'disabled'
    FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'persona is not a claimable placeholder';
    END IF;

    SELECT * INTO v_real
    FROM fincheck.users
    WHERE email_normalized = v_expected_email
      AND claimed_at IS NOT NULL
      AND status = 'active';

    IF v_real.id IS NULL THEN
        UPDATE fincheck.users
        SET expected_email = v_expected_email, updated_at = now()
        WHERE id = p_persona_user_id;
        RETURN QUERY SELECT 'updated'::text, NULL::uuid, NULL::text, NULL::uuid;
        RETURN;
    END IF;

    IF NOT p_confirmar_conexion THEN
        RETURN QUERY SELECT 'confirmation_required'::text, v_real.id, v_real.display_name, NULL::uuid;
        RETURN;
    END IF;

    SELECT * INTO v_pending
    FROM fincheck.connection_requests
    WHERE placeholder_user_id = p_persona_user_id AND status = 'pending'
    FOR UPDATE;
    IF v_pending.id IS NOT NULL AND v_pending.real_user_id <> v_real.id THEN
        RAISE EXCEPTION 'el placeholder ya tiene otra solicitud de conexion pendiente';
    END IF;

    IF v_pending.id IS NULL THEN
        INSERT INTO fincheck.connection_requests (
            placeholder_user_id, real_user_id, initiated_by, relationship_actor_user_id
        ) VALUES (p_persona_user_id, v_real.id, p_actor_user_id, p_actor_user_id)
        RETURNING id INTO connection_request_id;
    ELSE
        UPDATE fincheck.connection_requests
        SET initiated_by = COALESCE(initiated_by, p_actor_user_id)
        WHERE id = v_pending.id
        RETURNING id INTO connection_request_id;
    END IF;

    resultado := 'request_pending';
    real_user_id := v_real.id;
    real_display_name := v_real.display_name;
    RETURN NEXT;
END;
$$;

REVOKE ALL ON FUNCTION fincheck.asignar_email_integrante(uuid, uuid, text, boolean) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION fincheck.asignar_email_integrante(uuid, uuid, text, boolean) TO fincheck_backend;

-- Caso B: la identidad real siempre se crea/actualiza con su propio id. El
-- placeholder queda intacto y solo se agrega una solicitud pendiente.
CREATE OR REPLACE FUNCTION fincheck.activate_user(
    p_google_subject text,
    p_email text,
    p_display_name text DEFAULT ''
)
RETURNS uuid
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = fincheck, pg_temp
AS $$
DECLARE
    v_user_id uuid;
    v_email text;
    v_placeholder_user_id uuid;
    v_relationship_actor_user_id uuid;
BEGIN
    IF trim(COALESCE(p_google_subject, '')) = '' OR trim(COALESCE(p_email, '')) = '' THEN
        RAISE EXCEPTION 'google subject and email are required';
    END IF;
    v_email := lower(trim(p_email));

    INSERT INTO fincheck.users (google_subject, email, display_name, claimed_at)
    VALUES (trim(p_google_subject), v_email, trim(COALESCE(p_display_name, '')), now())
    ON CONFLICT (google_subject) DO UPDATE
        SET email = EXCLUDED.email,
            display_name = CASE
                WHEN EXCLUDED.display_name <> '' THEN EXCLUDED.display_name
                ELSE fincheck.users.display_name
            END,
            updated_at = now()
    RETURNING id INTO v_user_id;

    SELECT id INTO v_placeholder_user_id
    FROM fincheck.users
    WHERE claimed_at IS NULL
      AND status = 'disabled'
      AND lower(trim(expected_email)) = v_email
    FOR UPDATE;

    IF v_placeholder_user_id IS NOT NULL THEN
        SELECT actor_member.user_id INTO v_relationship_actor_user_id
        FROM fincheck.group_members placeholder_member
        JOIN fincheck.group_members actor_member
          ON actor_member.group_id = placeholder_member.group_id
         AND actor_member.user_id <> placeholder_member.user_id
        WHERE placeholder_member.user_id = v_placeholder_user_id
          AND placeholder_member.status = 'active'
          AND actor_member.status = 'active'
        ORDER BY placeholder_member.joined_at, actor_member.joined_at
        LIMIT 1;

        -- Una inconsistencia del grupo no debe impedir el login. Con el
        -- invariante bilateral de crear_persona_bilateral siempre hay actor;
        -- si faltara, se conserva el placeholder y no se crea un pedido sin
        -- identidad visible.
        IF v_relationship_actor_user_id IS NOT NULL THEN
            INSERT INTO fincheck.connection_requests (
                placeholder_user_id, real_user_id, initiated_by,
                relationship_actor_user_id
            ) VALUES (
                v_placeholder_user_id, v_user_id, NULL,
                v_relationship_actor_user_id
            )
            ON CONFLICT (placeholder_user_id) WHERE status = 'pending' DO NOTHING;
        END IF;
    END IF;

    INSERT INTO fincheck.user_profiles (user_id)
    VALUES (v_user_id)
    ON CONFLICT (user_id) DO NOTHING;

    INSERT INTO fincheck.onboarding_steps (user_id, step_key)
    SELECT v_user_id, step_key
    FROM unnest(ARRAY[
        'confirm_profile', 'first_transaction', 'upload_statement',
        'income', 'fixed_expenses', 'connect_gmail',
        'connect_mercadopago', 'join_group', 'tutorial'
    ]) AS step_key
    ON CONFLICT (user_id, step_key) DO NOTHING;

    RETURN v_user_id;
END;
$$;

REVOKE ALL ON FUNCTION fincheck.activate_user(text, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION fincheck.activate_user(text, text, text) TO fincheck_backend;

CREATE OR REPLACE FUNCTION fincheck.fusionar_integrante(
    p_connection_request_id uuid,
    p_real_user_id uuid
)
RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = fincheck, pg_temp
AS $$
DECLARE
    v_request fincheck.connection_requests%ROWTYPE;
    v_placeholder uuid;
BEGIN
    IF p_real_user_id IS DISTINCT FROM fincheck.current_user_id() THEN
        RAISE EXCEPTION 'solo la cuenta destinataria puede aceptar la solicitud';
    END IF;

    SELECT * INTO v_request
    FROM fincheck.connection_requests
    WHERE id = p_connection_request_id
    FOR UPDATE;
    IF v_request.id IS NULL OR v_request.status <> 'pending' THEN
        RAISE EXCEPTION 'la solicitud no existe o ya fue resuelta';
    END IF;
    IF v_request.real_user_id <> p_real_user_id THEN
        RAISE EXCEPTION 'solo la cuenta destinataria puede aceptar la solicitud';
    END IF;
    v_placeholder := v_request.placeholder_user_id;

    PERFORM 1 FROM fincheck.users
    WHERE id IN (v_placeholder, p_real_user_id)
    ORDER BY id
    FOR UPDATE;
    IF NOT EXISTS (
        SELECT 1 FROM fincheck.users
        WHERE id = v_placeholder AND status = 'disabled' AND claimed_at IS NULL
    ) THEN
        RAISE EXCEPTION 'el integrante ya no es un placeholder fusionable';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM fincheck.users
        WHERE id = p_real_user_id AND status = 'active' AND claimed_at IS NOT NULL
    ) THEN
        RAISE EXCEPTION 'la cuenta destinataria no esta activa';
    END IF;

    IF EXISTS (
        SELECT 1 FROM fincheck.group_members old_gm
        JOIN fincheck.group_members real_gm ON real_gm.group_id = old_gm.group_id
        WHERE old_gm.user_id = v_placeholder AND real_gm.user_id = p_real_user_id
    ) THEN
        RAISE EXCEPTION 'colision de membresia: ambas identidades ya integran el mismo grupo';
    END IF;
    IF EXISTS (
        SELECT 1 FROM fincheck.shared_expense_participants old_p
        JOIN fincheck.shared_expense_participants real_p ON real_p.expense_id = old_p.expense_id
        WHERE old_p.user_id = v_placeholder AND real_p.user_id = p_real_user_id
    ) THEN
        RAISE EXCEPTION 'colision de gasto: ambas identidades ya participan del mismo gasto';
    END IF;
    IF EXISTS (
        SELECT 1 FROM fincheck.shared_settlements
        WHERE (paid_by = v_placeholder AND paid_to = p_real_user_id)
           OR (paid_to = v_placeholder AND paid_by = p_real_user_id)
    ) THEN
        RAISE EXCEPTION 'colision de pago: la fusion dejaria pagador y receptor iguales';
    END IF;
    IF EXISTS (
        SELECT 1 FROM fincheck.shared_recurrences
        WHERE v_placeholder = ANY(participant_ids)
          AND p_real_user_id = ANY(participant_ids)
    ) THEN
        RAISE EXCEPTION 'colision de recurrencia: ambas identidades ya son participantes';
    END IF;
    IF EXISTS (
        SELECT 1
        FROM fincheck.transactions old_t
        JOIN fincheck.transactions real_t
          ON real_t.user_id = old_t.user_id
         AND date_trunc('month', real_t.occurred_on::timestamp)::date =
             date_trunc('month', old_t.occurred_on::timestamp)::date
         AND upper(split_part(real_t.external_ref, '-', 2)) =
             upper(split_part(old_t.external_ref, '-', 2))
         AND real_t.shared_with_user_id = p_real_user_id
         AND real_t.source IN ('gastos_tc', 'sheets_gastos_tc')
         AND real_t.external_ref LIKE 'lump-%'
         AND real_t.deleted_at IS NULL
        WHERE old_t.shared_with_user_id = v_placeholder
          AND old_t.source IN ('gastos_tc', 'sheets_gastos_tc')
          AND old_t.external_ref LIKE 'lump-%'
          AND old_t.deleted_at IS NULL
    ) THEN
        RAISE EXCEPTION 'colision de transaccion adicional: ya existe un total para esa persona, tarjeta y mes';
    END IF;

    UPDATE fincheck.group_members
    SET user_id = p_real_user_id
    WHERE user_id = v_placeholder;
    UPDATE fincheck.shared_expenses
    SET paid_by = p_real_user_id
    WHERE paid_by = v_placeholder;
    UPDATE fincheck.shared_expense_participants
    SET user_id = p_real_user_id
    WHERE user_id = v_placeholder;
    UPDATE fincheck.shared_settlements
    SET paid_by = CASE WHEN paid_by = v_placeholder THEN p_real_user_id ELSE paid_by END,
        paid_to = CASE WHEN paid_to = v_placeholder THEN p_real_user_id ELSE paid_to END
    WHERE paid_by = v_placeholder OR paid_to = v_placeholder;
    UPDATE fincheck.shared_recurrences
    SET paid_by = CASE WHEN paid_by = v_placeholder THEN p_real_user_id ELSE paid_by END,
        participant_ids = array_replace(participant_ids, v_placeholder, p_real_user_id)
    WHERE paid_by = v_placeholder OR v_placeholder = ANY(participant_ids);
    UPDATE fincheck.shared_period_closures
    SET counterpart_user_id = p_real_user_id
    WHERE counterpart_user_id = v_placeholder;
    UPDATE fincheck.card_signatures
    SET persona_user_id = p_real_user_id, updated_at = now()
    WHERE persona_user_id = v_placeholder;
    UPDATE fincheck.transactions
    SET shared_with_user_id = p_real_user_id, updated_at = now()
    WHERE shared_with_user_id = v_placeholder;

    -- El trigger protect_user_privilege_fields permite cambiar status solo
    -- al contexto privilegiado. La identidad autenticada se conserva como
    -- actor para la auditoria; solo se eleva el flag interno del backend.
    PERFORM fincheck.set_request_context(p_real_user_id, true);
    UPDATE fincheck.users
    SET status = 'merged', merged_into_user_id = p_real_user_id,
        expected_email = NULL, updated_at = now()
    WHERE id = v_placeholder;

    UPDATE fincheck.connection_requests
    SET status = 'accepted', resolved_at = now(), resolved_by = p_real_user_id
    WHERE id = p_connection_request_id;
END;
$$;

CREATE OR REPLACE FUNCTION fincheck.rechazar_conexion(
    p_connection_request_id uuid,
    p_real_user_id uuid
)
RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = fincheck, pg_temp
AS $$
BEGIN
    IF p_real_user_id IS DISTINCT FROM fincheck.current_user_id() THEN
        RAISE EXCEPTION 'solo la cuenta destinataria puede rechazar la solicitud';
    END IF;
    UPDATE fincheck.connection_requests
    SET status = 'declined', resolved_at = now(), resolved_by = p_real_user_id
    WHERE id = p_connection_request_id
      AND real_user_id = p_real_user_id
      AND status = 'pending';
    IF NOT FOUND THEN
        RAISE EXCEPTION 'la solicitud no existe o ya fue resuelta';
    END IF;
END;
$$;

CREATE OR REPLACE FUNCTION fincheck.listar_conexiones(p_user_id uuid)
RETURNS TABLE (
    id uuid,
    placeholder_user_id uuid,
    placeholder_name text,
    real_user_id uuid,
    real_name text,
    initiated_by uuid,
    initiator_name text,
    actor_name text,
    status text,
    created_at timestamptz,
    resolved_at timestamptz
)
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = fincheck, pg_temp
AS $$
    SELECT cr.id,
           cr.placeholder_user_id,
           placeholder.display_name,
           cr.real_user_id,
           real_user.display_name,
           cr.initiated_by,
           initiator.display_name,
           bilateral_actor.display_name,
           cr.status,
           cr.created_at,
           cr.resolved_at
    FROM fincheck.connection_requests cr
    JOIN fincheck.users placeholder ON placeholder.id = cr.placeholder_user_id
    JOIN fincheck.users real_user ON real_user.id = cr.real_user_id
    LEFT JOIN fincheck.users initiator ON initiator.id = cr.initiated_by
    JOIN fincheck.users bilateral_actor
      ON bilateral_actor.id = cr.relationship_actor_user_id
    WHERE p_user_id = fincheck.current_user_id()
      AND (
          cr.real_user_id = p_user_id
          OR cr.initiated_by = p_user_id
          OR cr.relationship_actor_user_id = p_user_id
      )
    ORDER BY (cr.status = 'pending') DESC, cr.created_at DESC, cr.id;
$$;

REVOKE ALL ON FUNCTION fincheck.fusionar_integrante(uuid, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION fincheck.rechazar_conexion(uuid, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION fincheck.listar_conexiones(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION fincheck.fusionar_integrante(uuid, uuid) TO fincheck_backend;
GRANT EXECUTE ON FUNCTION fincheck.rechazar_conexion(uuid, uuid) TO fincheck_backend;
GRANT EXECUTE ON FUNCTION fincheck.listar_conexiones(uuid) TO fincheck_backend;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0052_mutual_connection_requests')
ON CONFLICT (version) DO NOTHING;

COMMIT;
