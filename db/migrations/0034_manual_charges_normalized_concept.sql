BEGIN;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM fincheck.manual_charges
        GROUP BY user_id, period, lower(btrim(concept))
        HAVING count(*) > 1
    ) THEN
        RAISE EXCEPTION
            'manual_charges contiene conceptos duplicados por mayusculas/espacios; reconciliar antes de aplicar 0034';
    END IF;
END;
$$;

CREATE UNIQUE INDEX IF NOT EXISTS manual_charges_user_period_concept_normalized_uq
    ON fincheck.manual_charges (user_id, period, lower(btrim(concept)));

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0034_manual_charges_normalized_concept')
ON CONFLICT (version) DO NOTHING;

COMMIT;
