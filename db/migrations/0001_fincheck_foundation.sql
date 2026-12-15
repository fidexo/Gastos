BEGIN;

CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE SCHEMA IF NOT EXISTS fincheck;

CREATE TABLE IF NOT EXISTS fincheck.schema_migrations (
    version text PRIMARY KEY,
    applied_at timestamptz NOT NULL DEFAULT now()
);

CREATE OR REPLACE FUNCTION fincheck.current_user_id()
RETURNS uuid
LANGUAGE sql
STABLE
AS $$
    SELECT NULLIF(current_setting('app.user_id', true), '')::uuid
$$;

CREATE OR REPLACE FUNCTION fincheck.current_is_admin()
RETURNS boolean
LANGUAGE sql
STABLE
AS $$
    SELECT COALESCE(NULLIF(current_setting('app.is_admin', true), '')::boolean, false)
$$;

CREATE OR REPLACE FUNCTION fincheck.set_request_context(p_user_id uuid, p_is_admin boolean DEFAULT false)
RETURNS void
LANGUAGE plpgsql
AS $$
BEGIN
    PERFORM set_config('app.user_id', COALESCE(p_user_id::text, ''), true);
    PERFORM set_config('app.is_admin', p_is_admin::text, true);
END;
$$;

REVOKE ALL ON FUNCTION fincheck.set_request_context(uuid, boolean) FROM PUBLIC;

CREATE TABLE IF NOT EXISTS fincheck.users (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    google_subject text NOT NULL UNIQUE,
    email text NOT NULL,
    email_normalized text GENERATED ALWAYS AS (lower(trim(email))) STORED UNIQUE,
    display_name text NOT NULL DEFAULT '',
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'blocked', 'disabled')),
    is_admin boolean NOT NULL DEFAULT false,
    activated_at timestamptz NOT NULL DEFAULT now(),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS fincheck.access_attempts (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    google_subject text,
    email_normalized text,
    ip_hash text,
    succeeded boolean NOT NULL,
    attempted_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS fincheck.user_profiles (
    user_id uuid PRIMARY KEY REFERENCES fincheck.users(id) ON DELETE CASCADE,
    currency char(3) NOT NULL DEFAULT 'ARS',
    timezone text NOT NULL DEFAULT 'America/Argentina/Buenos_Aires',
    locale text NOT NULL DEFAULT 'es_AR',
    onboarding_completed_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS fincheck.onboarding_steps (
    user_id uuid NOT NULL REFERENCES fincheck.users(id) ON DELETE CASCADE,
    step_key text NOT NULL,
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'completed', 'skipped')),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, step_key)
);

CREATE OR REPLACE FUNCTION fincheck.activate_user(
    p_google_subject text,
    p_email text,
    p_display_name text DEFAULT ''
)
RETURNS uuid
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = fincheck, pg_temp
AS $$
DECLARE
    v_user_id uuid;
BEGIN
    IF trim(COALESCE(p_google_subject, '')) = '' OR trim(COALESCE(p_email, '')) = '' THEN
        RAISE EXCEPTION 'google subject and email are required';
    END IF;

    INSERT INTO fincheck.users (google_subject, email, display_name)
    VALUES (trim(p_google_subject), lower(trim(p_email)), trim(COALESCE(p_display_name, '')))
    ON CONFLICT (google_subject) DO UPDATE
        SET email = EXCLUDED.email,
            display_name = CASE
                WHEN EXCLUDED.display_name <> '' THEN EXCLUDED.display_name
                ELSE fincheck.users.display_name
            END,
            updated_at = now()
    RETURNING id INTO v_user_id;

    INSERT INTO fincheck.user_profiles (user_id)
    VALUES (v_user_id)
    ON CONFLICT (user_id) DO NOTHING;

    INSERT INTO fincheck.onboarding_steps (user_id, step_key)
    SELECT v_user_id, step_key
    FROM unnest(ARRAY[
        'confirm_profile', 'first_transaction', 'upload_statement',
        'income', 'fixed_expenses', 'connect_gmail',
        'connect_mercadopago', 'join_group', 'tutorial'
    ]) AS step_key
    ON CONFLICT (user_id, step_key) DO NOTHING;

    RETURN v_user_id;
