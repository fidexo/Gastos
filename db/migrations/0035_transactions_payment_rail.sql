BEGIN;

ALTER TABLE fincheck.transactions
    ADD COLUMN IF NOT EXISTS payment_rail text;

ALTER TABLE fincheck.transactions
    DROP CONSTRAINT IF EXISTS transactions_payment_rail_check;
ALTER TABLE fincheck.transactions
    ADD CONSTRAINT transactions_payment_rail_check CHECK (
        payment_rail IS NULL OR payment_rail IN (
            'cash', 'debit', 'bank_transfer', 'wallet_balance', 'credit_card'
        )
    );

-- Fuentes cuya naturaleza es inequívoca aun sin conservar el medio original.
UPDATE fincheck.transactions
SET payment_rail = 'credit_card'
WHERE payment_rail IS NULL
  AND (card_id IS NOT NULL OR source IN (
      'gastos_tc', 'sheets_gastos_tc', 'mails_bna', 'mails_santander'
  ));

-- Sólo se corrigen movimientos históricos con identidad externa exacta.
-- Los mirrors viejos por número de fila quedan NULL para no adivinar.
UPDATE fincheck.transactions AS t
SET payment_rail = CASE
    WHEN lower(dm.movement_type) LIKE '%recibida'
      OR lower(dm.movement_type) LIKE '%enviada' THEN 'bank_transfer'
    WHEN upper(dm.source) = 'MP' AND lower(dm.movement_type) = 'gasto'
      THEN 'credit_card'
    WHEN upper(dm.source) IN ('BNA', 'SANTANDER')
      THEN 'credit_card'
    ELSE t.payment_rail
END
FROM fincheck.detected_movements AS dm
WHERE t.user_id = dm.user_id
  AND t.external_ref = dm.external_id
  AND t.payment_rail IS NULL;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0035_transactions_payment_rail')
ON CONFLICT (version) DO NOTHING;

COMMIT;
