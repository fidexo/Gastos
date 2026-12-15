BEGIN;

-- Bug real reportado por Martin (26-ago-26, screenshot de "Tarjeta
-- compartida" en /pagos mostrando $0 para Bea pese a haber tageado su
-- tarjeta con $28.111 el mismo día): cuando una tarjeta queda PENDIENTE al
-- importar el PDF (bloque sin card_signature todavía), el lump-sum de
-- GASTOS TC (services/pdf_estado_cuenta.py::_registrar_familia_lump_sum)
-- solo se escribe para bloques YA resueltos EN ESE MOMENTO -- tagearla
-- después (POST /api/tarjetas/clasificar) nunca disparaba ese lump-sum
-- retroactivo, así que el monto real de Bea/Ramiro quedaba sin registrar
-- en ningún lado. Guardar el mes bucketeado (mismo "ago-26" que ya usa
-- GASTOS TC) junto al resto de card_pending permite escribir ese lump-sum
-- retroactivo al tagear, sin volver a pedirle el PDF a Martin.
ALTER TABLE fincheck.card_pending ADD COLUMN IF NOT EXISTS mes_str text NOT NULL DEFAULT '';

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0028_card_pending_mes_str')
ON CONFLICT (version) DO NOTHING;

COMMIT;
