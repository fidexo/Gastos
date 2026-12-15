import asyncio
from datetime import date

import pytest

import services.proyeccion_db as proyeccion_db
from services.proyeccion_db import ProyeccionNoDisponible, ProyeccionStore
from services.resumen_db import ResumenNoDisponible


USER = "user-a"


class _Ctx:
    def __init__(self, value): self.value = value
    async def __aenter__(self): return self.value
    async def __aexit__(self, *_args): return False


def _store(monkeypatch, baseline, cuotas=None):
    class ResumenFake:
        def __init__(self, _url): pass
        async def calcular_resumen(self, *_args): return baseline
        async def close(self): pass

    monkeypatch.setattr(proyeccion_db, "ResumenStore", ResumenFake)
    cur = type("Cur", (), {"execute": lambda self, *_a: _noop()})()
    store = ProyeccionStore.__new__(ProyeccionStore)
    store._database_url = "postgresql://fake"
    store._ensure_open = _noop
    store._cuota_por_red = lambda *_args: _value(cuotas or {})

    class Conn:
        def transaction(self): return _Ctx(self)
        def cursor(self): return _Ctx(cur)
    class Pool:
        def connection(self): return _Ctx(Conn())
    store._pool = Pool()
    return store


async def _noop(): pass
async def _value(value): return value


def test_cualquier_uuid_usa_el_mismo_motor(monkeypatch):
    baseline = {"resumen_parcial": False, "ingresos": 1000,
                "gastos_fijos": 200, "gastos_variable": 300}
    for uid in ("martin", "daniela"):
        filas = asyncio.run(_store(monkeypatch, baseline).calcular_proyeccion(
            uid, "ago-26", date(2026, 8, 1), 0, 0.02))
        assert filas[0]["saldo"] == 500


def test_rechaza_resumen_parcial(monkeypatch):
    store = _store(monkeypatch, {"resumen_parcial": True})
    with pytest.raises(ProyeccionNoDisponible, match="ingreso y un gasto fijo"):
        asyncio.run(store.calcular_proyeccion(USER, "ago-26", date(2026, 8, 1)))


def test_resumen_parcial_dice_que_falta(monkeypatch):
    store = _store(monkeypatch, {"resumen_parcial": True, "faltan_para_resumen": ["un ingreso"]})
    with pytest.raises(ProyeccionNoDisponible, match="falta cargar un ingreso en Mis Pagos"):
        asyncio.run(store.calcular_proyeccion(USER, "ago-26", date(2026, 8, 1)))


def test_propaga_corte_de_resumen(monkeypatch):
    class ResumenFake:
        def __init__(self, _url): pass
        async def calcular_resumen(self, *_args): raise ResumenNoDisponible("corte")
        async def close(self): pass
    monkeypatch.setattr(proyeccion_db, "ResumenStore", ResumenFake)
    store = ProyeccionStore.__new__(ProyeccionStore)
    store._database_url = "fake"
    with pytest.raises(ResumenNoDisponible):
        asyncio.run(store.calcular_proyeccion(USER, "jul-26", date(2026, 7, 1)))


def test_formula_agregada_no_inflaciona_cuotas_y_redes_son_dinamicas(monkeypatch):
    baseline = {"resumen_parcial": False, "ingresos": 1000,
                "gastos_fijos": 200, "gastos_variable": 500}
    cuotas = {
        ("AMEX", date(2026, 8, 1)): 100,
        ("AMEX", date(2026, 9, 1)): 50,
        ("VISA", date(2026, 9, 1)): 25,
    }
    filas = asyncio.run(_store(monkeypatch, baseline, cuotas).calcular_proyeccion(
        USER, "ago-26", date(2026, 8, 1), 1, 0.1))
    assert filas[0]["cuotas_comprometidas"] == {"amex": 100.0, "visa": 0.0}
    assert filas[1]["cuotas_comprometidas"] == {"amex": 50.0, "visa": 25.0}
    assert filas[1]["ingresos_total"] == pytest.approx(1100)
    assert filas[1]["fijos_total"] == pytest.approx(220)
    assert filas[1]["variable_total"] == 515
    assert "ingresos" not in filas[1] and "fijos" not in filas[1] and "variable" not in filas[1]


def test_saldo_acumulado_empieza_en_primer_mes_futuro(monkeypatch):
    baseline = {"resumen_parcial": False, "ingresos": 1000,
                "gastos_fijos": 200, "gastos_variable": 300}
    filas = asyncio.run(_store(monkeypatch, baseline).calcular_proyeccion(
        USER, "ago-26", date(2026, 8, 1), 2, 0))
    assert filas[0]["saldo_acumulado"] is None
    assert filas[1]["saldo_acumulado"] == filas[1]["saldo"]
    assert filas[2]["saldo_acumulado"] == filas[1]["saldo"] + filas[2]["saldo"]
