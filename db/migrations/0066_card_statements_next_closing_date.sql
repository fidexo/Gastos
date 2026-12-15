BEGIN;

SET LOCAL lock_timeout = '5s';

-- Todos los resúmenes (BNA Visa/Master, Mercado Pago, Santander) imprimen el
-- PRÓXIMO cierre, pero solo se guardaba el cierre actual: el próximo se
-- proyectaba como "mismo día del mes siguiente", y el BNA no cierra siempre
-- el mismo día (Master 22-oct -> próximo real 19-nov, proyectado 22-nov), así
-- que un consumo por mail entre esas fechas se imputaba al resumen
-- equivocado. El próximo vencimiento va con él: el desfase cierre->vencimiento
-- no es fijo (Visa de Dani: cierre 27-ago vence 4-sep, cierre 1-oct vence
-- 9-oct). NULL = el PDF no lo trajo (o se importó antes de esto).
ALTER TABLE fincheck.card_statements
    ADD COLUMN IF NOT EXISTS next_closing_date date,
    ADD COLUMN IF NOT EXISTS next_due_date date;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0066_card_statements_next_closing_date')
ON CONFLICT (version) DO NOTHING;

COMMIT;
