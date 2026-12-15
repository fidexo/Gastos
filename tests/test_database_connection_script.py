import pytest

from scripts.test_fincheck_database_connection import connection_parts


def test_session_pooler_template_becomes_custom_app_role():
    parts = connection_parts(
        "postgresql://postgres.abcdefghijklmnopqrst:[YOUR-PASSWORD]@"
        "aws-0-sa-east-1.pooler.supabase.com:5432/postgres"
    )
    assert parts == {
        "host": "aws-0-sa-east-1.pooler.supabase.com",
        "port": 5432,
        "dbname": "postgres",
        "user": "fincheck_app.abcdefghijklmnopqrst",
    }


def test_rejects_transaction_pooler_and_direct_connection():
    with pytest.raises(ValueError):
        connection_parts(
            "postgresql://postgres.abcdefghijklmnopqrst:x@"
            "aws-0-sa-east-1.pooler.supabase.com:6543/postgres"
        )
    with pytest.raises(ValueError):
        connection_parts(
            "postgresql://postgres:x@db.abcdefghijklmnopqrst.supabase.co:5432/postgres"
        )


def test_direct_template_uses_plain_custom_role():
    parts = connection_parts(
        "postgresql://postgres:[YOUR-PASSWORD]@"
        "db.abcdefghijklmnopqrst.supabase.co:5432/postgres",
        direct=True,
    )
    assert parts == {
        "host": "db.abcdefghijklmnopqrst.supabase.co",
        "port": 5432,
        "dbname": "postgres",
        "user": "fincheck_app",
    }
