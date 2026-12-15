from finance.ledger_periodos import (
    crear_ocurrencias, importes_cuotas, normalizar_descripcion_cuota,
    periodo_a_fecha, periodo_actual, periodo_desde_fecha_str, periodo_movimiento,
    resumen_periodos_persona, sumar_periodo,
)


def _serie(**cambios):
    base = {
        "id": "hotel", "tipo": "fija", "descripcion_base": "Hotel",
        "mes_inicio": "ago-26", "cantidad": 3, "monto": 126000,
        "monto_tipo": "total",
    }
    return {**base, **cambios}


def test_sumar_periodo_cruza_el_anio():
    assert sumar_periodo("dic-26", 1) == "ene-27"


class TestPeriodoDesdeFechaStr:
    def test_acepta_iso(self):
        assert periodo_desde_fecha_str("2026-07-25") == "jul-26"

    def test_acepta_dd_mm_aaaa(self):
        assert periodo_desde_fecha_str("25/07/2026") == "jul-26"

    def test_cruza_anio(self):
        assert periodo_desde_fecha_str("2026-01-05") == "ene-26"

    def test_fecha_vacia_o_invalida_cae_a_hoy_sin_romper(self):
        assert periodo_desde_fecha_str("") == periodo_actual()
        assert periodo_desde_fecha_str("no es una fecha") == periodo_actual()


def test_total_se_divide_y_la_ultima_cuota_absorbe_centavos():
    assert importes_cuotas(100, 3, "total") == [33.33, 33.33, 33.34]


def test_monto_por_cuota_se_repite_sin_dividir():
    assert importes_cuotas(40000, 3, "cuota") == [40000.0] * 3


def test_ocurrencias_fijas_tienen_periodo_nombre_e_id_deterministico():
    ocurrencias = crear_ocurrencias(_serie())
    assert [x["id"] for x in ocurrencias] == [
        "lr-hotel-ago-26", "lr-hotel-sep-26", "lr-hotel-oct-26",
    ]
    assert [x["descripcion"] for x in ocurrencias] == [
        "Hotel (1/3)", "Hotel (2/3)", "Hotel (3/3)",
    ]


def test_mensual_genera_hasta_el_limite_inclusive():
    ocurrencias = crear_ocurrencias(_serie(
        tipo="mensual", descripcion_base="Expensas", cantidad=None,
        monto=306000, monto_tipo="cuota",
    ), hasta_periodo="sep-26")
    assert [x["periodo"] for x in ocurrencias] == ["ago-26", "sep-26"]
    assert ocurrencias[-1]["descripcion"] == "Expensas sep-26"


def test_mensual_recupera_todos_los_meses_de_un_hueco_largo():
    """Si el bot está caído varios meses, _asegurar_mensuales_ledger
    (webapp/backend/main.py) llama a crear_ocurrencias SIN hasta_periodo
    explícito -- que internamente usa periodo_actual()+1 como límite -- en
    vez de "un mes más desde la última corrida". Esto simula ese salto: la
    corrida siguiente, mucho después, tiene que devolver TODOS los meses
    intermedios (no solo el último), para que el asegurado de movimientos del ledger (legado de Sheets)
    (upsert por id) los complete sin perder deuda en silencio."""
    serie = _serie(
        tipo="mensual", descripcion_base="Expensas", cantidad=None,
        monto=306000, monto_tipo="cuota",
    )
    primera_corrida = crear_ocurrencias(serie, hasta_periodo="sep-26")
    assert [x["periodo"] for x in primera_corrida] == ["ago-26", "sep-26"]

    # El bot estuvo caído de sep-26 a ene-27 -- la corrida siguiente debe
    # traer TODOS los meses del medio, no solo ene-27.
    corrida_tras_el_hueco = crear_ocurrencias(serie, hasta_periodo="ene-27")
    assert [x["periodo"] for x in corrida_tras_el_hueco] == [
        "ago-26", "sep-26", "oct-26", "nov-26", "dic-26", "ene-27",
    ]
    ids_primera = {x["id"] for x in primera_corrida}
    ids_segunda = {x["id"] for x in corrida_tras_el_hueco}
    # Los ids de la primera corrida son un subconjunto -- el asegurado de movimientos del ledger (legado de Sheets)
    # los reconoce como ya existentes y sólo agrega los 4 meses faltantes.
    assert ids_primera <= ids_segunda
    assert len(ids_segunda - ids_primera) == 4


