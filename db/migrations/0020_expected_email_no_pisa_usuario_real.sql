BEGIN;

-- Auditoria de seguridad de Codex (20-ago-26) sobre 0019: expected_email
-- solo se validaba contra OTROS placeholders (indice unico), no contra un
-- email real ya registrado en fincheck.users.email_normalized -- cualquier
-- usuario autenticado podia crear un placeholder con el mail de una
-- persona real todavia no registrada y "reservarla": cuando esa persona
-- hiciera su primer login real, activate_user() la reclamaria hacia ESE
-- placeholder (creado por otro), quedando vinculada a un grupo e historial
-- que no eligio. Fix minimo: rechazar en la funcion cualquier
-- expected_email que ya coincida con el email de un usuario existente.
CREATE OR REPLACE FUNCTION fincheck.crear_persona_bilateral(
    p_actor_user_id uuid,
    p_display_name text,
    p_expected_email text DEFAULT NULL
)
RETURNS TABLE (persona_id uuid, group_id uuid)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = fincheck, pg_temp
AS $$
DECLARE
    v_new_user_id uuid;
    v_new_group_id uuid;
    v_expected_email text := NULLIF(lower(trim(COALESCE(p_expected_email, ''))), '');
BEGIN
    IF trim(COALESCE(p_display_name, '')) = '' THEN
        RAISE EXCEPTION 'display_name is required';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM fincheck.users WHERE id = p_actor_user_id AND status = 'active'
    ) THEN
        RAISE EXCEPTION 'actor is not an active user';
    END IF;
    IF v_expected_email IS NOT NULL AND EXISTS (
        SELECT 1 FROM fincheck.users WHERE email_normalized = v_expected_email
    ) THEN
        RAISE EXCEPTION 'expected_email ya pertenece a un usuario existente' USING ERRCODE = 'unique_violation';
    END IF;

    INSERT INTO fincheck.users (google_subject, email, display_name, status, expected_email)
    VALUES (NULL, NULL, trim(p_display_name), 'disabled', v_expected_email)
    RETURNING id INTO v_new_user_id;

    INSERT INTO fincheck.groups (name, created_by)
    VALUES (trim(p_display_name), p_actor_user_id)
    RETURNING id INTO v_new_group_id;

    INSERT INTO fincheck.group_members (group_id, user_id, status)
    VALUES (v_new_group_id, p_actor_user_id, 'active'),
           (v_new_group_id, v_new_user_id, 'active');

    RETURN QUERY SELECT v_new_user_id, v_new_group_id;
END;
$$;

REVOKE ALL ON FUNCTION fincheck.crear_persona_bilateral(uuid, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION fincheck.crear_persona_bilateral(uuid, text, text) TO fincheck_backend;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0020_expected_email_no_pisa_usuario_real')
ON CONFLICT (version) DO NOTHING;

COMMIT;