END;
$$;

REVOKE ALL ON FUNCTION fincheck.activate_user(text, text, text) FROM PUBLIC;

CREATE OR REPLACE FUNCTION fincheck.record_access_attempt(
    p_google_subject text,
    p_email_normalized text,
    p_ip_hash text,
    p_succeeded boolean
)
RETURNS void
LANGUAGE sql
SECURITY DEFINER
SET search_path = fincheck, pg_temp
AS $$
    INSERT INTO fincheck.access_attempts (
        google_subject, email_normalized, ip_hash, succeeded
    ) VALUES (
        NULLIF(trim(p_google_subject), ''),
        NULLIF(lower(trim(p_email_normalized)), ''),
        NULLIF(trim(p_ip_hash), ''),
        p_succeeded
    )
$$;

REVOKE ALL ON FUNCTION fincheck.record_access_attempt(text, text, text, boolean) FROM PUBLIC;

CREATE TABLE IF NOT EXISTS fincheck.categories (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid REFERENCES fincheck.users(id) ON DELETE CASCADE,
    name text NOT NULL,
    is_base boolean NOT NULL DEFAULT false,
    archived_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK ((is_base AND user_id IS NULL) OR (NOT is_base AND user_id IS NOT NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS categories_base_name_uq
    ON fincheck.categories (lower(name)) WHERE user_id IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS categories_user_name_uq
    ON fincheck.categories (user_id, lower(name)) WHERE user_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS fincheck.merchant_category_rules (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES fincheck.users(id) ON DELETE CASCADE,
    pattern text NOT NULL,
    category_id uuid NOT NULL REFERENCES fincheck.categories(id),
    times_used integer NOT NULL DEFAULT 0 CHECK (times_used >= 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, pattern)
);

CREATE OR REPLACE FUNCTION fincheck.validate_owned_or_base_category()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = fincheck, pg_temp
AS $$
BEGIN
    IF NEW.category_id IS NOT NULL AND NOT EXISTS (
        SELECT 1
        FROM fincheck.categories c
        WHERE c.id = NEW.category_id
          AND (c.user_id = NEW.user_id OR (c.user_id IS NULL AND c.is_base))
    ) THEN
        RAISE EXCEPTION 'category does not belong to user and is not base';
    END IF;
    RETURN NEW;
END;
$$;

REVOKE ALL ON FUNCTION fincheck.validate_owned_or_base_category() FROM PUBLIC;

CREATE TABLE IF NOT EXISTS fincheck.accounts (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES fincheck.users(id) ON DELETE CASCADE,
    kind text NOT NULL CHECK (kind IN ('cash', 'bank', 'wallet', 'credit_card', 'other')),
    provider text NOT NULL DEFAULT '',
    name text NOT NULL,
    currency char(3) NOT NULL DEFAULT 'ARS',
    external_ref text,
    archived_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, provider, external_ref),
    UNIQUE (id, user_id)
);

CREATE TABLE IF NOT EXISTS fincheck.cards (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES fincheck.users(id) ON DELETE CASCADE,
    account_id uuid REFERENCES fincheck.accounts(id),
    issuer text NOT NULL,
    network text NOT NULL,
    last4 char(4),
    holder_name text NOT NULL DEFAULT '',
    closing_day smallint CHECK (closing_day BETWEEN 1 AND 31),
    due_day smallint CHECK (due_day BETWEEN 1 AND 31),
    archived_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, issuer, network, last4),
    UNIQUE (id, user_id),
    FOREIGN KEY (account_id, user_id) REFERENCES fincheck.accounts(id, user_id)
);

CREATE TABLE IF NOT EXISTS fincheck.card_statements (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES fincheck.users(id) ON DELETE CASCADE,
    card_id uuid NOT NULL REFERENCES fincheck.cards(id),
    statement_ref text,
    period_start date,
    period_end date,
    closing_date date,
    due_date date,
    total_ars numeric(18,2),
    total_usd numeric(18,2),
    imported_at timestamptz NOT NULL DEFAULT now(),
    source_hash text,
    UNIQUE (user_id, card_id, statement_ref),
    UNIQUE (id, user_id),
    FOREIGN KEY (card_id, user_id) REFERENCES fincheck.cards(id, user_id)
);

CREATE TABLE IF NOT EXISTS fincheck.transactions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES fincheck.users(id) ON DELETE CASCADE,
    account_id uuid REFERENCES fincheck.accounts(id),
    card_id uuid REFERENCES fincheck.cards(id),
    statement_id uuid REFERENCES fincheck.card_statements(id),
    category_id uuid REFERENCES fincheck.categories(id),
    occurred_on date NOT NULL,
    posted_on date,
    description text NOT NULL,
    merchant_name text NOT NULL DEFAULT '',
    amount numeric(18,2) NOT NULL,
    currency char(3) NOT NULL DEFAULT 'ARS',
    direction text NOT NULL CHECK (direction IN ('expense', 'income', 'transfer')),
    source text NOT NULL DEFAULT 'manual',
    source_ref text,
    deleted_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, source, source_ref),
    UNIQUE (id, user_id),
    FOREIGN KEY (account_id, user_id) REFERENCES fincheck.accounts(id, user_id),
    FOREIGN KEY (card_id, user_id) REFERENCES fincheck.cards(id, user_id),
    FOREIGN KEY (statement_id, user_id) REFERENCES fincheck.card_statements(id, user_id)
);
CREATE INDEX IF NOT EXISTS transactions_user_date_idx
    ON fincheck.transactions (user_id, occurred_on DESC) WHERE deleted_at IS NULL;
