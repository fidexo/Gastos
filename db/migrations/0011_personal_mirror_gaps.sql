BEGIN;

-- Bloque 1 de la migración completa a Postgres (ver artifact "Ruta a
-- Postgres", 18-ago-26): antes de espejar GASTOS BOT/TC/Mails/Diccionario/
-- Categorías en vivo, cierra 3 gaps reales encontrados al revisar el
-- esquema ya creado por el backfill histórico de una vez (jul/ago-26):

-- 1) categories no tenía ningún constraint único por usuario -- el
-- backfill de categorías propias nunca se hizo, y sin esto un espejo
-- reintentado (o dos requests casi simultáneas) podría duplicar la misma
-- categoría propia. Parcial (no aplica a is_base=true, que puede repetir
-- nombre entre usuarios distintos vía user_id NULL) -- ver constraint.
CREATE UNIQUE INDEX IF NOT EXISTS categories_user_id_name_uq
    ON fincheck.categories (user_id, name) WHERE user_id IS NOT NULL;

-- 2) merchant_category_rules no tenía columna de papelera -- DICCIONARIO
-- BOT ganó soft-delete hoy mismo (ver migración de código, no de SQL,
-- services/sheets.py::_sync_borrar_palabra_diccionario_bot). Sin esto el
-- espejo no puede representar una palabra en Papelera.
ALTER TABLE fincheck.merchant_category_rules
    ADD COLUMN IF NOT EXISTS deleted_at timestamptz;

-- 3) transactions no tenía ningún campo para "compartido" -- GASTOS
-- BOT/TC soportan marcar un gasto personal como parcialmente compartido
-- con Bea/Tomas (tipo %/$/No + valor + con quién), columnas H/I/J de
-- GASTOS BOT. Esto es DISTINTO del ledger Martin/Dani (shared_expenses) y
-- también distinto de PAGOS (deuda de tarjeta familiar, services/pagos.py)
-- -- es información propia de CADA transacción personal, no una tabla
-- aparte (en Sheets nunca hay más de un destinatario por gasto).
ALTER TABLE fincheck.transactions
    ADD COLUMN IF NOT EXISTS shared_type text
        CHECK (shared_type IS NULL OR shared_type IN ('percentage', 'amount')),
    ADD COLUMN IF NOT EXISTS shared_value numeric(18,2),
    ADD COLUMN IF NOT EXISTS shared_with text;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0011_personal_mirror_gaps')
ON CONFLICT (version) DO NOTHING;

COMMIT;
