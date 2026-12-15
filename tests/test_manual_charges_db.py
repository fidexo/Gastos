import asyncio
from decimal import Decimal
from unittest.mock import AsyncMock

from services.manual_charges_db import ManualChargesStore, monto_como_sheets, normalizar_concepto


MARTIN_UID = "41bfbfa0-6f02-5c97-82b9-39c7f5a1de14"


def _store_con_filas(filas):
    store = ManualChargesStore.__new__(ManualChargesStore)
    store._ensure_open = AsyncMock()
    cur = AsyncMock()
    cur.execute = AsyncMock()
    cur.fetchall = AsyncMock(return_value=filas)

    class Ctx:
        def __init__(self, value):
            self.value = value

        async def __aenter__(self):
            return self.value

        async def __aexit__(self, *args):
            return False

    class Conn:
        def transaction(self):
            return Ctx(self)

        def cursor(self):
            return Ctx(cur)

    class Pool:
        def connection(self):
            return Ctx(Conn())

    store._pool = Pool()
    return store, cur


def test_leer_estados_hace_una_query_y_devuelve_mapa_por_concepto():
    store, cur = _store_con_filas([
        {"concept": "sueldo", "period": "ago-26", "amount": Decimal("123.00"),
         "confirmed": True},
    ])

    resultado = asyncio.run(store.leer_estados(
        user_id=MARTIN_UID, concepts=["sueldo", "depto"], period="ago-26"))

    assert resultado["sueldo"]["confirmed"] is True
    assert cur.execute.await_count == 2
    assert cur.execute.call_args_list[1].args[1] == (
        MARTIN_UID, "ago-26", ["sueldo", "depto"])


def test_leer_estados_vacio_no_abre_pool():
    store, cur = _store_con_filas([])
    assert asyncio.run(store.leer_estados(
        user_id=MARTIN_UID, concepts=[], period="ago-26")) == {}
    store._ensure_open.assert_not_awaited()
    cur.execute.assert_not_awaited()


def test_monto_conserva_shape_entero_y_redondeo_de_sheets():
    assert monto_como_sheets(Decimal("125000.00")) == 125000
    assert monto_como_sheets(Decimal("1.60")) == 2


def test_concepto_se_normaliza_sin_distinguir_mayusculas_ni_espacios():
    assert normalizar_concepto("  Tarjeta MP ") == "tarjeta mp"


def test_leer_estados_normaliza_entrada_y_salida():
    store, cur = _store_con_filas([{
        "concept": "Tarjeta MP", "period": "sep-26", "amount": Decimal("3490"),
        "confirmed": True,
    }])
    resultado = asyncio.run(store.leer_estados(
        user_id=MARTIN_UID, concepts=[" Tarjeta MP ", "tarjeta mp"], period="sep-26"))
    assert list(resultado) == ["tarjeta mp"]
    assert cur.execute.call_args_list[1].args[1] == (MARTIN_UID, "sep-26", ["tarjeta mp"])
