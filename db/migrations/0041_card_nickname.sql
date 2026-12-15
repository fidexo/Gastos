BEGIN;

SET LOCAL lock_timeout = '5s';

-- Pedido real de Martin (2-sep-26): poder renombrar cada tarjeta ("Visa
-- BNA" en vez de solo "VISA") para distinguirla de la de otro usuario del
-- mismo grupo (Dani tiene su propia "VISA" de Santander) -- hoy toda
-- pantalla (Cuotas, Vencimientos, Registros) solo muestra la red pelada,
-- sin poder diferenciar entre usuarios distintos con la misma red.
--
-- nickname vacio/NULL = sin personalizar, se sigue armando el nombre
-- mostrado a partir de issuer+network (ver COALESCE en los queries que
-- lo leen) -- no rompe ninguna fila existente, todas nacen sin nickname.
ALTER TABLE fincheck.cards ADD COLUMN IF NOT EXISTS nickname text;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0041_card_nickname')
ON CONFLICT (version) DO NOTHING;

COMMIT;
