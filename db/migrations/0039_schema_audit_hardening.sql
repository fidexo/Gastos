BEGIN;

-- ponytail: CREATE/DROP INDEX no concurrentes dentro de esta transaccion
-- toman lock SHARE/ACCESS EXCLUSIVE sobre 5 tablas chicas (transactions
-- ~1600 filas, transaction_installments ~540, shared_expenses ~490,
-- shared_settlements ~45, group_members ~16 -- medido en produccion,
-- 2-sep-26) -- el build de cada indice es de milisegundos a este tamano,
-- bloqueo despreciable para una app personal de pocos usuarios. Si el
-- volumen crece ordenes de magnitud, pasar a CREATE/DROP INDEX
-- CONCURRENTLY (requiere sacarlos de este bloque BEGIN/COMMIT, Postgres
-- no permite CONCURRENTLY dentro de una transaccion). lock_timeout corto
-- para fallar rapido en vez de encolarse indefinidamente si algo mas
-- llegara a tener la tabla lockeada en el momento de aplicar esto.
SET LOCAL lock_timeout = '5s';

-- Auditoria de esquema post-migracion (2-sep-26, revisada con Codex --
-- ver skill fincheck-supabase-migration y memoria
-- pg_aiguide_auditoria_post_migracion). 5 hallazgos confirmados (#1, #2,
-- #3, #4, #7 de esa auditoria), deliberadamente acotado: no toca UUID vs
-- BIGINT IDENTITY, la convivencia de indices de external_ref en
-- transicion (0037), la policy global de card_aliases (0031, documentada
-- a proposito), ni los triggers de auditoria faltantes en tablas de
-- referencia (#6) o los invariantes condicionados a datos reales (#8-#10)
-- -- eso queda para una pasada aparte, no forma parte de este fix.

-- 1) group_members: RLS de co-miembros (is_group_co_member, 0014) y
-- resolucion de relaciones (services/shared_ledger_db.py) filtran por
-- user_id solo -- la PK (group_id, user_id) no sirve para ese orden de
-- busqueda.
CREATE INDEX IF NOT EXISTS group_members_user_id_idx
    ON fincheck.group_members (user_id);

-- 2) shared_expenses / shared_settlements: los indices existentes son
-- parciales (source_ref/idempotency_key IS NOT NULL) o compuestos con
-- otra columna -- un filtro simple por group_id (abrir Compartido,
-- listar movimientos) no matchea ninguno.
CREATE INDEX IF NOT EXISTS shared_expenses_group_id_idx
    ON fincheck.shared_expenses (group_id);
CREATE INDEX IF NOT EXISTS shared_settlements_group_id_idx
    ON fincheck.shared_settlements (group_id);

-- 3) transaction_installments: RESUMEN/PROYECCION (saldo_estructural,
-- services/resumen_db.py) filtra por (user_id, due_period) -- solo hay
-- PK y un UNIQUE por (transaction_id, installment_number), ninguno cubre
-- ese orden.
CREATE INDEX IF NOT EXISTS transaction_installments_user_due_period_idx
    ON fincheck.transaction_installments (user_id, due_period);

-- 4) transactions: 0001 ya define UNIQUE (user_id, source, source_ref)
-- (constraint completo, permite multiples NULL en source_ref como
-- cualquier UNIQUE de Postgres). 0008 agrego un indice UNICO PARCIAL
-- sobre las mismas columnas (WHERE source_ref IS NOT NULL) que no aporta
-- ninguna garantia adicional para ese mismo subconjunto -- verificado
-- que ningun ON CONFLICT del codigo lo targetea por su predicado (todos
-- los que tocan (user_id, source, source_ref) van sin WHERE, calzan
-- contra el constraint de 0001, nunca contra este parcial). Solo costo
-- de escritura duplicado en cada insert/update de transactions.
DROP INDEX IF EXISTS fincheck.transactions_user_source_ref_uq;

-- 5) crear_persona_bilateral / asignar_email_integrante (SECURITY
-- DEFINER, 0020/0029): confiaban en que el caller pasara el
-- p_actor_user_id correcto sin verificarlo contra la sesion autenticada.
-- La app SIEMPRE llama set_request_context(actor_user_id, false) antes,
-- en la misma transaccion (ver services/shared_ledger_db.py), asi que
-- este chequeo es un no-op para todo caller legitimo -- cierra la
-- puerta a un bug de plumbing futuro (o un caller nuevo) que pase un
-- actor distinto del autenticado y termine actuando en nombre de otro
-- usuario, bypaseando RLS porque la funcion corre con privilegios
-- elevados.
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
    IF p_actor_user_id IS DISTINCT FROM fincheck.current_user_id() THEN
        RAISE EXCEPTION 'p_actor_user_id must match the authenticated session';
    END IF;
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
    IF p_actor_user_id IS DISTINCT FROM fincheck.current_user_id() THEN
        RAISE EXCEPTION 'p_actor_user_id must match the authenticated session';
    END IF;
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
VALUES ('0039_schema_audit_hardening')
ON CONFLICT (version) DO NOTHING;

COMMIT;
