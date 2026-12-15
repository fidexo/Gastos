"""
tests/test_categorias_db.py — services/categorias_db.py::CategoriasStore.

Bloque 2 de la migración completa a Postgres (ver artifact "Ruta a
Postgres", 18-ago-26, y Skills/fincheck-supabase-migration/SKILL.md):
segunda tajada después de RESUMEN. Match exacto de categoría, verificado
contra ago-26 real vía MCP -- confirmó y resolvió un gap material
(imputación de mes en GASTOS BOT, ver services/resumen_db.py y
scripts/fix_gastos_bot_mes_imputado.py). El gap de compras en cuotas
(`transaction_installments`) se investigó pero el intento de arreglo se
revirtió por sobre-contar -- ver docstring del módulo.

No usa un pool real -- se monkeypatchea el cursor para no depender de
DATABASE_URL local.

Correr: pytest tests/ -v
"""
import asyncio
from datetime import date
from unittest.mock import AsyncMock

from services.categorias_db import CategoriasStore

MARTIN_UID = "41bfbfa0-6f02-5c97-82b9-39c7f5a1de14"


def _store_con_filas(filas: list[dict]):
    store = CategoriasStore.__new__(CategoriasStore)
    store._ensure_open = AsyncMock()

    cur = AsyncMock()
    cur.execute = AsyncMock()
    cur.fetchall = AsyncMock(return_value=filas)

    class _FakeCurCtx:
        async def __aenter__(self):
            return cur

        async def __aexit__(self, *a):
            return False

    class _FakeConn:
        def transaction(self):
            return self

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def cursor(self):
            return _FakeCurCtx()

    class _FakeConnCtx:
        async def __aenter__(self):
            return _FakeConn()

        async def __aexit__(self, *a):
            return False

    class _FakePool:
        def connection(self):
            return _FakeConnCtx()

    store._pool = _FakePool()
    return store, cur


class TestCalcularCategorias:
    def test_devuelve_dict_categoria_a_monto(self):
        store, cur = _store_con_filas([
            {"categoria": "Seguros", "total": 104247.0},
            {"categoria": "Club", "total": 74699.0},
            {"categoria": "Trámites", "total": 742076.0},
        ])
        r = asyncio.run(store.calcular_categorias(MARTIN_UID, date(2026, 8, 1)))

        assert r == {"Seguros": 104247.0, "Club": 74699.0, "Trámites": 742076.0}

    def test_categoria_sin_movimiento_da_cero_no_desaparece(self):
        store, cur = _store_con_filas([{"categoria": "Farmacia", "total": 0.0}])
        r = asyncio.run(store.calcular_categorias(MARTIN_UID, date(2026, 8, 1)))

        assert r == {"Farmacia": 0.0}

    def test_pasa_el_user_id_y_la_fecha_correctos(self):
        store, cur = _store_con_filas([])
        asyncio.run(store.calcular_categorias(MARTIN_UID, date(2026, 8, 1)))

        params = cur.execute.call_args_list[1].args[1]
        assert params["u"] == MARTIN_UID
        assert params["m"] == date(2026, 8, 1)

    def test_una_sola_query_suma_tc_y_bot_juntas(self):
        # set_request_context + una sola query de datos = 2 execute en total.
        store, cur = _store_con_filas([])
        asyncio.run(store.calcular_categorias(MARTIN_UID, date(2026, 8, 1)))

        assert cur.execute.await_count == 2

    def test_cuotas_suman_la_del_mes_salvo_en_meses_de_sheets(self):
        """10-dic-26 (Martin): cada mes suma la cuota que vence, en vez de la
        fila del plan. Los meses con filas de Sheets no cambian (ya traían
        una fila por cuota y sumar los planes contaba dos veces)."""
        store, cur = _store_con_filas([])
        asyncio.run(store.calcular_categorias(MARTIN_UID, date(2026, 11, 1)))

        sql, params = cur.execute.call_args_list[1].args
        assert "i.due_period = %(m)s" in sql
        assert "source = 'sheets_gastos_tc'" in sql
        assert "NOT EXISTS" in sql
        assert "sheets_cuotas_compra" in params["planes"]
        assert "sheets_cuotas_compra" not in params["fuentes"]