def test_detecta_numero_de_cuota_en_descripcion_splitwise():
    assert normalizar_descripcion_cuota("Manta (2/6)") == ("Manta", 2, 6)
    assert normalizar_descripcion_cuota("Expensas agosto") == ("Expensas agosto", None, None)


def test_periodo_a_fecha_se_autocura_si_quedo_como_serial_numerico():
    """Bug real ago-26: una fila de backfill (bna_backfill/sistema) quedó con
    el serial de Sheets (46260) en la columna periodo en vez de "mmm-aa" --
    probablemente una edición manual fuera de los paths normales (que
    siempre escriben RAW). periodo_a_fecha no debe romper toda la vista de
    Compartido por una fila así; se recalcula el período real desde el
    serial en vez de lanzar "not enough values to unpack"."""
    assert periodo_a_fecha("46260") == periodo_a_fecha("ago-26")
    assert periodo_a_fecha(46260) == periodo_a_fecha("ago-26")


def test_periodo_movimiento_normaliza_periodo_numerico_corrupto():
    mov = {"id": "bna-corrupto", "fecha_serial": 46235, "periodo": 46260}
    assert periodo_movimiento(mov) == "ago-26"


def test_resumen_periodos_persona_no_rompe_con_periodo_corrupto():
    mov = {
        "id": "bna-corrupto", "fecha_serial": 46235, "periodo": 46260,
        "monto": 1000, "moneda": "ARS", "pagado_por": "Martin",
        "participantes": ["Martin", "Daniela"], "modo": "igual",
        "splits": {}, "es_pago": False, "estado": "activo",
    }
    resultado = resumen_periodos_persona([mov], "Martin")
    assert resultado == [{
        "periodo": "ago-26", "moneda": "ARS", "persona": "Daniela",
        "saldo": 500.0, "cerrado": False,
    }]


def test_resumen_mensual_separa_persona_moneda_y_cierre():
    user_a = "41bfbfa0-6f02-5c97-82b9-39c7f5a1de14"
    user_b = "ba08d6d4-088d-51f4-80e7-5fbf885bf5ee"
    mov = {
        "id": "g-1", "fecha_serial": 46235, "periodo": "ago-26",
        "monto": 1000, "moneda": "ARS", "pagado_por": user_a,
        "participantes": [user_a, user_b], "modo": "igual",
        "splits": {}, "es_pago": False, "estado": "activo",
    }
    cierres = [{"periodo": "ago-26", "persona_a": user_a, "persona_b": user_b, "moneda": "ARS"}]
    assert resumen_periodos_persona([mov], user_a, cierres) == [{
        "periodo": "ago-26", "moneda": "ARS", "persona": user_b,
        "saldo": 500.0, "cerrado": True,
    }]


def test_resumen_periodos_conserva_uuid_como_identidad():
    user_a = "41bfbfa0-6f02-5c97-82b9-39c7f5a1de14"
    user_b = "ba08d6d4-088d-51f4-80e7-5fbf885bf5ee"
    mov = {
        "id": "g-uuid", "fecha_serial": 46235, "periodo": "ago-26",
        "monto": 1000, "moneda": "ARS", "pagado_por": user_a,
        "participantes": [user_a, user_b], "modo": "igual",
        "splits": {}, "es_pago": False, "estado": "activo",
    }
    assert resumen_periodos_persona([mov], user_a) == [{
        "periodo": "ago-26", "moneda": "ARS", "persona": user_b,
        "saldo": 500.0, "cerrado": False,
    }]


def test_cierre_revertido_deja_de_ocultar_el_periodo():
    # Auditoría 11-nov-26: sin este test, si el filtro estado == "activo" se
    # rompe, la deuda de un mes reabierto desaparece del saldo en silencio.
    from finance.ledger_periodos import saldos_abiertos
    user_a = "41bfbfa0-6f02-5c97-82b9-39c7f5a1de14"
    user_b = "ba08d6d4-088d-51f4-80e7-5fbf885bf5ee"
    mov = {
        "id": "g-1", "fecha_serial": 46235, "periodo": "ago-26",
        "monto": 1000, "moneda": "ARS", "pagado_por": user_a,
        "participantes": [user_a, user_b], "modo": "igual",
        "splits": {}, "es_pago": False, "estado": "activo",
    }
    cierres = [{"periodo": "ago-26", "persona_a": user_a, "persona_b": user_b,
                "moneda": "ARS", "estado": "revertido"}]
    periodos = resumen_periodos_persona([mov], user_a, cierres)
    assert periodos[0]["cerrado"] is False
    assert saldos_abiertos(periodos) == {"ARS": {user_b: 500.0}}
