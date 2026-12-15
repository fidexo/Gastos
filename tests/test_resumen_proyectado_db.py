"""
tests/test_resumen_proyectado_db.py — services/resumen_proyectado_db.py.

Bloque 2 de la migración completa a Postgres (21-ago-26): RESUMEN_PROYECTADO
combina consumos ya detectados por mail (MAILS_BNA) + cuotas fijas
conocidas (CUOTAS), agrupado por tarjeta REAL (card_id, no red fija desde
2-sep-26) -- a diferencia de PROYECCIÓN, es agregación directa, sin
inflación ni cadena de meses.

No usa un pool real -- se monkeypatchean los 2 métodos que leen de
Postgres, mismo criterio que tests/test_resumen_db.py.

Correr: pytest tests/ -v
"""
import asyncio
from datetime import date

from services.resumen_proyectado_db import ResumenProyectadoStore

MARTIN_UID = "41bfbfa0-6f02-5c97-82b9-39c7f5a1de14"


def _store(consumos_por_mes: dict = None, cuotas_por_mes: dict = None):
    """`consumos_por_mes`/`cuotas_por_mes`: {date: {card_id: {"etiqueta": str, "total": float}}}."""
    consumos_por_mes = consumos_por_mes or {}
    cuotas_por_mes = cuotas_por_mes or {}
    store = ResumenProyectadoStore.__new__(ResumenProyectadoStore)

    async def _consumos(cur, user_id, meses):
        return {m: consumos_por_mes.get(m, {}) for m in meses}

    async def _cuotas(cur, user_id, meses):
        return {m: cuotas_por_mes.get(m, {}) for m in meses}

    store._consumos_por_tarjeta = _consumos
    store._cuotas_por_tarjeta = _cuotas
    store._ensure_open = _noop

    class _FakeCur:
        async def execute(self, *a, **k):
            pass

    class _FakeCurCtx:
        async def __aenter__(self):
            return _FakeCur()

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
    return store


async def _noop():
    return None


class TestCalcularResumenProyectado:
    def test_total_del_mes_suma_todas_las_tarjetas(self):
        store = _store(
            consumos_por_mes={date(2026, 8, 1): {
                "card-visa": {"etiqueta": "BNA VISA", "total": 1000.0},
                "card-mc": {"etiqueta": "BNA MC", "total": 500.0},
            }},
            cuotas_por_mes={date(2026, 8, 1): {
                "card-visa": {"etiqueta": "BNA VISA", "total": 200.0},
                "card-mc": {"etiqueta": "BNA MC", "total": 50.0},
            }},
        )
        r = asyncio.run(store.calcular_resumen_proyectado(MARTIN_UID, date(2026, 8, 1), meses_futuros=0))

        assert r[0]["total"] == 1750.0
        por_etiqueta = {t["etiqueta"]: t for t in r[0]["tarjetas"]}
        assert por_etiqueta["BNA VISA"] == {
            "card_id": "card-visa", "etiqueta": "BNA VISA", "consumos": 1000.0, "cuotas": 200.0, "total": 1200.0,
        }
        assert por_etiqueta["BNA MC"]["total"] == 550.0

    def test_tarjetas_ordenadas_por_etiqueta(self):
        store = _store(cuotas_por_mes={date(2026, 8, 1): {
            "card-z": {"etiqueta": "Z Tarjeta", "total": 10.0},
            "card-a": {"etiqueta": "A Tarjeta", "total": 20.0},
        }})
        r = asyncio.run(store.calcular_resumen_proyectado(MARTIN_UID, date(2026, 8, 1), meses_futuros=0))

        assert [t["etiqueta"] for t in r[0]["tarjetas"]] == ["A Tarjeta", "Z Tarjeta"]

    def test_mes_sin_datos_da_lista_vacia_y_total_cero(self):
        store = _store()
        r = asyncio.run(store.calcular_resumen_proyectado(MARTIN_UID, date(2026, 8, 1), meses_futuros=0))

        assert r[0]["total"] == 0.0
        assert r[0]["tarjetas"] == []

    def test_tarjeta_solo_en_consumos_o_solo_en_cuotas_no_se_pierde(self):
        """Una tarjeta con consumo detectado por mail pero sin cuota (o
        viceversa) tiene que aparecer igual, con el otro campo en 0 -- no
        alcanza con hacer join de las dos, hay que unir las claves."""
        store = _store(
            consumos_por_mes={date(2026, 8, 1): {"card-visa": {"etiqueta": "VISA", "total": 100.0}}},
            cuotas_por_mes={date(2026, 8, 1): {"card-mc": {"etiqueta": "MC", "total": 50.0}}},
        )
        r = asyncio.run(store.calcular_resumen_proyectado(MARTIN_UID, date(2026, 8, 1), meses_futuros=0))

        por_etiqueta = {t["etiqueta"]: t for t in r[0]["tarjetas"]}
        assert por_etiqueta["VISA"] == {"card_id": "card-visa", "etiqueta": "VISA", "consumos": 100.0, "cuotas": 0.0, "total": 100.0}
        assert por_etiqueta["MC"] == {"card_id": "card-mc", "etiqueta": "MC", "consumos": 0.0, "cuotas": 50.0, "total": 50.0}

    def test_genera_un_mes_por_cada_futuro_pedido(self):
        store = _store()
        r = asyncio.run(store.calcular_resumen_proyectado(MARTIN_UID, date(2026, 8, 1), meses_futuros=2))

        assert [f["mes"] for f in r] == ["2026-08-01", "2026-09-01", "2026-10-01"]

    def test_diciembre_pasa_a_enero_del_anio_siguiente(self):
        store = _store()
        r = asyncio.run(store.calcular_resumen_proyectado(MARTIN_UID, date(2026, 12, 1), meses_futuros=1))

        assert r[1]["mes"] == "2027-01-01"

    def test_no_esta_restringido_a_un_usuario_fijo(self):
        """Generaliza por card_id, no por red hardcodeada -- ya no hace
        falta que sea Martin-only (2-sep-26)."""
        store = _store()
        r = asyncio.run(store.calcular_resumen_proyectado("otro-uid", date(2026, 8, 1), meses_futuros=0))

        assert r[0]["total"] == 0.0

    def test_consumo_sin_tarjeta_identificada_no_se_pierde(self):
        """14-sep-26, auditoría cruzada: un consumo ya aceptado sin
        card_id resuelto (ver services/personal_data_db.py::
        resolver_card_alias) antes desaparecía en silencio del total por
        el INNER JOIN contra fincheck.cards -- ahora suma igual bajo un
        bucket "Sin identificar" (card_id None)."""
        store = _store(
            consumos_por_mes={date(2026, 8, 1): {
                None: {"etiqueta": "Sin identificar", "total": 204956.0},
                "card-visa": {"etiqueta": "VISA", "total": 1000.0},
            }},
        )
        r = asyncio.run(store.calcular_resumen_proyectado(MARTIN_UID, date(2026, 8, 1), meses_futuros=0))

        assert r[0]["total"] == 205956.0
        por_etiqueta = {t["etiqueta"]: t for t in r[0]["tarjetas"]}
        assert por_etiqueta["Sin identificar"]["consumos"] == 204956.0


