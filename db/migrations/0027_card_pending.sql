BEGIN;

-- Martin (26-ago-26, tras probar el fix de 0026 en vivo): "si salgo y
-- vuelvo a entrar me desaparece la posibilidad de marcar de quien es cada
-- tarjeta" -- correcto, `pendientes_clasificar` solo vivía en memoria del
-- frontend (la respuesta de ESE upload puntual), sin ningún registro
-- persistente. Esta tabla es la cola de "identificadores vistos en un PDF
-- pero todavía sin tagear" -- se llena cada vez que un import encuentra un
-- bloque sin `card_signature` (services/pdf_estado_cuenta.py), y se vacía
-- solo cuando se tagea (ver tagear_card_signature en services/shared_
-- ledger_db.py, que borra la fila correspondiente). Así `GET /api/tarjetas/
-- pendientes` puede repoblar la pantalla sin depender de la respuesta de
-- un upload que ya terminó.
--
-- Sin trigger de auditoría a propósito: es una cola de trabajo transitoria
-- (qué falta preguntar), no un dato financiero -- no aporta nada al
-- historial de cambios y evita repetir el problema de 0026 (auditoría
-- acoplada a columnas que esta tabla tampoco tiene, aunque acá sería
-- fácil de evitar sumándola a la lista de 0026, se prefiere no auditar
-- una tabla que no lo necesita).
CREATE TABLE IF NOT EXISTS fincheck.card_pending (
    titular_user_id uuid NOT NULL REFERENCES fincheck.users(id),
    banco text NOT NULL,
    identificador text NOT NULL,
    nombre_pdf text NOT NULL,
    monto_texto text NOT NULL,
    detectado_en timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (titular_user_id, banco, identificador)
);

ALTER TABLE fincheck.card_pending ENABLE ROW LEVEL SECURITY;
ALTER TABLE fincheck.card_pending FORCE ROW LEVEL SECURITY;

CREATE POLICY owner_all ON fincheck.card_pending
    FOR ALL USING (titular_user_id = fincheck.current_user_id());

GRANT INSERT, SELECT, UPDATE, DELETE ON fincheck.card_pending TO fincheck_backend;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0027_card_pending')
ON CONFLICT (version) DO NOTHING;

COMMIT;
