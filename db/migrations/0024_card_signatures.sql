BEGIN;

-- Identificación de tarjetas propias/adicionales como dato del usuario, no
-- hardcodeado (ver plan "Identificar tarjetas propias/adicionales como
-- dato del usuario, no hardcodeado", 25-ago-26). Hoy `finance/constants.py`
-- tiene diccionarios globales (ADICIONALES_VISA_POR_TARJETA por número de
-- tarjeta, ADICIONALES_MASTERCARD_POR_NOMBRE por nombre truncado) que solo
-- sirven para Martin. Esta tabla reemplaza eso: por titular, mapea el
-- identificador crudo que imprime el PDF de cada banco (número de tarjeta
-- para Visa, nombre normalizado para Mastercard) a la persona real que le
-- corresponde -- reusando fincheck.users, el MISMO sistema de identidad
-- que ya usa "Compartido" (crear_persona_bilateral, migración 0019) para
-- personas sin login (Bea/Tomas/Papá/etc.).
--
-- Sin columna "es_propia": si persona_user_id = titular_user_id, es la
-- propia tarjeta del titular -- no hace falta un booleano aparte, el
-- titular ya es una fila real de fincheck.users.
--
-- Clave natural (titular_user_id, banco, identificador): un identificador
-- solo se tagea una vez por titular+banco, después queda resuelto
-- automáticamente en cada PDF nuevo que lo mencione.
CREATE TABLE IF NOT EXISTS fincheck.card_signatures (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    titular_user_id uuid NOT NULL REFERENCES fincheck.users(id),
    banco text NOT NULL,
    identificador text NOT NULL,
    persona_user_id uuid NOT NULL REFERENCES fincheck.users(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (titular_user_id, banco, identificador)
);

ALTER TABLE fincheck.card_signatures ENABLE ROW LEVEL SECURITY;
ALTER TABLE fincheck.card_signatures FORCE ROW LEVEL SECURITY;

CREATE POLICY owner_all ON fincheck.card_signatures
    FOR ALL USING (titular_user_id = fincheck.current_user_id());

CREATE TRIGGER audit_change
    AFTER INSERT OR UPDATE OR DELETE ON fincheck.card_signatures
    FOR EACH ROW EXECUTE FUNCTION fincheck.audit_row_change();

GRANT INSERT, SELECT, UPDATE, DELETE ON fincheck.card_signatures TO fincheck_backend;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0024_card_signatures')
ON CONFLICT (version) DO NOTHING;

COMMIT;
