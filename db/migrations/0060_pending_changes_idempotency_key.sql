BEGIN;

SET LOCAL lock_timeout = '5s';

-- Bug real de undo/idempotencia en aceptar_movimiento (16-sep-26, auditoría
-- cruzada Claude+Codex): push_cambio() (services/cambios.py) solo se
-- llamaba si upsert_transaccion_con_resultado() devolvía insertado=True.
-- Ese flag distingue "la fila se creó de cero" de "ya existía" (UPSERT
-- idempotente) -- no distingue si el resto de la aceptación (undo, ledger)
-- terminó de verdad. Si push_cambio fallaba DESPUÉS de que la transacción
-- ya se había confirmado, el gasto quedaba contabilizado pero
-- permanentemente fuera de /deshacer: un reintento veía insertado=False y
-- nunca volvía a intentar el push.
--
-- Esta columna le da a push_cambio() una identidad idempotente real (no
-- depende de un flag local del caller) para que aceptar_movimiento pueda
-- llamarla SIEMPRE, en cada reintento, sin duplicar la entrada de undo si
-- ya se había registrado con éxito antes.
ALTER TABLE fincheck.pending_changes
    ADD COLUMN IF NOT EXISTS idempotency_key text;

-- Parcial (WHERE idempotency_key IS NOT NULL): los callers que no pasan
-- clave (el resto de push_cambio -- cargar manual, editar gasto, etc.)
-- conservan la semántica histórica de siempre sumar una entrada nueva.
CREATE UNIQUE INDEX IF NOT EXISTS pending_changes_user_id_idempotency_key_uq
    ON fincheck.pending_changes (user_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0060_pending_changes_idempotency_key')
ON CONFLICT (version) DO NOTHING;

COMMIT;
