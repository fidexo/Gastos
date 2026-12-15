"""
tests/test_mp_pdf_parser.py — finance/mp_pdf_parser.py.

Formato verificado (ago-4) contra un resumen PDF real de tarjeta de
Mercado Pago (Martin), extraído con pypdf -- el texto de acá es
SINTÉTICO (mismos patrones: tabla "Fecha Descripción Cuota Operación
Pesos Dólares", líneas de "Composición del saldo del período anterior"
sin columna de Operación), no los montos/comercios reales de su resumen.

Correr: pytest tests/ -v
"""
from finance.mp_pdf_parser import (
    detectar_tipo, detectar_titular, detectar_total_consumos, parsear_consumos, detectar_vencimiento,
    detectar_proximo_cierre, detectar_proximo_vencimiento,
)

TEXTO = """Tarjeta de crédito
¡Hola, Martin!
Emitido por Mercado Pago
Consumos
Con tarjeta virtual
Fecha Descripción Cuota Operación Pesos Dólares
5/ene MERPAGO*JUEGOSMALDON 6 de 6 686698 $ 6.744,44
3/jun MERPAGO*MELI 729637 $ 3.490,00
Con tarjeta física
Fecha Descripción Cuota Operación Pesos Dólares
16/jun MARKET BARRANCA 900826 $ 165.432,18
Composición del saldo del periodo anterior
Fecha Descripción Pesos Dólares
27/may Total a pagar del periodo anterior $ 436.815,47
3/jun Débito automático de tarjeta -$ 436.815,47
Consumos $ 175.989,48 US$ 0,00
Este resumen pertenece a Martin Esteban Ferreyra Valenzuela, CUIT 20111111112, DNI 12345678
"""


class TestDetectarTipo:
    def test_reconoce_mercado_pago(self):
        assert detectar_tipo(TEXTO) == "MP"

    def test_no_confunde_merpago_con_mercado_pago(self):
        assert detectar_tipo("MERPAGO*ALGO 100,00") is None


class TestDetectarTitular:
    def test_nombre_completo(self):
        assert detectar_titular(TEXTO) == "Martin Esteban Ferreyra Valenzuela"


class TestDetectarTotalConsumos:
    def test_total_del_consolidado(self):
        assert detectar_total_consumos(TEXTO) == "175.989,48"


class TestParsearConsumos:
    def test_tres_consumos_en_orden(self):
        consumos = parsear_consumos(TEXTO)
        assert [c["comercio"] for c in consumos] == [
            "MERPAGO*JUEGOSMALDON", "MERPAGO*MELI", "MARKET BARRANCA",
        ]

    def test_no_incluye_saldo_del_periodo_anterior(self):
        """Esas líneas no tienen columna de Operación -- nunca matchean."""
        consumos = parsear_consumos(TEXTO)
        comercios = [c["comercio"] for c in consumos]
        assert not any("periodo anterior" in c for c in comercios)
        assert not any("Débito automático" in c for c in comercios)

    def test_cuota_detectada(self):
        consumos = parsear_consumos(TEXTO)
        juegosmaldon = next(c for c in consumos if c["comercio"] == "MERPAGO*JUEGOSMALDON")
        assert (juegosmaldon["cuota_actual"], juegosmaldon["cuotas"]) == (6, 6)
        assert juegosmaldon["operacion"] == "686698"
        assert (juegosmaldon["dia"], juegosmaldon["mes"]) == (5, 1)

    def test_sin_cuota_queda_none(self):
        consumos = parsear_consumos(TEXTO)
        meli = next(c for c in consumos if c["comercio"] == "MERPAGO*MELI")
        assert meli["cuota_actual"] is None and meli["cuotas"] is None

    def test_operacion_disponible_para_dedup(self):
        consumos = parsear_consumos(TEXTO)
        market = next(c for c in consumos if c["comercio"] == "MARKET BARRANCA")
        assert market["operacion"] == "900826"
        assert market["monto_texto"] == "165.432,18"

    def test_no_hay_columna_de_anio(self):
        """El PDF de MP no imprime el año en ningún lado -- no debe
        aparecer una clave 'anio' inventada."""
        consumos = parsear_consumos(TEXTO)
        assert all("anio" not in c for c in consumos)

    def test_texto_vacio_no_rompe(self):
        assert parsear_consumos("") == []


# Texto real pegado por Martin (ago-26) desde la app de Mercado Pago --
# confirma que el PDF SÍ imprime "Fecha de vencimiento", solo que el
# parser no la leía. Layout de dos columnas ("Fecha de cierre" / "Fecha
# de vencimiento") tal como Martin lo copió -- no verificado todavía
# contra el orden real que arma pypdf al extraer el PDF real.
TEXTO_CON_VENCIMIENTO = """¡Hola, Martin Esteban!
Este es tu resumen de julio
Tarjeta de crédito
Total a pagar
$ 43.42031
US$ 000
El mínimo a pagar es $ 10.331 58
Fecha de cierre
27 de julio
Fecha de vencimiento
3 de agosto
Tenés activo el débito automático. Al vencimiento debitaremos el total.
"""


def test_detectar_proximo_cierre_linea_real_de_pypdf():
    """29-oct-26, verificado contra el resumen real de sep-26."""
    texto = (
        "Cierre anterior 27 de agosto Vencimiento anterior 2 de septiembre\n"
        "Cierre actual 27 de septiembre Vencimiento actual 2 de octubre\n"
        "Cierre próximo 27 de octubre Vencimiento próximo 2 de noviembre\n"
    )
    assert detectar_proximo_cierre(texto) == {"dia": 27, "mes": 10}
    assert detectar_proximo_vencimiento(texto) == {"dia": 2, "mes": 11}
    assert detectar_proximo_cierre(TEXTO_CON_VENCIMIENTO) is None


class TestDetectarVencimiento:
    def test_dia_y_mes_del_resumen_real(self):
        assert detectar_vencimiento(TEXTO_CON_VENCIMIENTO) == {"dia": 3, "mes": 8}

    def test_orden_invertido_valor_antes_que_etiqueta(self):
        # Si pypdf linealiza el bloque de dos columnas al revés (mismo
        # fenómeno ya visto en bna_master_pdf_parser.py).
        texto = "3 de agosto\nFecha de vencimiento\n"
        assert detectar_vencimiento(texto) == {"dia": 3, "mes": 8}

    def test_sin_anio_en_el_resultado(self):
        resultado = detectar_vencimiento(TEXTO_CON_VENCIMIENTO)
        assert "anio" not in resultado

    def test_tolera_salto_de_linea_en_medio_de_la_etiqueta(self):
        # Preventivo (15-sep-26, mismo bug de finance/santander_parser.py):
        # el regex usaba espacio literal entre "Fecha"/"de"/"vencimiento",
        # sin verificar nunca contra un PDF real extraído con pypdf (ver
        # comentario de TEXTO_CON_VENCIMIENTO arriba). Si pypdf corta la
        # etiqueta en dos líneas, un espacio literal no matchea un \n.
        texto = "Fecha\nde\nvencimiento\n3 de agosto\n"
        assert detectar_vencimiento(texto) == {"dia": 3, "mes": 8}

    def test_texto_sin_vencimiento_da_none(self):
        assert detectar_vencimiento("no hay nada de vencimientos acá") is None

    def test_texto_vacio_da_none(self):
        assert detectar_vencimiento("") is None