CREATE INDEX IF NOT EXISTS transactions_merchant_trgm_idx
    ON fincheck.transactions USING gin (merchant_name gin_trgm_ops);

CREATE TABLE IF NOT EXISTS fincheck.transaction_installments (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES fincheck.users(id) ON DELETE CASCADE,
    transaction_id uuid NOT NULL REFERENCES fincheck.transactions(id) ON DELETE CASCADE,
    installment_number integer NOT NULL CHECK (installment_number > 0),
    installment_count integer NOT NULL CHECK (installment_count >= installment_number),
    amount numeric(18,2) NOT NULL,
    due_period date NOT NULL,
    UNIQUE (transaction_id, installment_number),
    FOREIGN KEY (transaction_id, user_id) REFERENCES fincheck.transactions(id, user_id)
);

CREATE TABLE IF NOT EXISTS fincheck.recurrence_rules (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES fincheck.users(id) ON DELETE CASCADE,
    description text NOT NULL,
    category_id uuid REFERENCES fincheck.categories(id),
    amount numeric(18,2) NOT NULL,
    currency char(3) NOT NULL DEFAULT 'ARS',
    cadence text NOT NULL CHECK (cadence IN ('monthly', 'fixed_installments')),
    starts_on date NOT NULL,
    occurrence_count integer CHECK (occurrence_count > 0),
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'archived')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

DO $$
DECLARE
    v_table text;
BEGIN
    FOREACH v_table IN ARRAY ARRAY[
        'merchant_category_rules', 'transactions', 'recurrence_rules'
    ] LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS validate_category_owner ON fincheck.%I', v_table);
        EXECUTE format(
            'CREATE TRIGGER validate_category_owner BEFORE INSERT OR UPDATE OF user_id, category_id '
            'ON fincheck.%I FOR EACH ROW EXECUTE FUNCTION fincheck.validate_owned_or_base_category()',
            v_table
        );
    END LOOP;
END $$;

