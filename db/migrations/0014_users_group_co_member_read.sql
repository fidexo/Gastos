-- Bug real encontrado 20-ago-26 corriendo scripts/reconciliar_ledger_compartido.py
-- contra datos reales: la política users_self_read (0001) solo deja a cada
-- usuario ver su propia fila en fincheck.users. Eso rompe silenciosamente la
-- resolución de nombres en shared_ledger_db.py::group_y_personas/miembros/
-- listar_movimientos -- el JOIN contra fincheck.users para traducir el
-- user_id del OTRO integrante del grupo (ej. Martin viendo a Daniela) no
-- devuelve esa fila, y el código cae al UUID crudo como "nombre". El saldo
-- calculado por el ledger de Postgres daba $0 en vez de coincidir con
-- Sheets exactamente por esto (confirmado con datos reales, no un bug del
-- script de reconciliación).
--
-- Fix a nivel de política, no de código: agrega una policy PERMISSIVE
-- adicional (Postgres las combina con OR sobre la misma tabla/comando) que
-- deja ver la fila de cualquier usuario con quien se comparta un grupo
-- activo -- ni más ni menos que lo que la app ya necesita para mostrar el
-- ledger compartido. users_self_read sigue vigente sin cambios.

CREATE OR REPLACE FUNCTION fincheck.is_group_co_member(p_user_id uuid)
RETURNS boolean
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = fincheck, pg_temp
AS $$
    SELECT EXISTS (
        SELECT 1
        FROM fincheck.group_members gm_self
        JOIN fincheck.group_members gm_target
          ON gm_target.group_id = gm_self.group_id
        WHERE gm_self.user_id = fincheck.current_user_id()
          AND gm_self.status = 'active'
          AND gm_target.user_id = p_user_id
          AND gm_target.status = 'active'
    )
$$;

REVOKE ALL ON FUNCTION fincheck.is_group_co_member(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION fincheck.is_group_co_member(uuid) TO fincheck_backend;

CREATE POLICY users_group_co_member_read ON fincheck.users
    FOR SELECT USING (fincheck.is_group_co_member(id));
