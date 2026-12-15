import asyncio
from datetime import date, timedelta
from unittest.mock import AsyncMock

import pytest

import services.resumen_db as resumen_db
from services.resumen_db import RESUMEN_DESDE, ResumenNoDisponible, ResumenStore


USER = "41bfbfa0-6f02-5c97-82b9-39c7f5a1de14"
OTRO = "ba08d6d4-088d-51f4-80e7-5fbf885bf5ee"


class _Ctx:
    def __init__(self, value): self.value = value
    async def __aenter__(self): return self.value
    async def __aexit__(self, *_args): return False


def _store_pool(cur):
    store = ResumenStore.__new__(ResumenStore)
    store._database_url = "postgresql://fake"
    store._ensure_open = AsyncMock()

    class Conn:
        def transaction(self): return _Ctx(self)
        def cursor(self): return _Ctx(cur)

    class Pool:
        def connection(self): return _Ctx(Conn())

    store._pool = Pool()
    return store


def test_listar_periodos_filtra_desde_agosto_2026():
    cur = AsyncMock()
    cur.fetchall.return_value = [{"periodo": RESUMEN_DESDE}]
    store = _store_pool(cur)

    assert asyncio.run(store.listar_periodos(USER)) == [RESUMEN_DESDE]
    sql, params = cur.execute.call_args_list[1].args
    assert "periodo >= %s" in sql
    assert params[-1] == RESUMEN_DESDE


@pytest.mark.parametrize("period, occurred_on", [
    ("ago-26", date(2026, 8, 2)),
    ("sep-26", date(2026, 8, 1)),
    ("agosto-26", date(2026, 8, 1)),
])
def test_calcular_resumen_rechaza_periodo_invalido_o_inconsistente(period, occurred_on):
    store = ResumenStore.__new__(ResumenStore)
    store._ensure_open = AsyncMock()
    with pytest.raises(ValueError):
        asyncio.run(store.calcular_resumen(USER, period, occurred_on))
    store._ensure_open.assert_not_awaited()


def test_calcular_resumen_rechaza_periodo_anterior_al_corte():
    store = ResumenStore.__new__(ResumenStore)
    store._ensure_open = AsyncMock()
    with pytest.raises(ResumenNoDisponible, match="anteriores a ago-26"):
        asyncio.run(store.calcular_resumen(USER, "jul-26", date(2026, 7, 1)))
    store._ensure_open.assert_not_awaited()


def test_calcular_resumen_usa_mismo_motor_para_cualquier_uuid():
    cur = AsyncMock()
    store = _store_pool(cur)
    store._calcular_resumen_minimo = AsyncMock(return_value={"resumen_parcial": True})

    for user_id in (USER, OTRO):
        asyncio.run(store.calcular_resumen(user_id, "ago-26", RESUMEN_DESDE))

    assert [call.args[1] for call in store._calcular_resumen_minimo.await_args_list] == [USER, OTRO]


def _motor(monkeypatch, *, tarjetas=None, cargas=None, buckets=None, adicionales=None,
           gastos_bot=0, cuotas=0):
    store = ResumenStore.__new__(ResumenStore)
    store._database_url = "postgresql://fake"
    store._sumar_gastos_bot_total = AsyncMock(return_value=float(gastos_bot))
    store._leer_indicadores_bcra = AsyncMock(return_value={
        "dolar_oficial": None, "dolar_blue": None,
        "dolar_mep": None, "inflacion_mensual": None,
    })
    store._calcular_saldo_estructural = AsyncMock(
        side_effect=lambda _cur, _uid, _fecha, saldo: saldo + cuotas)
    monkeypatch.setattr(
        resumen_db, "obtener_montos_adicionales_postgres",
        AsyncMock(return_value=adicionales or {}),
    )
    cur = AsyncMock()
    cur.fetchall = AsyncMock(side_effect=[tarjetas or [], cargas or [], buckets or []])
    return store, cur


