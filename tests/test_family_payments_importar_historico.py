"""FamilyPaymentsStore.importar_historico -- carga legacy idempotente: una
fila ya importada (mismo user_id+source_ref) no se pisa ni se duplica."""
import asyncio
from datetime import date

from services.family_payments_db import FamilyPaymentsStore


def _store(rowcount):
    store = FamilyPaymentsStore.__new__(FamilyPaymentsStore)
    sqls = []

    async def _noop():
        return None

    class Cur:
        def __init__(self):
            self.rowcount = None

        async def execute(self, sql, params=None):
            sqls.append((sql, params))
            self.rowcount = rowcount

        async def fetchone(self):
            return {"id": "p1", "insertado": False}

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


KWARGS = dict(user_id="u1", source_ref="legacy:7", occurred_on=date(2026, 8, 5), period="ago-26",
              quien="Martin", concepto="expensas", amount=50000.0, tipo="pago_propio")


def test_inserta_con_contexto_y_on_conflict_do_nothing():
    store, sqls = _store(rowcount=1)

    assert asyncio.run(store.importar_historico(**KWARGS)) is True
    assert "set_request_context" in sqls[0][0]
    sql, params = sqls[1]
    assert "ON CONFLICT (user_id, source_ref) DO NOTHING" in sql
    assert params == ("u1", "legacy:7", date(2026, 8, 5), "ago-26", "Martin", "expensas", 50000.0, "pago_propio", "")


def test_fila_ya_importada_devuelve_false():
    store, _ = _store(rowcount=0)

    assert asyncio.run(store.importar_historico(**KWARGS)) is False


def test_upsert_pago_saca_de_la_papelera_al_registrar_de_nuevo():
    """11-dic-26: vincular -> reabrir -> vincular reusa `propio:vinculo:<id>`;
    el ON CONFLICT tiene que restaurar la fila, no dejarla en la papelera."""
    store, sqls = _store(rowcount=1)

    asyncio.run(store.upsert_pago(**KWARGS))

    sql = sqls[1][0]
    assert "ON CONFLICT (user_id, source_ref) DO UPDATE" in sql
    assert "deleted_at = NULL" in sql.split("DO UPDATE", 1)[1]
