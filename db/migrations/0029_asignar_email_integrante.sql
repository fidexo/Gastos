BEGIN;

-- 0019 declaraba expected_email como "opcional, se puede completar
-- despues de crear la persona" pero nunca existio una funcion para
-- hacerlo -- solo se podia fijar en el momento de crear_persona_bilateral
-- (POST /api/ledger/integrantes). Pedido real de Martin (26-ago-26): agregó
-- un integrante solo con nombre y no tenía forma de asignarle un mail
-- después para que se vincule sola cuando esa persona haga login real.
--
-- Mismas reglas de seguridad que crear_persona_bilateral (0020): rechaza
-- un mail que ya pertenece a un usuario real. Suma dos chequeos propios de
-- "editar" que crear_persona_bilateral no necesita: el actor tiene que
-- compartir grupo con la persona (no puede tocar el expected_email de una
-- relación ajena) y la persona tiene que seguir siendo un placeholder sin
-- reclamar (claimed_at IS NULL) -- una vez que alguien hizo login real, su
-- fila ya no se reserva por mail, es su cuenta.
CREATE OR REPLACE FUNCTION fincheck.asignar_email_integrante(
    p_actor_user_id uuid,
    p_persona_user_id uuid,
    p_expected_email text DEFAULT NULL
)
RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = fincheck, pg_temp
AS $$
DECLARE
    v_expected_email text := NULLIF(lower(trim(COALESCE(p_expected_email, ''))), '');
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM fincheck.users WHERE id = p_actor_user_id AND status = 'active'
    ) THEN
        RAISE EXCEPTION 'actor is not an active user';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM fincheck.group_members gm_actor
        JOIN fincheck.group_members gm_persona ON gm_persona.group_id = gm_actor.group_id
        WHERE gm_actor.user_id = p_actor_user_id AND gm_persona.user_id = p_persona_user_id
    ) THEN
        RAISE EXCEPTION 'actor and persona do not share a group';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM fincheck.users WHERE id = p_persona_user_id AND claimed_at IS NULL
    ) THEN
        RAISE EXCEPTION 'persona is not a claimable placeholder';
    END IF;
    IF v_expected_email IS NOT NULL AND EXISTS (
        SELECT 1 FROM fincheck.users WHERE email_normalized = v_expected_email
    ) THEN
        RAISE EXCEPTION 'expected_email ya pertenece a un usuario existente' USING ERRCODE = 'unique_violation';
    END IF;

    UPDATE fincheck.users SET expected_email = v_expected_email, updated_at = now()
    WHERE id = p_persona_user_id;
END;
$$;

REVOKE ALL ON FUNCTION fincheck.asignar_email_integrante(uuid, uuid, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION fincheck.asignar_email_integrante(uuid, uuid, text) TO fincheck_backend;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0029_asignar_email_integrante')
ON CONFLICT (version) DO NOTHING;

COMMIT;
