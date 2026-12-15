"""PersonalDataStore.listar_transacciones: la marca `reemplazado_por_resumen`
de la Papelera (24-nov-26) se calcula en SQL. Sin Postgres local, este test
fija las condiciones del match (mismo criterio que
pdf_estado_cuenta._resolver_contra_mails_bna) y que solo se pide en la
Papelera; la consulta se validó una vez contra producción en solo lectura."""
import asyncio

from services.personal_data_db import PersonalDataStore


def _store():
    store = PersonalDataStore.__new__(PersonalDataStore)
    sqls = []

    async def _noop():
        return None

    class Cur:
        async def execute(self, sql, params=None):
            sqls.append(sql)

        async def fetchall(self):
            return []

    class Ctx:
        def __init__(self, value):
            self.value = value

        async def __aenter__(self):
            return self.value

        async def __aexit__(self, *a):
            return False

    class Conn:
        def transaction(self):
            return Ctx(None)

        def cursor(self):
            return Ctx(Cur())

    class Pool:
        def connection(self):
            return Ctx(Conn())

    store._ensure_open = _noop
    store._pool = Pool()
    return store, sqls


def test_papelera_calcula_reemplazado_con_el_criterio_del_match():
    store, sqls = _store()
    asyncio.run(store.listar_transacciones("u1", sources=["mails_bna"], eliminadas=True))
    sql = " ".join(sqls[-1].split())

    assert "AS reemplazado_por_resumen" in sql
    assert "t.source IN ('mails_bna', 'mails_santander')" in sql
    assert "p.source IN ('gastos_tc', 'sheets_gastos_tc')" in sql
    assert "p.deleted_at IS NULL" in sql
    assert "date_trunc('month', p.occurred_on) = date_trunc('month', t.occurred_on)" in sql
    assert "abs(p.amount - t.amount) <= 1" in sql
    assert "strpos(lower(p.description), lower(t.description)) > 0" in sql
    assert "strpos(lower(t.description), lower(p.description)) > 0" in sql


def test_fuera_de_la_papelera_no_se_calcula():
    store, sqls = _store()
    asyncio.run(store.listar_transacciones("u1", sources=["mails_bna"], eliminadas=False))

    assert "reemplazado_por_resumen" not in sqls[-1]
