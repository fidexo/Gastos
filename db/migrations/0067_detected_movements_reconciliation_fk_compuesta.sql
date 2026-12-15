BEGIN;

SET LOCAL lock_timeout = '5s';

-- 0065 agrego reconciliation_transaction_id con una FK simple a
-- transactions(id). El resto de las tablas que apuntan a una transaccion
-- (transaction_installments, external_event_links, dedup_candidates) usan la
-- FK compuesta (transaction_id, user_id) -> transactions(id, user_id), que
-- impide a nivel de esquema vincular un movimiento con la transaccion de otro
-- usuario. RLS y el codigo ya lo evitaban; esto cierra la defensa en
-- profundidad (sintesis de auditorias 3-nov-26). Verificado antes de aplicar:
-- 0 filas cruzadas en produccion.
ALTER TABLE fincheck.detected_movements
    DROP CONSTRAINT detected_movements_reconciliation_transaction_id_fkey,
    ADD CONSTRAINT detected_movements_reconciliation_transaction_user_fkey
        FOREIGN KEY (reconciliation_transaction_id, user_id)
        REFERENCES fincheck.transactions(id, user_id);

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0067_detected_movements_reconciliation_fk_compuesta')
ON CONFLICT (version) DO NOTHING;

COMMIT;