def test_motor_suma_adicionales_dinamicos_y_netea_tarjetas(monkeypatch):
    store, cur = _motor(
        monkeypatch,
        tarjetas=[
            {"etiqueta": "Visa banco", "network": "VISA", "total_ars": 1000},
            {"etiqueta": "Amex banco", "network": "AMERICAN EXPRESS", "total_ars": 600},
        ],
        adicionales={"Persona nueva": {"visa": 250}, "Otra": {"AMEX": 100}},
        buckets=[
            {"concept": "sueldo", "label": "Sueldo", "bucket": "ingreso", "amount": 3000},
            {"concept": "alquiler", "label": "Alquiler", "bucket": "fijo", "amount": 500},
        ],
    )
    r = asyncio.run(store._calcular_resumen_minimo(cur, USER, "ago-26", RESUMEN_DESDE))

    assert r["adicionales"]["Persona nueva"] == {"Visa": 250.0}
    assert r["familia_por_tarjeta"] == {"Visa": 250.0, "Amex": 100.0}
    assert r["total_familia"] == 350.0
    assert r["tarjetas_propias_pagos"] == {"Visa": 750.0, "Amex": 500.0}
    assert r["subtotal_tarjeta_mia"] == 1250.0
    assert r["diferencia_bruto_tarjetas"] == 0.0


def test_motor_completo_suma_bot_una_vez_sin_compartido(monkeypatch):
    store, cur = _motor(
        monkeypatch,
        tarjetas=[{"etiqueta": "Visa", "network": "VISA", "total_ars": 1000}],
        buckets=[
            {"concept": "ingreso", "label": "Ingreso", "bucket": "ingreso", "amount": 5000},
            {"concept": "fijo", "label": "Fijo", "bucket": "fijo", "amount": 700},
        ],
        gastos_bot=300, cuotas=50,
    )
    r = asyncio.run(store._calcular_resumen_minimo(cur, OTRO, "ago-26", RESUMEN_DESDE))

    # 28-oct-26: los pagos de Compartido (shared_settlements) no entran en
    # el saldo de Mis Finanzas -- ingresos son solo los conceptos manuales.
    assert r["ingresos"] == 5000.0
    assert r["gastos_variable"] == 1300.0
    assert r["total_mio"] == 2000.0
    assert r["saldo"] == 3000.0
    assert r["saldo_estructural"] == 3050.0
    assert "reintegros_recibidos" not in r
    sqls = " ".join(str(c.args[0]) for c in cur.execute.await_args_list)
    assert "shared_settlements" not in sqls


def test_motor_parcial_devuelve_hechos_sin_inventar_saldo(monkeypatch):
    store, cur = _motor(
        monkeypatch, gastos_bot=30,
        buckets=[{"concept": "ingreso", "label": "Ingreso", "bucket": "ingreso", "amount": 100}],
    )
    r = asyncio.run(store._calcular_resumen_minimo(cur, USER, "ago-26", RESUMEN_DESDE))
    assert r["resumen_parcial"] is True
    assert r["gastos_manuales_bot"] == 30.0
    assert "saldo" not in r
    # Dice qué falta (auditoría UX 19-28 nov-26): hay ingreso, falta el fijo.
    assert r["faltan_para_resumen"] == ["un gasto fijo"]


def test_montos_mis_pagos_es_dinamico():
    store = ResumenStore.__new__(ResumenStore)
    store.calcular_resumen = AsyncMock(return_value={
        "tarjetas_propias_pagos": {"Visa": 750, "Amex": 500},
        # Mis Pagos muestra el total que se paga al banco, no el neto de adicionales.
        "tarjetas_pagos": {"Visa": 1000, "Amex": 600},
        "fijos_por_concepto": {
            "alquiler": {"label": "Alquiler", "monto": 300.0},
            "seguro_hogar": {"label": "Seguro hogar", "monto": 80.0},
        },
    })
    r = asyncio.run(store.calcular_montos_mis_pagos(USER, "ago-26", RESUMEN_DESDE))
    assert r == {
        "Visa": {"label": "Visa", "monto": 1000.0, "tarjeta": True},
        "Amex": {"label": "Amex", "monto": 600.0, "tarjeta": True},
        "alquiler": {"label": "Alquiler", "monto": 300.0},
        "seguro_hogar": {"label": "Seguro hogar", "monto": 80.0},
    }


