"""DetectedMovementsStore.importar_historico -- carga legacy idempotente: no
pisa una detección ya creada en vivo (mismo user_id+external_id)."""
import asyncio
from datetime import date

from services.detected_movements_db import DetectedMovementsStore


def _store(rowcount):
    store = DetectedMovementsStore.__new__(DetectedMovementsStore)
    sqls = []

    async def _noop():
        return None

    class Cur:
        def __init__(self):
            self.rowcount = None

        async def execute(self, sql, params=None):
            sqls.append((sql, params))
            self.rowcount = rowcount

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


FILA = {
    "external_id": "mp-123", "source": "MP", "movement_type": "gasto", "detail": "KIOSCO",
    "amount": 1500.0, "status": "CARGADO", "detected_at": date(2026, 8, 5),
    "occurred_on": date(2026, 8, 4), "installments": 0, "installment_number": None,
}


def test_inserta_con_contexto_sin_pisar_y_normaliza_cuotas():
    store, sqls = _store(rowcount=1)

    assert asyncio.run(store.importar_historico(user_id="u1", fila=FILA)) is True
    assert "set_request_context" in sqls[0][0]
    sql, params = sqls[1]
    assert "ON CONFLICT (user_id, external_id) DO NOTHING" in sql
    assert params[:3] == ("u1", "mp-123", "MP")
    # Opcionales vacíos van como "" (NULLIF en SQL) y las cuotas nunca bajan de 1.
    assert params[10:12] == ("", "")
    assert params[15:17] == (1, 1)


def test_fila_ya_existente_devuelve_false():
    store, _ = _store(rowcount=0)

    assert asyncio.run(store.importar_historico(user_id="u1", fila=FILA)) is False