CREATE TABLE IF NOT EXISTS fincheck.projection_overrides (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES fincheck.users(id) ON DELETE CASCADE,
    concept text NOT NULL,
    period date NOT NULL,
    amount numeric(18,2) NOT NULL,
    currency char(3) NOT NULL DEFAULT 'ARS',
    confirmed boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, concept, period, currency)
);

CREATE TABLE IF NOT EXISTS fincheck.oauth_connections (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES fincheck.users(id) ON DELETE CASCADE,
    provider text NOT NULL CHECK (provider IN ('gmail', 'mercadopago')),
    external_account_id text NOT NULL DEFAULT '',
    access_token_encrypted text NOT NULL,
    refresh_token_encrypted text NOT NULL,
    expires_at timestamptz,
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'reauth_required', 'revoked')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, provider, external_account_id)
);

CREATE TABLE IF NOT EXISTS fincheck.external_events (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES fincheck.users(id) ON DELETE CASCADE,
    provider text NOT NULL,
    external_account_id text NOT NULL DEFAULT '',
    external_event_id text NOT NULL,
    event_type text NOT NULL,
    occurred_at timestamptz,
    detected_at timestamptz NOT NULL DEFAULT now(),
    description text NOT NULL DEFAULT '',
    merchant_name text NOT NULL DEFAULT '',
    amount numeric(18,2),
    currency char(3) NOT NULL DEFAULT 'ARS',
    raw_payload jsonb NOT NULL DEFAULT '{}'::jsonb,
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'confirmed', 'ignored', 'linked', 'failed')),
    resolved_at timestamptz,
    UNIQUE (user_id, provider, external_account_id, external_event_id),
    UNIQUE (id, user_id)
);
CREATE INDEX IF NOT EXISTS external_events_pending_idx
    ON fincheck.external_events (user_id, detected_at DESC) WHERE status = 'pending';

