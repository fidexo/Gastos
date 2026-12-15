BEGIN;
SET LOCAL ROLE fincheck_backend;

DO $$
DECLARE
    v_user_1 uuid;
    v_user_2 uuid;
    v_account_1 uuid;
    v_transaction_1 uuid;
    v_group uuid;
    v_expense uuid;
    v_count integer;
    v_is_admin boolean;
    v_status text;
    v_display_name text;
BEGIN
    v_user_1 := fincheck.activate_user(
        'smoke-google-1', 'smoke-1@example.test', 'Smoke One'
    );
    v_user_2 := fincheck.activate_user(
        'smoke-google-2', 'smoke-2@example.test', 'Smoke Two'
    );

    PERFORM fincheck.set_request_context(v_user_1, false);

    UPDATE fincheck.users
    SET display_name = 'Smoke One Updated',
        is_admin = true,
        status = 'blocked'
    WHERE id = v_user_1;

    SELECT is_admin, status, display_name
    INTO v_is_admin, v_status, v_display_name
    FROM fincheck.users
    WHERE id = v_user_1;

    IF v_is_admin OR v_status <> 'active' THEN
        RAISE EXCEPTION 'non-admin user changed own is_admin/status';
    END IF;
    IF v_display_name <> 'Smoke One Updated' THEN
        RAISE EXCEPTION 'non-sensitive self update was unexpectedly blocked';
    END IF;

    INSERT INTO fincheck.accounts (user_id, kind, name)
    VALUES (v_user_1, 'bank', 'Smoke account')
    RETURNING id INTO v_account_1;

    INSERT INTO fincheck.transactions (
        user_id, account_id, occurred_on, description, amount, direction
    ) VALUES (
        v_user_1, v_account_1, current_date, 'Private smoke transaction', 100, 'expense'
    ) RETURNING id INTO v_transaction_1;

    SELECT count(*) INTO v_count FROM fincheck.transactions;
    IF v_count <> 1 THEN
        RAISE EXCEPTION 'user 1 should see exactly one private transaction, got %', v_count;
    END IF;

    BEGIN
        INSERT INTO fincheck.audit_events (
            actor_user_id, owner_user_id, entity_type, entity_id, action
        ) VALUES (
            v_user_1, v_user_1, 'forged', 'forged', 'insert'
        );
        RAISE EXCEPTION 'backend role unexpectedly inserted audit data directly';
    EXCEPTION
        WHEN insufficient_privilege THEN NULL;
    END;

    PERFORM fincheck.set_request_context(v_user_2, false);

    SELECT count(*) INTO v_count FROM fincheck.transactions;
    IF v_count <> 0 THEN
        RAISE EXCEPTION 'user 2 can see user 1 private transaction';
    END IF;

    BEGIN
        INSERT INTO fincheck.transactions (
            user_id, account_id, occurred_on, description, amount, direction
        ) VALUES (
            v_user_2, v_account_1, current_date, 'Cross-owner attempt', 50, 'expense'
        );
        RAISE EXCEPTION 'cross-user account reference unexpectedly succeeded';
    EXCEPTION
        WHEN foreign_key_violation THEN NULL;
    END;

    PERFORM fincheck.set_request_context(v_user_1, false);

    INSERT INTO fincheck.groups (name, created_by)
    VALUES ('Smoke group', v_user_1)
    RETURNING id INTO v_group;

    INSERT INTO fincheck.group_members (group_id, user_id, status)
    VALUES (v_group, v_user_1, 'active');

    INSERT INTO fincheck.group_members (group_id, user_id, status)
    VALUES (v_group, v_user_2, 'active');

    INSERT INTO fincheck.shared_expenses (
        group_id, description, occurred_on, amount, paid_by, split_mode, created_by
    ) VALUES (
        v_group, 'Shared smoke expense', current_date, 200,
        v_user_1, 'equal', v_user_1
    ) RETURNING id INTO v_expense;

    INSERT INTO fincheck.shared_expense_participants (expense_id, user_id, share_amount)
    VALUES
        (v_expense, v_user_1, 100),
        (v_expense, v_user_2, 100);

    PERFORM fincheck.set_request_context(v_user_2, false);

    SELECT count(*) INTO v_count
    FROM fincheck.shared_expenses
    WHERE id = v_expense;
    IF v_count <> 1 THEN
        RAISE EXCEPTION 'user 2 cannot see shared group expense';
    END IF;

    UPDATE fincheck.shared_expenses
    SET description = 'Edited by smoke user 2', version = version + 1
    WHERE id = v_expense;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'user 2 cannot edit shared group expense';
    END IF;

    PERFORM fincheck.set_request_context(v_user_2, true);
    SELECT count(*) INTO v_count FROM fincheck.transactions;
    IF v_count <> 0 THEN
        RAISE EXCEPTION 'admin metadata access leaked another user private finance';
    END IF;
END $$;

RESET ROLE;
ROLLBACK;

SELECT
    CASE
        WHEN count(*) = 0 THEN 'OK - RLS smoke test passed and rolled back'
        ELSE 'REVIEW - smoke users remained after rollback'
    END AS result
FROM fincheck.users
WHERE google_subject IN ('smoke-google-1', 'smoke-google-2');
