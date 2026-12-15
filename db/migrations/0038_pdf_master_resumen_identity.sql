BEGIN;

-- Generaliza external_ref_legado_fn para Mastercard (31-ago/1-sep-26, ver
-- bna-mp-pdf-importer skill, seccion "resumen_nro canonico por huella del
-- resumen"): resumen_nro se re-extrae en CADA lectura del PDF, y cuando
-- el regex conocido no lo encuentra cae al fallback de Claude (Etapa 2,
-- pdf_line_patterns) -- esa extraccion no es 100% deterministica, asi que
-- dos lecturas del MISMO PDF pueden terminar con resumen_nro distinto
-- (incluido el fallback "0"), armando un external_ref distinto cada vez.
--
-- Esta tabla cachea, por (titular, hash del texto completo del PDF), el
-- primer resumen_nro que se resolvio bien para ese archivo. Lecturas
-- posteriores del MISMO PDF usan ese valor canonico en vez del recien
-- extraido, y external_ref_legado_fn (services/pdf_estado_cuenta.py::
-- procesar_pdf_bna_master) remapea la fila vieja en vez de duplicarla --
-- generaliza el caso puntual "resumen_nro=0" que ya cubria antes a
-- CUALQUIER variante.
--
-- Un hash del texto completo (no campos de header sueltos como fecha de
-- cierre/vencimiento/total declarado) identifica que es literalmente el
-- MISMO archivo -- esos campos individuales pueden fallar su propia
-- extraccion, y ademas dos resumenes reales DISTINTOS podrian coincidir
-- en cierre+vencimiento+total por casualidad (mismo gasto mes a mes).
--
-- Deliberadamente NO se aplica a nivel de cada consumo (ver
-- PersonalDataStore.existe_instalment_cubierto, que excluye la primera
-- cuota a proposito): comparar por comercio+monto+mes ahi arriesga
-- fusionar dos compras reales distintas que coincidan en esos campos. Acá
-- el fingerprint es del PDF entero, no de un consumo individual.
CREATE TABLE IF NOT EXISTS fincheck.pdf_master_resumen_identity (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    titular_user_id uuid NOT NULL REFERENCES fincheck.users(id),
    texto_hash text NOT NULL,
    resumen_nro text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (titular_user_id, texto_hash)
);

ALTER TABLE fincheck.pdf_master_resumen_identity ENABLE ROW LEVEL SECURITY;
ALTER TABLE fincheck.pdf_master_resumen_identity FORCE ROW LEVEL SECURITY;

CREATE POLICY owner_all ON fincheck.pdf_master_resumen_identity
    FOR ALL USING (titular_user_id = fincheck.current_user_id());

CREATE TRIGGER audit_change
    AFTER INSERT OR UPDATE OR DELETE ON fincheck.pdf_master_resumen_identity
    FOR EACH ROW EXECUTE FUNCTION fincheck.audit_row_change();

GRANT INSERT, SELECT, UPDATE, DELETE ON fincheck.pdf_master_resumen_identity TO fincheck_backend;

-- Repite deliberadamente el cuerpo vigente de 0031 (que ya agregó
-- card_aliases a la rama titular_user_id) y suma pdf_master_resumen_identity.
-- Sin esto el trigger deja owner/group en NULL y revierte cada insert por
-- el CHECK de audit_events (mismo incidente real que motivó 0026 y 0031).
CREATE OR REPLACE FUNCTION fincheck.audit_row_change()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = fincheck, pg_temp
AS $$
DECLARE
    v_new jsonb := CASE WHEN TG_OP = 'DELETE' THEN NULL ELSE to_jsonb(NEW) END;
    v_old jsonb := CASE WHEN TG_OP = 'INSERT' THEN NULL ELSE to_jsonb(OLD) END;
    v_owner uuid;
    v_group uuid;
    v_entity_id text;
BEGIN
    v_owner := COALESCE((v_new ->> 'user_id')::uuid, (v_old ->> 'user_id')::uuid);
    v_group := COALESCE((v_new ->> 'group_id')::uuid, (v_old ->> 'group_id')::uuid);
    v_entity_id := COALESCE(
        v_new ->> 'id', v_old ->> 'id',
        v_new ->> 'expense_id', v_old ->> 'expense_id',
        v_new ->> 'event_id', v_old ->> 'event_id'
    );

    IF TG_TABLE_NAME = 'groups' THEN
        v_group := COALESCE((v_new ->> 'id')::uuid, (v_old ->> 'id')::uuid);
    ELSIF TG_TABLE_NAME = 'group_members' THEN
        v_entity_id := concat_ws(':',
            COALESCE(v_new ->> 'group_id', v_old ->> 'group_id'),
            COALESCE(v_new ->> 'user_id', v_old ->> 'user_id')
        );
    ELSIF TG_TABLE_NAME = 'external_event_links' THEN
        SELECT e.user_id INTO v_owner
        FROM fincheck.external_events e
        WHERE e.id = COALESCE(
            (v_new ->> 'event_id')::uuid,
            (v_old ->> 'event_id')::uuid
        );
    ELSIF TG_TABLE_NAME = 'shared_expense_participants' THEN
        SELECT e.group_id INTO v_group
        FROM fincheck.shared_expenses e
        WHERE e.id = COALESCE(
            (v_new ->> 'expense_id')::uuid,
            (v_old ->> 'expense_id')::uuid
        );
    ELSIF TG_TABLE_NAME IN ('card_signatures', 'pdf_line_patterns', 'card_aliases', 'pdf_master_resumen_identity') THEN
        v_owner := COALESCE((v_new ->> 'titular_user_id')::uuid, (v_old ->> 'titular_user_id')::uuid);
    END IF;

    IF TG_TABLE_NAME = 'oauth_connections' THEN
        v_new := v_new - 'access_token_encrypted' - 'refresh_token_encrypted';
        v_old := v_old - 'access_token_encrypted' - 'refresh_token_encrypted';
    ELSIF TG_TABLE_NAME = 'external_events' THEN
        v_new := v_new - 'raw_payload';
        v_old := v_old - 'raw_payload';
    END IF;

    INSERT INTO fincheck.audit_events (
        actor_user_id, owner_user_id, group_id, entity_type, entity_id,
        action, before_data, after_data
    ) VALUES (
        fincheck.current_user_id(), v_owner, v_group, TG_TABLE_NAME,
        COALESCE(v_entity_id, ''), lower(TG_OP), v_old, v_new
    );
    RETURN COALESCE(NEW, OLD);
END;
$$;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0038_pdf_master_resumen_identity')
ON CONFLICT (version) DO NOTHING;

COMMIT;
