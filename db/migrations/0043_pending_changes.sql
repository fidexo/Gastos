BEGIN;

SET LOCAL lock_timeout = '5s';

-- Pila de /deshacer (services/cambios.py), hasta ahora vivía en la hoja
-- CAMBIOS_PENDIENTES de cada Sheet de usuario (3-sep-26, cierre del último
-- gap real de Sheets identificado en la auditoría cruzada Codex+Gemini+
-- Claude). A diferencia de Sheets, acá el "compare-and-swap" contra el
-- tope (replace_top_cambio/pop_cambio) se hace con una transacción real
-- (SELECT ... FOR UPDATE) en vez de re-leer y comparar a mano -- misma
-- semántica (HistorialCambioError si el tope cambió mientras tanto), sin
-- la ventana de carrera que tenía la versión Sheets.
CREATE TABLE IF NOT EXISTS fincheck.pending_changes (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES fincheck.users(id) ON DELETE CASCADE,
    payload jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS pending_changes_user_id_created_at_idx
    ON fincheck.pending_changes (user_id, created_at);

ALTER TABLE fincheck.pending_changes ENABLE ROW LEVEL SECURITY;
ALTER TABLE fincheck.pending_changes FORCE ROW LEVEL SECURITY;

CREATE POLICY owner_all ON fincheck.pending_changes
    FOR ALL USING (user_id = fincheck.current_user_id());

CREATE TRIGGER audit_change
    AFTER INSERT OR UPDATE OR DELETE ON fincheck.pending_changes
    FOR EACH ROW EXECUTE FUNCTION fincheck.audit_row_change();

GRANT INSERT, SELECT, UPDATE, DELETE ON fincheck.pending_changes TO fincheck_backend;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0043_pending_changes')
ON CONFLICT (version) DO NOTHING;

COMMIT;