class TestConsumosPorTarjetaUsaRangoDeMes:
    """Bug real (21-ago-26): "Mes Imputado" de MAILS_BNA no siempre es el
    día 1 (66 de 108 filas backfilleadas caen en 26/08, no 01/08) --
    matchear por igualdad exacta perdía la mayoría de los consumos
    reales del mes."""

    def test_captura_una_fecha_que_no_es_el_dia_1(self):
        store = ResumenProyectadoStore.__new__(ResumenProyectadoStore)
        capturado = {}

        class _FakeCur:
            async def execute(self, sql, params):
                capturado["sql"] = sql
                capturado["params"] = params

            async def fetchall(self):
                return [{"mes": date(2026, 8, 1), "card_id": "card-visa", "etiqueta": "VISA", "total": 1000.0}]

        meses = [date(2026, 8, 1), date(2026, 9, 1)]
        r = asyncio.run(store._consumos_por_tarjeta(_FakeCur(), MARTIN_UID, meses))

        # Rango que cubre todos los meses en una sola consulta, agrupada por
        # date_trunc('month') -- una fecha 26/08 cae en ago-26.
        assert ">=" in capturado["sql"] and "<" in capturado["sql"]
        assert "date_trunc('month'" in capturado["sql"]
        assert capturado["params"] == (MARTIN_UID, date(2026, 8, 1), date(2026, 10, 1))
        assert r == {date(2026, 8, 1): {"card-visa": {"etiqueta": "VISA", "total": 1000.0}}, date(2026, 9, 1): {}}

    def test_left_join_no_pierde_consumos_sin_card_id(self):
        """14-sep-26, auditoría cruzada: INNER JOIN contra fincheck.cards
        descartaba en silencio transacciones aceptadas sin card_id
        resuelto todavía -- LEFT JOIN + COALESCE a "Sin identificar"."""
        store = ResumenProyectadoStore.__new__(ResumenProyectadoStore)
        capturado = {}

        class _FakeCur:
            async def execute(self, sql, params):
                capturado["sql"] = sql

            async def fetchall(self):
                return []

        asyncio.run(store._consumos_por_tarjeta(_FakeCur(), MARTIN_UID, [date(2026, 8, 1)]))

        assert "LEFT JOIN fincheck.cards" in capturado["sql"]
        assert "INNER JOIN fincheck.cards" not in capturado["sql"]
        assert "Sin identificar" in capturado["sql"]