def test_fijos_por_concepto_no_colapsa_dos_conceptos_con_mismo_label(monkeypatch):
    """Regresión (15-sep-26, fix de identidad de concepto): antes, dos
    conceptos activos con el mismo label colapsaban en una sola entrada del
    dict (indexado por label) y uno de los dos montos desaparecía de
    gastos_fijos/total_mio/saldo en silencio."""
    store, cur = _motor(
        monkeypatch,
        buckets=[
            {"concept": "ingreso", "label": "Ingreso", "bucket": "ingreso", "amount": 1000},
            {"concept": "depto", "label": "Depto", "bucket": "fijo", "amount": 150000},
            {"concept": "depto_centro", "label": "Depto", "bucket": "fijo", "amount": 90000},
        ],
    )
    r = asyncio.run(store._calcular_resumen_minimo(cur, USER, "ago-26", RESUMEN_DESDE))
    assert r["fijos_por_concepto"] == {
        "depto": {"label": "Depto", "monto": 150000.0},
        "depto_centro": {"label": "Depto", "monto": 90000.0},
    }
    assert r["gastos_fijos"] == 240000.0
    assert r["total_mio"] == 240000.0


def test_saldo_estructural_suma_cuotas_ars_activas():
    store = ResumenStore.__new__(ResumenStore)
    cur = AsyncMock()
    cur.fetchone.return_value = {"total": 120}
    assert asyncio.run(store._calcular_saldo_estructural(
        cur, USER, RESUMEN_DESDE, 80)) == 200.0
    sql = cur.execute.call_args.args[0]
    assert "t.deleted_at IS NULL" in sql and "t.currency = 'ARS'" in sql


def test_alertas_tarjetas_conserva_ventana_de_siete_dias():
    hoy = date(2026, 8, 29)
    cur = AsyncMock()
    cur.fetchall.return_value = [{
        "card_id": "visa", "etiqueta": "Visa", "statement_ref": "x",
        "closing_date": None, "due_date": hoy + timedelta(days=7), "total_ars": 10,
        "next_closing_date": None,
    }]
    store = _store_pool(cur)
    assert asyncio.run(store.alertas_tarjetas(USER, hoy))[0]["dias"] == 7


def test_alertas_tarjetas_muestra_siempre_el_proximo_cierre_sin_repetir():
    """29-oct-26: el próximo cierre impreso en el último PDF aparece aunque
    falten más de 7 días; el del resumen anterior (= cierre real del último)
    no se duplica, y gana la descripción del resumen real."""
    hoy = date(2026, 10, 29)
    cur = AsyncMock()
    cur.fetchall.return_value = [
        {"card_id": "master", "etiqueta": "Master", "statement_ref": "Vencimiento nov-26",
         "closing_date": date(2026, 10, 22), "due_date": date(2026, 11, 4), "total_ars": 100,
         "next_closing_date": date(2026, 11, 19)},
        {"card_id": "master", "etiqueta": "Master", "statement_ref": "Vencimiento oct-26",
         "closing_date": date(2026, 9, 24), "due_date": date(2026, 10, 7), "total_ars": 90,
         "next_closing_date": date(2026, 10, 22)},
    ]
    alertas = asyncio.run(_store_pool(cur).alertas_tarjetas(USER, hoy))

    cierres = [(a["fecha"], a["dias"], a["descripcion"]) for a in alertas if a["tipo"] == "cierre"]
    assert cierres == [
        ("2026-10-22", -7, "Vencimiento nov-26"),
        ("2026-11-19", 21, "Hasta ese día entran los consumos del resumen en curso"),
    ]
    assert [a["fecha"] for a in alertas if a["tipo"] == "vencimiento"] == ["2026-11-04"]
    sql, params = cur.execute.call_args_list[1].args
    assert "s.next_closing_date >= %s::date - 7" in sql and params == (USER, hoy, hoy, hoy)


def test_alertas_tarjetas_solo_el_cierre_futuro_mas_cercano_por_tarjeta():
    hoy = date(2026, 10, 29)
    cur = AsyncMock()
    cur.fetchall.return_value = [
        {"card_id": c, "etiqueta": c, "statement_ref": "", "closing_date": None,
         "due_date": None, "total_ars": 0, "next_closing_date": fecha}
        for c, fecha in (("visa", date(2026, 11, 19)), ("visa", date(2026, 12, 17)),
                         ("mp", date(2026, 10, 27)))
    ]
    alertas = asyncio.run(_store_pool(cur).alertas_tarjetas(USER, hoy))
    assert [(a["tarjeta"], a["fecha"]) for a in alertas] == [
        ("mp", "2026-10-27"), ("visa", "2026-11-19")]


