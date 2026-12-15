from datetime import date

import asyncio
from unittest.mock import AsyncMock

from services.cuotas_db import CuotasStore, _armar_cuotas, _armar_eje_meses, _armar_vencimientos


def test_cuotas_calzan_con_el_shape_del_frontend_y_absorben_redondeo():
    filas = [
        {"transaction_id": "tx-1", "description": "NOTEBOOK /3", "network": "VISA",
         "etiqueta": "BNA VISA", "amount": 10000.01, "due_period": date(2026, 8, 1)},
        {"transaction_id": "tx-1", "description": "NOTEBOOK /3", "network": "VISA",
         "etiqueta": "BNA VISA", "amount": 10000, "due_period": date(2026, 9, 1)},
        {"transaction_id": "tx-1", "description": "NOTEBOOK /3", "network": "VISA",
         "etiqueta": "BNA VISA", "amount": 10000, "due_period": date(2026, 10, 1)},
    ]

    # "t" viene de la etiqueta (nickname/issuer+network), no de la red pelada
    # -- 2-sep-26, distinguir tarjetas del mismo network entre usuarios.
    assert _armar_cuotas(filas) == [{
        "n": "NOTEBOOK /3", "t": "BNA VISA", "m": 10000,
        "ini": 2026 * 12 + 7, "fin": 2026 * 12 + 9,
    }]


def test_armar_cuotas_descarta_monto_cero_y_sin_fechas_y_ordena_varias_compras():
    """Auditoría de cobertura 31-oct-26: solo había un caso de una compra."""
    def fila(tx, desc, monto, periodo):
        return {"transaction_id": tx, "description": desc, "etiqueta": "BNA VISA",
                "amount": monto, "due_period": periodo}

    filas = [
        fila("tx-b", "HELADERA /2", 5000, date(2026, 9, 1)),
        fila("tx-b", "HELADERA /2", 5000, date(2026, 10, 1)),
        fila("tx-a", "TV /2", 3000, date(2026, 8, 1)),
        fila("tx-a", "TV /2", 3000, date(2026, 9, 1)),
        fila("tx-cero", "AJUSTE", 0, date(2026, 8, 1)),       # monto 0: se descarta
        fila("tx-sin-fecha", "ROTA", 100, None),               # sin due_period válido
    ]

    assert _armar_cuotas(filas) == [
        {"n": "TV /2", "t": "BNA VISA", "m": 3000, "ini": 2026 * 12 + 7, "fin": 2026 * 12 + 8},
        {"n": "HELADERA /2", "t": "BNA VISA", "m": 5000, "ini": 2026 * 12 + 8, "fin": 2026 * 12 + 9},
    ]


def test_eje_meses_es_contiguo_y_parsea_sept_con_parse_fecha():
    filas = [
        {"due_period": "ago-26"},
        {"due_period": "sept-26"},
        {"due_period": "2026-10-01"},
    ]
    assert _armar_eje_meses(filas) == ["ago-26", "sep-26", "oct-26"]


def test_vencimientos_conservan_el_shape_actual():
    assert _armar_vencimientos([{
        "network": "MC", "etiqueta": "BNA MC", "due_date": date(2026, 9, 8),
        "total_ars": 123456.4, "statement_ref": "Vencimiento sep-26",
    }]) == [{
        "tarjeta": "BNA MC", "fecha": "2026-09-08", "monto": 123456,
        "desc": "Vencimiento sep-26",
    }]


def test_aviso_cuotas_lee_inicio_y_fin_desde_postgres():
    store = CuotasStore.__new__(CuotasStore)
    store._ensure_open = AsyncMock()
    cur = AsyncMock()
    cur.fetchall = AsyncMock(return_value=[{
        "nombre": "NOTEBOOK /3", "monto": 10000,
        "inicio": date(2026, 8, 1), "mes_fin": date(2026, 10, 1),
    }])

    class Ctx:
        def __init__(self, value): self.value = value
        async def __aenter__(self): return self.value
        async def __aexit__(self, *_args): return False

    class Conn:
        def transaction(self): return Ctx(None)
        def cursor(self): return Ctx(cur)

    class Pool:
        def connection(self): return Ctx(Conn())

    store._pool = Pool()
    resultado = asyncio.run(store.listar_cuotas_para_aviso("user-id"))

    epoch = date(1899, 12, 30)
    assert resultado == [{
        "nombre": "NOTEBOOK /3", "monto": 10000.0,
        "inicio": (date(2026, 8, 1) - epoch).days,
        "mes_fin": (date(2026, 10, 1) - epoch).days,
    }]
    sql, params = cur.execute.await_args_list[1].args
    assert "min(i.due_period) AS inicio" in sql
    assert "max(i.due_period) AS mes_fin" in sql
    assert params == ("user-id",)
