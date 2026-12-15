BEGIN;

-- Personas sin cuenta real: Martin/Daniela pueden agregar un integrante
-- (ej. Bea, Tomas, Pedro) sin que esa persona tenga login todavia. La fila
-- de fincheck.users se crea igual (para que group_members/shared_expenses.
-- paid_by/participant_ids sigan apuntando a un id real), pero google_subject
-- queda NULL hasta que esa persona haga login de verdad -- claimed_at marca
-- ese momento. expected_email es opcional: si se completa (Martin agrega el
-- mail cuando lo sabe), el proximo login real con ese mail "reclama" la fila
-- existente en vez de crear una nueva -- mismo id, mismo historial de
-- gastos/saldos, sin perder nada.
ALTER TABLE fincheck.users
    ALTER COLUMN google_subject DROP NOT NULL,
    ALTER COLUMN email DROP NOT NULL,
    ADD COLUMN IF NOT EXISTS claimed_at timestamptz,
    ADD COLUMN IF NOT EXISTS expected_email text;

ALTER TABLE fincheck.users
    ADD CONSTRAINT users_claimed_requiere_google_subject_ck
    CHECK (claimed_at IS NULL OR google_subject IS NOT NULL);

-- Una fila ya reclamada (login real) siempre tuvo claimed_at seteado en el
-- mismo momento que se le asigno google_subject -- backfill para las 2
-- filas existentes (Martin, Daniela), que ya estan reclamadas desde que se
-- crearon.
UPDATE fincheck.users SET claimed_at = activated_at WHERE claimed_at IS NULL;

CREATE UNIQUE INDEX IF NOT EXISTS users_expected_email_uq
    ON fincheck.users (lower(trim(expected_email)))
    WHERE expected_email IS NOT NULL;

COMMENT ON COLUMN fincheck.users.claimed_at IS
    'NULL = persona placeholder sin login real todavia. Seteado = alguien hizo login de verdad y "reclamo" esta fila.';
COMMENT ON COLUMN fincheck.users.expected_email IS
    'Mail pre-registrado para que el proximo login con ese mail reclame esta fila en vez de crear una nueva. Opcional, se puede completar despues de crear la persona.';

-- Reclamo automatico: si existe una fila placeholder (claimed_at IS NULL)
-- cuyo expected_email matchea el mail que esta logueando, la reclama
-- (completa google_subject/email/claimed_at) en vez de insertar una fila
-- nueva -- el id no cambia, todo lo que ya referenciaba a esa persona sigue
-- funcionando igual. Si no hay match, mismo comportamiento de siempre
-- (INSERT ... ON CONFLICT (google_subject) DO UPDATE).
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
BEGIN
    IF trim(COALESCE(p_google_subject, '')) = '' OR trim(COALESCE(p_email, '')) = '' THEN
        RAISE EXCEPTION 'google subject and email are required';
    END IF;
    v_email := lower(trim(p_email));

    -- El reclamo cambia status ('disabled' -> 'active'), una de las columnas
    -- que protege el trigger de la migracion 0017 (protect_user_privilege_
    -- fields) para que un usuario no se auto-otorgue privilegios. Esta
    -- funcion YA es SECURITY DEFINER y solo la invoca el callback de login
    -- real (webapp/backend/auth.py) despues de validar el OAuth -- se
    -- eleva a si misma para esta operacion de confianza, mismo criterio que
    -- ya se aplicaba antes de 0017 (el trigger no debe bloquear al propio
    -- sistema de identidad, solo la auto-elevacion desde una sesion HTTP).
    PERFORM fincheck.set_request_context('00000000-0000-0000-0000-000000000000'::uuid, true);

    UPDATE fincheck.users
    SET google_subject = trim(p_google_subject),
        email = v_email,
        claimed_at = now(),
        status = 'active',
        display_name = CASE
            WHEN trim(COALESCE(p_display_name, '')) <> '' THEN trim(p_display_name)
            ELSE fincheck.users.display_name
        END,
        updated_at = now()
    WHERE claimed_at IS NULL AND lower(trim(expected_email)) = v_email
    RETURNING id INTO v_user_id;

    IF v_user_id IS NULL THEN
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

-- Crea una persona sin login (Bea/Tomas/Pedro/Oscar) y un grupo BILATERAL
-- nuevo, exclusivo para esa relacion -- nunca se suma al grupo existente
-- del actor (ej. Martin-Daniela). Con la RLS actual (cualquier miembro del
-- grupo ve TODAS las filas del grupo) compartir un grupo grande filtraria
-- los saldos de Martin con Bea hacia Daniela -- bug real encontrado por
-- Codex antes de aplicar esto. status='disabled': no puede loguearse
-- (auth.py solo acepta status='active') hasta que reclame la fila via
-- activate_user() con expected_email matcheado, momento en que pasa a
-- 'active' (ver mas abajo). No usa activate_user() para crearla: no
-- necesita user_profiles/onboarding_steps, esos son para cuentas reales.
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
VALUES ('0019_users_placeholder_claim')
ON CONFLICT (version) DO NOTHING;

COMMIT;