def test_proximo_cierre_tarjeta_incluye_el_proximo_impreso():
    cur = AsyncMock()
    cur.fetchone.return_value = {"cierre": date(2026, 11, 19)}

    resultado = asyncio.run(_store_pool(cur).proximo_cierre_tarjeta(
        USER, ["master"], date(2026, 11, 2)))

    assert resultado == date(2026, 11, 19)
    sql, params = cur.execute.call_args_list[1].args
    assert "(VALUES (s.closing_date), (s.next_closing_date))" in sql
    assert "min(f.fecha) AS cierre" in sql and "f.fecha >= %s" in sql
    assert params == (USER, ["MASTER"], date(2026, 11, 2))


def test_upsert_vencimiento_guarda_el_proximo_cierre_sin_pisarlo_con_null():
    cur = AsyncMock()
    cur.fetchone.side_effect = [{"card_id": "card-1"}, {"id": "st-1"}]

    asyncio.run(_store_pool(cur).upsert_vencimiento(
        USER, ["VISA"], date(2026, 11, 4), 100.0, "Vencimiento nov-26",
        date(2026, 10, 22), next_closing_date=date(2026, 11, 19),
        next_due_date=date(2026, 12, 2)))

    sql, params = cur.execute.call_args_list[-1].args
    assert "next_closing_date = COALESCE(EXCLUDED.next_closing_date" in sql
    assert "next_due_date = COALESCE(EXCLUDED.next_due_date" in sql
    assert params[-2:] == (date(2026, 11, 19), date(2026, 12, 2))


def test_ultimo_cierre_tarjeta_ejecuta_el_sql_real_con_contexto_y_parametros():
    """Auditoría 30-sep-26: los tests de imputación reemplazaban el store
    entero y nada ejercitaba esta consulta (max, filtro <= fecha, parámetros,
    alias `cierre`, set_request_context)."""
    cur = AsyncMock()
    cur.fetchone.return_value = {"cierre": date(2026, 9, 24)}
    store = _store_pool(cur)

    resultado = asyncio.run(store.ultimo_cierre_tarjeta(USER, ["visa", "VISA"], date(2026, 9, 28)))

    assert resultado == date(2026, 9, 24)
    (sql_ctx, params_ctx), (sql, params) = (c.args for c in cur.execute.call_args_list)
    assert "set_request_context" in sql_ctx and params_ctx == (USER, )
    assert "max(f.fecha) AS cierre" in sql
    assert "(VALUES (s.closing_date), (s.next_closing_date))" in sql
    assert "f.fecha <= %s" in sql
    assert params == (USER, ["VISA", "VISA"], date(2026, 9, 28))


def test_ultimo_cierre_tarjeta_sin_filas_devuelve_none():
    cur = AsyncMock()
    cur.fetchone.return_value = None

    assert asyncio.run(_store_pool(cur).ultimo_cierre_tarjeta(USER, ["VISA"], date(2026, 9, 28))) is None


def test_vencimiento_de_cierre_filtra_vencimientos_incoherentes_y_pasa_parametros():
    cur = AsyncMock()
    cur.fetchone.return_value = {"vencimiento": date(2026, 10, 9)}
    store = _store_pool(cur)

    resultado = asyncio.run(store.vencimiento_de_cierre(USER, ["visa"], date(2026, 10, 1)))

    assert resultado == date(2026, 10, 9)
    (sql_ctx, params_ctx), (sql, params) = (c.args for c in cur.execute.call_args_list)
    assert "set_request_context" in sql_ctx and params_ctx == (USER, )
    # El resumen real (prioridad 0) gana sobre el anticipado por el PDF
    # anterior (prioridad 1) -- síntesis de auditorías 3-nov-26.
    assert "(s.closing_date, s.due_date, 0)" in sql
    assert "(s.next_closing_date, s.next_due_date, 1)" in sql
    assert "ORDER BY p.prioridad, p.venc" in sql and "LIMIT 1" in sql
    assert "min(" not in sql
    assert "p.cierre = %s" in sql
    assert "p.venc >= p.cierre" in sql and "p.cierre + 31" in sql
    assert params == (USER, ["VISA"], date(2026, 10, 1))
