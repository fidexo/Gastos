BEGIN;

SET LOCAL lock_timeout = '5s';

-- Pedido real de Martin (10-sep-26): el toggle "¿Es una compra en cuotas?"
-- (Registros.jsx, ver memoria plan_cuotas_decision_explicita_al_aceptar) se
-- creó justo para evitar el bug CINE FAN BLACK -- un gasto único que un PDF
-- toma como cuota. Pero la decisión del usuario nunca se guardaba en ningún
-- lado: solo controlaba si se creaba un plan en transaction_installments, lo
-- que es indistinguible de "nunca se preguntó" (una transacción creada por
-- el import de PDF, que jamás pasa por este toggle, también queda sin
-- plan). Sin esta columna, cuando el PDF real llega después y matchea
-- (Fase 5, services/pdf_estado_cuenta.py::_resolver_contra_mails_bna) no
-- hay forma de saber que el usuario ya dijo "No" -- el PDF pisa esa
-- decisión sin enterarse de que existía.
--
-- NULL = nunca se preguntó (default, no rompe filas existentes ni las que
-- crea el import de PDF, que nunca pasan por el toggle humano). true/false
-- = decisión explícita del usuario al aceptar el movimiento en Registros.jsx.
ALTER TABLE fincheck.transactions ADD COLUMN IF NOT EXISTS es_compra_cuotas boolean;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0053_transactions_es_compra_cuotas')
ON CONFLICT (version) DO NOTHING;

COMMIT;
