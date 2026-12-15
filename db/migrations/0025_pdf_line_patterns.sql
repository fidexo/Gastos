BEGIN;

-- Etapa 2 del "sistema inteligente de PDFs" (25-ago-26, ver
-- feature_checklist_completitud_pdf en memoria/Skills/bna-mp-pdf-importer):
-- cuando el checklist de completitud (Etapa 1) detecta que un campo del
-- header (N° de resumen, fecha de vencimiento, fecha de cierre, saldo
-- actual) no se pudo leer con los patrones conocidos, se le pide a Claude
-- que lo extraiga Y que proponga un regex que lo explique. Ese regex se
-- verifica (corriéndolo nosotros mismos y comparando contra lo que Claude
-- extrajo) antes de guardarlo acá -- recién ahí el próximo resumen con el
-- mismo formato lo resuelve solo, sin volver a llamar a Claude. Dato, no
-- hardcodeo en Python (mismo criterio que fincheck.card_signatures,
-- migración 0024): "que yo tenga que cargarlos, no seguir hardcodeando
-- todo" es la postura de Martin, extendida acá a patrones de PDF.
--
-- Deliberadamente NO cubre líneas de consumo ni bloques de adicionales
-- (listas de varios registros, no un solo valor) -- ahí un regex mal
-- generalizado puede perder o inventar un gasto en silencio, un riesgo
-- que no vale la pena para un campo de header. Ver docstring de
-- services/pdf_estado_cuenta.py::CAMPOS_APRENDIBLES_MASTER.
CREATE TABLE IF NOT EXISTS fincheck.pdf_line_patterns (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    titular_user_id uuid NOT NULL REFERENCES fincheck.users(id),
    banco text NOT NULL,
    campo text NOT NULL,
    patron_regex text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (titular_user_id, banco, campo)
);

ALTER TABLE fincheck.pdf_line_patterns ENABLE ROW LEVEL SECURITY;
ALTER TABLE fincheck.pdf_line_patterns FORCE ROW LEVEL SECURITY;

CREATE POLICY owner_all ON fincheck.pdf_line_patterns
    FOR ALL USING (titular_user_id = fincheck.current_user_id());

CREATE TRIGGER audit_change
    AFTER INSERT OR UPDATE OR DELETE ON fincheck.pdf_line_patterns
    FOR EACH ROW EXECUTE FUNCTION fincheck.audit_row_change();

GRANT INSERT, SELECT, UPDATE, DELETE ON fincheck.pdf_line_patterns TO fincheck_backend;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0025_pdf_line_patterns')
ON CONFLICT (version) DO NOTHING;

COMMIT;
