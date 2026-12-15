BEGIN;

-- #4: cada parte de una liquidacion conserva el periodo real elegido por el
-- motor. Es nullable para no inventar el periodo de filas historicas: el
-- backfill se hace desde LEDGER_COMPARTIDO por source_ref con
-- scripts/migrar_ledger_compartido.py.
ALTER TABLE fincheck.shared_settlements
    ADD COLUMN IF NOT EXISTS period text,
    ADD COLUMN IF NOT EXISTS idempotency_key text,
    ADD COLUMN IF NOT EXISTS idempotency_part integer;

COMMENT ON COLUMN fincheck.shared_settlements.period IS
    'Mes real al que se imputa esta parte del pago ("ago-26"); no se deriva de occurred_on.';
COMMENT ON COLUMN fincheck.shared_settlements.idempotency_key IS
    'Clave estable de la solicitud HTTP que creo el pago completo.';
COMMENT ON COLUMN fincheck.shared_settlements.idempotency_part IS
    'Posicion de esta parte dentro del pago multipartes, empezando en cero.';

ALTER TABLE fincheck.shared_settlements
    ADD CONSTRAINT shared_settlements_idempotency_pair_ck CHECK (
        (idempotency_key IS NULL AND idempotency_part IS NULL)
        OR
        (idempotency_key IS NOT NULL AND idempotency_part IS NOT NULL AND idempotency_part >= 0)
    );

CREATE UNIQUE INDEX shared_settlements_group_idempotency_part_uq
    ON fincheck.shared_settlements (group_id, idempotency_key, idempotency_part)
    WHERE idempotency_key IS NOT NULL;

-- #5: el par es simetrico. Martin->Daniela y Daniela->Martin representan el
-- mismo cierre para grupo/periodo/moneda. Un cierre revertido deja de ocupar
-- la clave y permite volver a cerrar el periodo sin borrar historial.
CREATE UNIQUE INDEX shared_period_closures_active_pair_period_currency_uq
    ON fincheck.shared_period_closures (
        group_id,
        LEAST(closed_by, counterpart_user_id),
        GREATEST(closed_by, counterpart_user_id),
        period,
        currency
    )
    WHERE reverted_at IS NULL;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0015_shared_ledger_settlement_atomicity')
ON CONFLICT (version) DO NOTHING;

COMMIT;
