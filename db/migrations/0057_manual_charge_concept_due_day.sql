BEGIN;

SET LOCAL lock_timeout = '5s';

-- Día de vencimiento self-service por concepto de "Cargar manual" (14-sep-26,
-- pedido de Martin: "que sea editable... lo que es Garage/Expensas/Depto",
-- y "asignarle una fecha de pago, número único repetible mes a mes, y dar a
-- elegir si mover al próximo día hábil o mantener número"). Reemplaza el
-- diccionario hardcodeado CONCEPTOS_DIA_10 de services/mis_pagos.py
-- ({"UVA": True, "Expensas": False}) por dos columnas editables desde la UI.
--
-- due_day NULL = sin vencimiento asignado (comportamiento actual de
-- cualquier concepto fijo que no sea tarjeta ni tenga día seteado, ej.
-- Garage hoy). ajustar_habil solo importa si due_day no es NULL.
--
-- Va en las dos tablas (igual que label/bucket, 0054): manual_charge_concepts
-- es el espejo "vigente" que lee la UI de ABM, manual_charge_concept_versions
-- es la fuente versionada por período que usa services/resumen_db.py para
-- no reescribir el vencimiento de meses pasados si el día cambia.
ALTER TABLE fincheck.manual_charge_concepts
    ADD COLUMN IF NOT EXISTS due_day smallint
        CHECK (due_day IS NULL OR due_day BETWEEN 1 AND 31),
    ADD COLUMN IF NOT EXISTS ajustar_habil boolean NOT NULL DEFAULT false;

ALTER TABLE fincheck.manual_charge_concept_versions
    ADD COLUMN IF NOT EXISTS due_day smallint
        CHECK (due_day IS NULL OR due_day BETWEEN 1 AND 31),
    ADD COLUMN IF NOT EXISTS ajustar_habil boolean NOT NULL DEFAULT false;

-- Backfill: preserva EXACTAMENTE el comportamiento hardcodeado de hoy para
-- "expensas" (día 10, sin ajuste) en todas sus versiones (label/bucket
-- pueden haber cambiado con el tiempo, pero el concepto -- concept slug --
-- es el mismo desde que existe).
--
-- Para "depto" corrige un bug real: CONCEPTOS_DIA_10 tenía la clave "UVA",
-- pero el seed de 0042 siempre usó label "Depto" -- la clave hardcodeada
-- NUNCA coincidió, así que el vencimiento del día 10 (con ajuste a hábil)
-- documentado en services/mis_pagos.py jamás se calculó para este concepto
-- en producción. Se asigna acá el comportamiento que el código siempre
-- INTENTÓ tener.
UPDATE fincheck.manual_charge_concepts c
   SET due_day = 10, ajustar_habil = false
 WHERE lower(btrim(c.concept)) = 'expensas' AND c.bucket = 'fijo';

UPDATE fincheck.manual_charge_concept_versions v
   SET due_day = 10, ajustar_habil = false
  FROM fincheck.manual_charge_concepts c
 WHERE v.concept_id = c.id AND lower(btrim(c.concept)) = 'expensas' AND c.bucket = 'fijo';

UPDATE fincheck.manual_charge_concepts c
   SET due_day = 10, ajustar_habil = true
 WHERE lower(btrim(c.concept)) = 'depto' AND c.bucket = 'fijo';

UPDATE fincheck.manual_charge_concept_versions v
   SET due_day = 10, ajustar_habil = true
  FROM fincheck.manual_charge_concepts c
 WHERE v.concept_id = c.id AND lower(btrim(c.concept)) = 'depto' AND c.bucket = 'fijo';

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0057_manual_charge_concept_due_day')
ON CONFLICT (version) DO NOTHING;

COMMIT;
