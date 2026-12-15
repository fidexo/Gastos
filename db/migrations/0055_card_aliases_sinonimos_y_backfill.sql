BEGIN;

SET LOCAL lock_timeout = '5s';

-- fincheck.card_aliases fuerza RLS (FORCE ROW LEVEL SECURITY, 0031) y su
-- policy exige current_user_id() IS NOT NULL; fincheck.transactions/cards
-- también fuerzan RLS con policy owner_all (user_id = current_user_id()).
-- Sin esto, la migración falla con "new row violates row-level security
-- policy" (confirmado real al aplicarla, 14-sep-26). Las 6 transacciones
-- del backfill de abajo son todas de Martin (verificado con una query
-- separada antes de escribir esto) -- set_request_context con su user_id
-- alcanza para ambas escrituras en la misma transacción (set_config con
-- local=true, dura hasta el COMMIT).
SELECT fincheck.set_request_context('41bfbfa0-6f02-5c97-82b9-39c7f5a1de14'::uuid, true);

-- Auditoría cruzada 14-sep-26: "Próximos resúmenes" (services/
-- resumen_proyectado_db.py) mostraba montos de menos y tarjetas
-- faltantes porque perdía en silencio transacciones ya aceptadas sin
-- card_id resuelto (fix de código, no de esta migración: INNER JOIN ->
-- LEFT JOIN + bucket "Sin identificar"). Esta migración cierra la causa
-- de fondo señalada por Martin: el hardcodeo. webapp/backend/main.py y
-- webapp/backend/gastos.py traducían "MASTER"/"MASTERCARD"/"MERCADO
-- PAGO" a la red canónica con diccionarios Python de 2-5 entradas en vez
-- de confiar en fincheck.card_aliases (que ya existe para esto, ver
-- 0031: "el tageo enseña el alias genérico sin un seed separado"). Esos
-- sinónimos nunca se enseñaron ahí porque el código los resolvía antes
-- de que hiciera falta -- ahora que el código dejó de traducirlos a
-- mano, tienen que vivir en la tabla. Genéricos (bank=NULL): valen para
-- cualquier banco, igual que "visa"/"mc" ya lo hacían.
-- titular_user_id es solo trazabilidad de quién lo enseñó (igual que
-- tagear_card_signature) -- el alias es genérico (bank=NULL) y
-- resolver_card_alias no filtra por titular_user_id, así que vale para
-- cualquier usuario igual que "visa"/"mc" ya valen hoy.
INSERT INTO fincheck.card_aliases (titular_user_id, alias_normalized, network, bank)
SELECT (SELECT titular_user_id FROM fincheck.card_aliases WHERE alias_normalized = 'visa' LIMIT 1),
       alias, network, NULL
FROM (VALUES
    ('master', 'MC'), ('mastercard', 'MC'), ('master card', 'MC'),
    ('mercado pago', 'MP'), ('mercadopago', 'MP')
) AS sinonimos(alias, network)
-- En una instalación nueva no hay alias 'visa' del cual copiar el titular:
-- no se inserta nada (titular_user_id es NOT NULL).
WHERE EXISTS (SELECT 1 FROM fincheck.card_aliases WHERE alias_normalized = 'visa')
ON CONFLICT (alias_normalized, bank) DO NOTHING;

-- Backfill: transacciones mails_bna ya aceptadas que quedaron sin
-- card_id por este mismo hardcodeo (ventana real detectada: 28/ago-31/
-- ago-26, coincide con la migración a card_aliases del 27-ago -- no
-- recurrió desde entonces, verificado contra datos reales). Resuelve por
-- la misma red que MOVIMIENTOS DETECTADOS ya tenía registrada para ese
-- mail (fuente confiable, no una suposición), matcheando por descripción
-- exacta contra cualquier detección histórica de ese comercio que sí
-- tenga tarjeta -- un mismo comercio siempre carga a la misma tarjeta en
-- la práctica.
UPDATE fincheck.transactions t
SET card_id = c.id
FROM fincheck.detected_movements dm
JOIN fincheck.cards c
  ON c.user_id = dm.user_id AND c.archived_at IS NULL
 AND upper(c.network) = upper(dm.card)
WHERE t.source = 'mails_bna' AND t.card_id IS NULL AND t.deleted_at IS NULL
  AND dm.user_id = t.user_id AND dm.card IS NOT NULL
  AND dm.detail = t.description;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0055_card_aliases_sinonimos_y_backfill')
ON CONFLICT (version) DO NOTHING;

COMMIT;
