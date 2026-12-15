"""Contrato del Release N para external_ref por usuario.

0037 agrega el arbitro nuevo sin retirar el indice legado. El codigo puede
desplegarse solo despues de verificar que ese indice existe y es valido.
"""
import asyncio
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock

from services.personal_data_db import PersonalDataStore


MIGRATION = (
    Path(__file__).parents[1]
    / "db"
    / "migrations"
    / "0037_transactions_user_source_external_ref_index.sql"
)


class _Ctx:
    def __init__(self, value):
        self.value = value

    async def __aenter__(self):
        return self.value

    async def __aexit__(self, *_args):
        return False


def _store_con_cursor():
    store = PersonalDataStore.__new__(PersonalDataStore)
    store._ensure_open = AsyncMock()
    cur = AsyncMock()
    cur.fetchone = AsyncMock(return_value={"id": "tx-id", "inserted": True})

    class _Conn:
        def transaction(self):
            return _Ctx(None)

        def cursor(self):
            return _Ctx(cur)

    class _Pool:
        def connection(self):
            return _Ctx(_Conn())

    store._pool = _Pool()
    return store, cur


def _upsert(store, *, external_ref):
    return asyncio.run(store.upsert_transaccion(
        user_id="41bfbfa0-6f02-5c97-82b9-39c7f5a1de14",
        source="gastos_tc",
        source_ref="42",
        occurred_on=date(2026, 8, 1),
        description="Consumo",
        monto_con_signo=100,
        external_ref=external_ref,
    ))


def test_0037_es_aditiva_transaccional_y_no_retira_indice_legado():
    sql = MIGRATION.read_text(encoding="utf-8")

    assert sql.lstrip().startswith("BEGIN;")
    assert sql.rstrip().endswith("COMMIT;")
    assert "transactions_user_source_external_ref_uq" in sql
    assert "ON fincheck.transactions (user_id, source, external_ref)" in sql
    assert "WHERE source IS NOT NULL AND external_ref IS NOT NULL" in sql
    assert "0037_transactions_user_source_external_ref_index" in sql
    assert "DROP INDEX" not in sql.upper()
    assert "transactions_source_external_ref_uq" not in sql


def test_upsert_con_external_ref_usa_identidad_acotada_al_usuario():
    store, cur = _store_con_cursor()

    assert _upsert(store, external_ref="pdf-bna-visa-7101-0001") == "tx-id"

    sql = cur.execute.await_args_list[1].args[0]
    assert (
        "ON CONFLICT (user_id, source, external_ref) "
        "WHERE source IS NOT NULL AND external_ref IS NOT NULL DO UPDATE"
    ) in " ".join(sql.split())
    assert "user_id = EXCLUDED.user_id" not in sql


def test_upsert_sin_external_ref_conserva_identidad_historica_por_fila():
    store, cur = _store_con_cursor()

    assert _upsert(store, external_ref=None) == "tx-id"

    sql = " ".join(cur.execute.await_args_list[1].args[0].split())
    assert "ON CONFLICT (user_id, source, source_ref) DO UPDATE" in sql
