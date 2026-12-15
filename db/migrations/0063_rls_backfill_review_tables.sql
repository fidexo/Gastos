BEGIN;

SET LOCAL lock_timeout = '5s';

-- 0059 y 0061 crearon dos colas operativas de revision manual y solo
-- revocaron fincheck_backend: quedaron sin RLS, a diferencia del resto de
-- las tablas de fincheck. anon/authenticated no tienen hoy GRANT ni USAGE
-- sobre el esquema (verificado en produccion, 30-sep-26), asi que no habia
-- exposicion real; esto cierra la defensa en profundidad. Sin policies =
-- deny-all para cualquier rol sujeto a RLS.
ALTER TABLE fincheck.family_payment_concept_backfill_review ENABLE ROW LEVEL SECURITY;
ALTER TABLE fincheck.family_payment_concept_backfill_review FORCE ROW LEVEL SECURITY;
ALTER TABLE fincheck.card_backfill_ambiguity_review ENABLE ROW LEVEL SECURITY;
ALTER TABLE fincheck.card_backfill_ambiguity_review FORCE ROW LEVEL SECURITY;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0063_rls_backfill_review_tables')
ON CONFLICT (version) DO NOTHING;

COMMIT;