CREATE TABLE IF NOT EXISTS fincheck.external_event_links (
    event_id uuid PRIMARY KEY REFERENCES fincheck.external_events(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES fincheck.users(id) ON DELETE CASCADE,
    transaction_id uuid NOT NULL REFERENCES fincheck.transactions(id) ON DELETE CASCADE,
    linked_by uuid NOT NULL REFERENCES fincheck.users(id),
    link_method text NOT NULL CHECK (link_method IN ('exact', 'suggested', 'manual')),
    linked_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (event_id, user_id) REFERENCES fincheck.external_events(id, user_id) ON DELETE CASCADE,
    FOREIGN KEY (transaction_id, user_id) REFERENCES fincheck.transactions(id, user_id) ON DELETE CASCADE,
    CHECK (linked_by = user_id)
);

CREATE TABLE IF NOT EXISTS fincheck.dedup_candidates (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES fincheck.users(id) ON DELETE CASCADE,
    event_id uuid NOT NULL REFERENCES fincheck.external_events(id) ON DELETE CASCADE,
    transaction_id uuid NOT NULL REFERENCES fincheck.transactions(id) ON DELETE CASCADE,
    score numeric(5,4) NOT NULL CHECK (score BETWEEN 0 AND 1),
    reasons jsonb NOT NULL DEFAULT '{}'::jsonb,
    decision text NOT NULL DEFAULT 'pending' CHECK (decision IN ('pending', 'linked', 'dismissed')),
    decided_by uuid REFERENCES fincheck.users(id),
    decided_at timestamptz,
    UNIQUE (event_id, transaction_id),
    FOREIGN KEY (event_id, user_id) REFERENCES fincheck.external_events(id, user_id) ON DELETE CASCADE,
    FOREIGN KEY (transaction_id, user_id) REFERENCES fincheck.transactions(id, user_id) ON DELETE CASCADE,
    CHECK (decided_by IS NULL OR decided_by = user_id)
);

CREATE TABLE IF NOT EXISTS fincheck.groups (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name text NOT NULL,
    created_by uuid NOT NULL REFERENCES fincheck.users(id),
    archived_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS fincheck.group_members (
    group_id uuid NOT NULL REFERENCES fincheck.groups(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES fincheck.users(id) ON DELETE CASCADE,
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'invited', 'left')),
    joined_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (group_id, user_id)
);

CREATE TABLE IF NOT EXISTS fincheck.shared_expenses (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    group_id uuid NOT NULL REFERENCES fincheck.groups(id),
    description text NOT NULL,
    category text NOT NULL DEFAULT '',
    occurred_on date NOT NULL,
    amount numeric(18,2) NOT NULL CHECK (amount >= 0),
    currency char(3) NOT NULL DEFAULT 'ARS',
    paid_by uuid NOT NULL REFERENCES fincheck.users(id),
    split_mode text NOT NULL CHECK (split_mode IN ('equal', 'exact', 'percentage')),
    created_by uuid NOT NULL REFERENCES fincheck.users(id),
    deleted_at timestamptz,
    version integer NOT NULL DEFAULT 1 CHECK (version > 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS fincheck.shared_expense_participants (
    expense_id uuid NOT NULL REFERENCES fincheck.shared_expenses(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES fincheck.users(id),
    share_amount numeric(18,2) NOT NULL CHECK (share_amount >= 0),
    share_percentage numeric(7,4) CHECK (share_percentage BETWEEN 0 AND 100),
    PRIMARY KEY (expense_id, user_id)
);

CREATE TABLE IF NOT EXISTS fincheck.shared_settlements (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    group_id uuid NOT NULL REFERENCES fincheck.groups(id),
    paid_by uuid NOT NULL REFERENCES fincheck.users(id),
    paid_to uuid NOT NULL REFERENCES fincheck.users(id),
    amount numeric(18,2) NOT NULL CHECK (amount > 0),
    currency char(3) NOT NULL DEFAULT 'ARS',
    occurred_on date NOT NULL,
    created_by uuid NOT NULL REFERENCES fincheck.users(id),
    deleted_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK (paid_by <> paid_to)
);

CREATE OR REPLACE FUNCTION fincheck.validate_shared_members()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = fincheck, pg_temp
AS $$
DECLARE
    v_group_id uuid;
    v_user_ids uuid[];
    v_user_id uuid;
BEGIN
    IF TG_TABLE_NAME = 'shared_expenses' THEN
        v_group_id := NEW.group_id;
        v_user_ids := ARRAY[NEW.paid_by, NEW.created_by];
    ELSIF TG_TABLE_NAME = 'shared_settlements' THEN
        v_group_id := NEW.group_id;
        v_user_ids := ARRAY[NEW.paid_by, NEW.paid_to, NEW.created_by];
    ELSE
        SELECT e.group_id INTO v_group_id
        FROM fincheck.shared_expenses e
        WHERE e.id = NEW.expense_id;
        v_user_ids := ARRAY[NEW.user_id];
    END IF;

    FOREACH v_user_id IN ARRAY v_user_ids LOOP
        IF NOT EXISTS (
            SELECT 1 FROM fincheck.group_members gm
            WHERE gm.group_id = v_group_id
              AND gm.user_id = v_user_id
              AND gm.status = 'active'
        ) THEN
            RAISE EXCEPTION 'shared record references a non-active group member';
        END IF;
    END LOOP;
    RETURN NEW;
END;
$$;

REVOKE ALL ON FUNCTION fincheck.validate_shared_members() FROM PUBLIC;

DO $$
DECLARE
    v_table text;
BEGIN
    FOREACH v_table IN ARRAY ARRAY[
        'shared_expenses', 'shared_expense_participants', 'shared_settlements'
    ] LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS validate_shared_members ON fincheck.%I', v_table);
        EXECUTE format(
            'CREATE TRIGGER validate_shared_members BEFORE INSERT OR UPDATE ON fincheck.%I '
            'FOR EACH ROW EXECUTE FUNCTION fincheck.validate_shared_members()', v_table
        );
    END LOOP;
END $$;

CREATE TABLE IF NOT EXISTS fincheck.notifications (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES fincheck.users(id) ON DELETE CASCADE,
    kind text NOT NULL,
    title text NOT NULL,
    body text NOT NULL,
    payload jsonb NOT NULL DEFAULT '{}'::jsonb,
    read_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS fincheck.audit_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    actor_user_id uuid REFERENCES fincheck.users(id),
    owner_user_id uuid REFERENCES fincheck.users(id),
    group_id uuid REFERENCES fincheck.groups(id),
    entity_type text NOT NULL,
    entity_id text NOT NULL,
    action text NOT NULL,
    before_data jsonb,
    after_data jsonb,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    CHECK (owner_user_id IS NOT NULL OR group_id IS NOT NULL)
);

CREATE OR REPLACE FUNCTION fincheck.prevent_audit_mutation()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION 'audit_events is append-only';
END;
$$;

DROP TRIGGER IF EXISTS audit_events_append_only ON fincheck.audit_events;
CREATE TRIGGER audit_events_append_only
BEFORE UPDATE OR DELETE ON fincheck.audit_events
FOR EACH ROW EXECUTE FUNCTION fincheck.prevent_audit_mutation();

REVOKE INSERT, UPDATE, DELETE ON fincheck.audit_events FROM PUBLIC;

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
    END IF;

    -- El historial prueba que una conexión cambió, pero no duplica secretos
    -- ni payloads externos potencialmente sensibles en otra tabla.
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

DO $$
DECLARE
    v_table text;
BEGIN
    FOREACH v_table IN ARRAY ARRAY[
        'transactions', 'transaction_installments', 'recurrence_rules',
        'projection_overrides', 'external_events', 'external_event_links',
        'dedup_candidates', 'groups', 'group_members', 'shared_expenses',
        'shared_expense_participants', 'shared_settlements', 'oauth_connections'
    ] LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS audit_change ON fincheck.%I', v_table);
        EXECUTE format(
            'CREATE TRIGGER audit_change AFTER INSERT OR UPDATE OR DELETE ON fincheck.%I '
            'FOR EACH ROW EXECUTE FUNCTION fincheck.audit_row_change()', v_table
        );
    END LOOP;
END $$;

CREATE OR REPLACE FUNCTION fincheck.is_group_member(p_group_id uuid)
RETURNS boolean
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = fincheck, pg_temp
AS $$
    SELECT EXISTS (
        SELECT 1 FROM fincheck.group_members gm
        WHERE gm.group_id = p_group_id
          AND gm.user_id = fincheck.current_user_id()
          AND gm.status = 'active'
    )
$$;

REVOKE ALL ON FUNCTION fincheck.is_group_member(uuid) FROM PUBLIC;

DO $$
DECLARE
    v_table text;
BEGIN
    FOREACH v_table IN ARRAY ARRAY[
        'users', 'access_attempts', 'user_profiles', 'onboarding_steps', 'categories',
        'merchant_category_rules', 'accounts', 'cards', 'card_statements',
        'transactions', 'transaction_installments', 'recurrence_rules',
        'projection_overrides', 'oauth_connections', 'external_events',
        'external_event_links', 'dedup_candidates', 'groups', 'group_members',
        'shared_expenses', 'shared_expense_participants', 'shared_settlements',
        'notifications', 'audit_events'
    ] LOOP
        EXECUTE format('ALTER TABLE fincheck.%I ENABLE ROW LEVEL SECURITY', v_table);
        EXECUTE format('ALTER TABLE fincheck.%I FORCE ROW LEVEL SECURITY', v_table);
    END LOOP;
END $$;

CREATE POLICY users_self_read ON fincheck.users FOR SELECT
    USING (id = fincheck.current_user_id() OR fincheck.current_is_admin());
CREATE POLICY users_self_update ON fincheck.users FOR UPDATE
    USING (id = fincheck.current_user_id()) WITH CHECK (id = fincheck.current_user_id());
CREATE POLICY access_attempts_admin_read ON fincheck.access_attempts FOR SELECT
    USING (fincheck.current_is_admin());

CREATE POLICY profiles_owner_all ON fincheck.user_profiles FOR ALL
    USING (user_id = fincheck.current_user_id()) WITH CHECK (user_id = fincheck.current_user_id());
CREATE POLICY onboarding_owner_all ON fincheck.onboarding_steps FOR ALL
    USING (user_id = fincheck.current_user_id()) WITH CHECK (user_id = fincheck.current_user_id());
CREATE POLICY categories_read ON fincheck.categories FOR SELECT
    USING (user_id IS NULL OR user_id = fincheck.current_user_id());
CREATE POLICY categories_owner_write ON fincheck.categories FOR ALL
    USING (user_id = fincheck.current_user_id()) WITH CHECK (user_id = fincheck.current_user_id());

DO $$
DECLARE
    v_table text;
BEGIN
    FOREACH v_table IN ARRAY ARRAY[
        'merchant_category_rules', 'accounts', 'cards', 'card_statements',
        'transactions', 'transaction_installments', 'recurrence_rules',
        'projection_overrides', 'oauth_connections', 'external_events',
        'dedup_candidates', 'notifications'
    ] LOOP
        EXECUTE format(
            'CREATE POLICY owner_all ON fincheck.%I FOR ALL '
            'USING (user_id = fincheck.current_user_id()) '
            'WITH CHECK (user_id = fincheck.current_user_id())', v_table
        );
    END LOOP;
END $$;

CREATE POLICY event_links_owner_all ON fincheck.external_event_links FOR ALL
    USING (EXISTS (
        SELECT 1 FROM fincheck.external_events e
        WHERE e.id = event_id AND e.user_id = fincheck.current_user_id()
    ))
    WITH CHECK (EXISTS (
        SELECT 1 FROM fincheck.external_events e
        WHERE e.id = event_id AND e.user_id = fincheck.current_user_id()
    ));

CREATE POLICY groups_members_all ON fincheck.groups FOR ALL
    USING (fincheck.is_group_member(id) OR created_by = fincheck.current_user_id())
    WITH CHECK (created_by = fincheck.current_user_id() OR fincheck.is_group_member(id));
CREATE POLICY group_members_members_all ON fincheck.group_members FOR ALL
    USING (fincheck.is_group_member(group_id) OR user_id = fincheck.current_user_id())
    WITH CHECK (fincheck.is_group_member(group_id) OR user_id = fincheck.current_user_id());
CREATE POLICY shared_expenses_members_all ON fincheck.shared_expenses FOR ALL
    USING (fincheck.is_group_member(group_id)) WITH CHECK (fincheck.is_group_member(group_id));
CREATE POLICY shared_participants_members_all ON fincheck.shared_expense_participants FOR ALL
    USING (EXISTS (
        SELECT 1 FROM fincheck.shared_expenses e
        WHERE e.id = expense_id AND fincheck.is_group_member(e.group_id)
    ))
    WITH CHECK (EXISTS (
        SELECT 1 FROM fincheck.shared_expenses e
        WHERE e.id = expense_id AND fincheck.is_group_member(e.group_id)
    ));
CREATE POLICY settlements_members_all ON fincheck.shared_settlements FOR ALL
    USING (fincheck.is_group_member(group_id)) WITH CHECK (fincheck.is_group_member(group_id));

CREATE POLICY audit_visible ON fincheck.audit_events FOR SELECT
    USING (
        owner_user_id = fincheck.current_user_id()
        OR (group_id IS NOT NULL AND fincheck.is_group_member(group_id))
    );
CREATE POLICY audit_insert_actor ON fincheck.audit_events FOR INSERT
    WITH CHECK (
        actor_user_id = fincheck.current_user_id()
        AND (
            owner_user_id = fincheck.current_user_id()
            OR group_id IS NOT NULL
        )
    );

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0001_fincheck_foundation')
ON CONFLICT (version) DO NOTHING;

COMMIT;
