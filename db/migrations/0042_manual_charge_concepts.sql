BEGIN;

SET LOCAL lock_timeout = '5s';

-- Catálogo de conceptos de "Cargar manual" por usuario, self-service (ver
-- plan "Conceptos de Cargar manual editables por usuario", 3-sep-26).
-- Reemplaza `svc.sheets.filas_cargas_manuales` (config de fila fija por
-- usuario en USUARIOS_WEBAPP, JSON a mano + redeploy) para decidir qué
-- concepto existe y a qué línea del RESUMEN suma.
--
-- `bucket` es deliberadamente chico (solo 'fijo'/'ingreso', sumas/restas
-- simples sin lógica especial) -- la receta completa de Martin (familia,
-- reintegros con fecha de corte, bruto de tarjeta) sigue hardcodeada en
-- services/resumen_db.py, sin tocar. Ver docstring de ese archivo.
--
-- Sin DELETE real: "sacar" un concepto es archived_at = now(), mismo
-- criterio que fincheck.manual_charges -- las cargas históricas de meses
-- pasados con ese concepto quedan intactas, solo deja de ofrecerse para
-- meses nuevos.
CREATE TABLE IF NOT EXISTS fincheck.manual_charge_concepts (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES fincheck.users(id),
    concept text NOT NULL,
    label text NOT NULL,
    bucket text NOT NULL CHECK (bucket IN ('fijo', 'ingreso')),
    archived_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

-- Un solo índice único, case-insensitive (a diferencia del bug real de
-- fincheck.categories: 0001 tiene lower(name) y 0011 agregó uno exacto
-- aparte -- acá no se repite, solo existe éste).
CREATE UNIQUE INDEX IF NOT EXISTS manual_charge_concepts_user_concept_uq
    ON fincheck.manual_charge_concepts (user_id, lower(btrim(concept)))
    WHERE archived_at IS NULL;

ALTER TABLE fincheck.manual_charge_concepts ENABLE ROW LEVEL SECURITY;
ALTER TABLE fincheck.manual_charge_concepts FORCE ROW LEVEL SECURITY;

CREATE POLICY owner_all ON fincheck.manual_charge_concepts
    FOR ALL USING (user_id = fincheck.current_user_id());

CREATE TRIGGER audit_change
    AFTER INSERT OR UPDATE OR DELETE ON fincheck.manual_charge_concepts
    FOR EACH ROW EXECUTE FUNCTION fincheck.audit_row_change();

GRANT INSERT, SELECT, UPDATE, DELETE ON fincheck.manual_charge_concepts TO fincheck_backend;

-- Seed: los 5 conceptos simples de Martin que hoy están hardcodeados en
-- FILAS_BALANCE/FILAS_FIJOS_EFT (services/resumen_db.py) y se migran a
-- este catálogo -- el resto de su receta (adicionales, reintegros, bruto)
-- no se toca. Y "sueldo" de Dani, único concepto sembrado a pedido
-- explícito de Martin (3-sep-26): "a Dani solo agregale sueldo y que el
-- resto los agregue ella".
-- En una instalación nueva esos usuarios no existen: el JOIN no inserta nada.
INSERT INTO fincheck.manual_charge_concepts (user_id, concept, label, bucket)
SELECT v.user_id, v.concept, v.label, v.bucket
FROM (VALUES
    ('41bfbfa0-6f02-5c97-82b9-39c7f5a1de14'::uuid, 'depto', 'Depto', 'fijo'),
    ('41bfbfa0-6f02-5c97-82b9-39c7f5a1de14', 'expensas', 'Expensas', 'fijo'),
    ('41bfbfa0-6f02-5c97-82b9-39c7f5a1de14', 'garage', 'Garage', 'fijo'),
    ('41bfbfa0-6f02-5c97-82b9-39c7f5a1de14', 'sueldo', 'Sueldo', 'ingreso'),
    ('41bfbfa0-6f02-5c97-82b9-39c7f5a1de14', 'otros ingresos', 'Otros ingresos', 'ingreso'),
    ('ba08d6d4-088d-51f4-80e7-5fbf885bf5ee', 'sueldo', 'Sueldo', 'ingreso')
) AS v(user_id, concept, label, bucket)
JOIN fincheck.users u ON u.id = v.user_id
ON CONFLICT DO NOTHING;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0042_manual_charge_concepts')
ON CONFLICT (version) DO NOTHING;

COMMIT;
