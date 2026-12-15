"""
tests/test_santander_pdf_parser.py — finance/santander_pdf_parser.py.

Formato verificado (ago-3) contra dos resúmenes PDF reales de Santander
Río (Visa y Amex) de Daniela, extraídos con pypdf -- el texto de acá es
SINTÉTICO (mismos patrones de layout: encabezado de mes heredado,
cuotas C.n/total, línea con monto en dos monedas, "Total Consumos de"
como corte), no los montos/comercios reales de su resumen, para no
commitear su historial de gastos a git.

Dos bugs reales encontrados al validar contra el PDF real, ambos fijos
acá con test de regresión:
- Un [\\d.,]+ genérico para el monto matcheaba de más un número dentro
  del propio nombre del comercio (ej. "DIA TIENDA 366", una sucursal con
  número) como si fuera el importe -- _RE_MONTO exige el patrón completo
  de plata (miles con punto, coma y dos decimales).
- pypdf extrae "AMERICAN  EXPRESS" con doble espacio (letter-spacing del
  PDF original) -- un espacio literal en el regex no matcheaba.

Correr: pytest tests/ -v
"""
from finance.santander_pdf_parser import (
    detectar_tipo, detectar_titular, detectar_ultimos4, parsear_consumos,
)

TEXTO_VISA = """Santander Río
RESUMEN DE CUENTA
VISA
Sucursal: CENTRICA CUIT 30-50000845-4 Cart. Número de Cuenta Liq Resumen Nro. Hoja
Grupo: SUPERCLUB PAQUETE INTERNACION 01 1000000001 N573 344840 01/02
Cuenta: IVA: CONSUMIDOR FINAL
PEREZ JUANA
CALLE FALSA 123
1000 VILLA FICCION CIERRE 02 Jul 26VENCIMIENTO 13 Jul 26
LIMITES: COMPRA $ 1.000.000,00 FINANCIACION $ 900.000,00
Fecha Comprobante Referencia $ U$S
SALDO ANTERIOR 100.000,00 0,00
26 Junio 03 SU PAGO EN PESOS 100.000,00-
________________________________________________________________________________________________________________
25 Noviem. 21 001088 * KIOSCO CENTRO C.08/12 1.408,33
26 Mayo 28 662356 K TIENDA ROPA 10.000,00
28 134465 K SUPER LOCAL 366 4.187,50
28 285920 K FARMACIA BARRIO 2 5.045,00
30 076489 * ZAPATERIA C.01/03 6.336,68
26 Junio 21 491369 K OPENAI *CHATGPT ABC123USD 20,00 20,00
30 137636 K KIOSCO 484 2.292,00
Tarjeta 4821 Total Consumos de PEREZ JUANA 45.309,51 * 20,00 *
26 Julio 02 IMPUESTO DE SELLOS $ 100,00
Plan V: abonando el pago mínimo de $ 1000,00 usted puede cancelar en cuotas
"""

TEXTO_AMEX = """AMERICAN  EXPRESS RESUMEN DE CUENTA Santander Río
Sucursal: CENTRICA CUIT 30-50000845-4 Cart. Número de Cuenta Liq Resumen Nro. Hoja
Grupo: SUPERCLUB PAQUETE INTERNACION 02 1000000002 N801 48242 01/01
Cuenta: IVA: CONSUMIDOR FINAL
PEREZ JUANA
CALLE FALSA 123
1000 VILLA FICCION CIERRE 23 Jul 26VENCIMIENTO 04 Ago 26
Fecha Comprobante Referencia $ U$S
SALDO ANTERIOR 50.000,00 0,00
26 Julio 01 SU PAGO EN PESOS 50.000,00-
________________________________________________________________________________________________________________
26 Abril 28 485404 * REGALOS SRL C.03/03 8.833,33
30 100066 * EQUUS DEPORTES C.03/13 1.185,38
26 Julio 09 759999 * DELIVERY YA 2.730,00
Tarjeta 7104 Total Consumos de PEREZ JUANA 12.748,71 * 0,00 *
26 Julio 23 IMPUESTO DE SELLOS $ 50,00
"""


class TestDetectarTipo:
    def test_visa(self):
        assert detectar_tipo(TEXTO_VISA) == "VISA"

    def test_amex_con_doble_espacio(self):
        assert detectar_tipo(TEXTO_AMEX) == "AMEX"

    def test_sin_match_devuelve_none(self):
        assert detectar_tipo("un texto cualquiera") is None


class TestDetectarTitular:
    def test_titular_visa(self):
        assert detectar_titular(TEXTO_VISA) == "PEREZ JUANA"

    def test_titular_amex(self):
        assert detectar_titular(TEXTO_AMEX) == "PEREZ JUANA"


class TestDetectarUltimos4:
    def test_visa(self):
        assert detectar_ultimos4(TEXTO_VISA) == "4821"

    def test_amex(self):
        assert detectar_ultimos4(TEXTO_AMEX) == "7104"


class TestParsearConsumos:
    def test_visa_siete_consumos_en_orden(self):
        consumos = parsear_consumos(TEXTO_VISA)
        assert [c["comercio"] for c in consumos] == [
            "KIOSCO CENTRO", "TIENDA ROPA", "SUPER LOCAL 366", "FARMACIA BARRIO 2",
            "ZAPATERIA", "OPENAI *CHATGPT ABC123USD", "KIOSCO 484",
        ]

    def test_hereda_mes_de_la_cabecera_anterior(self):
        consumos = parsear_consumos(TEXTO_VISA)
        # Las líneas de continuación (sin año+mes propio) heredan nov-25 /
        # may-26 / jun-26 del último encabezado visto.
        assert (consumos[0]["anio"], consumos[0]["mes"]) == (25, 11)
        assert (consumos[1]["anio"], consumos[1]["mes"]) == (26, 5)
        assert (consumos[2]["anio"], consumos[2]["mes"]) == (26, 5)
        assert (consumos[5]["anio"], consumos[5]["mes"]) == (26, 6)

    def test_no_confunde_numero_del_comercio_con_el_monto(self):
        """Regresión: 'SUPER LOCAL 366' (comercio con número de sucursal,
        sin coma decimal) no debe cortar la descripción en '366' tomándolo
        como importe -- el comercio conserva el número completo y el
        importe real (con coma de centavos) se extrae correctamente."""
        consumos = parsear_consumos(TEXTO_VISA)
        super_local = next(c for c in consumos if c["comercio"] == "SUPER LOCAL 366")
        assert super_local["monto_texto"] == "4.187,50"
        farmacia = next(c for c in consumos if c["comercio"] == "FARMACIA BARRIO 2")
        assert farmacia["monto_texto"] == "5.045,00"

    def test_cuotas_detectadas(self):
        consumos = parsear_consumos(TEXTO_VISA)
        kiosco = next(c for c in consumos if c["comercio"] == "KIOSCO CENTRO")
        assert (kiosco["cuota_actual"], kiosco["cuotas"]) == (8, 12)
        tienda = next(c for c in consumos if c["comercio"] == "TIENDA ROPA")
        assert tienda["cuota_actual"] is None and tienda["cuotas"] is None

    def test_linea_con_monto_en_dos_monedas_toma_el_de_pesos(self):
        consumos = parsear_consumos(TEXTO_VISA)
        openai = next(c for c in consumos if "OPENAI" in c["comercio"])
        assert openai["monto_texto"] == "20,00"

    def test_no_incluye_pagos_ni_lo_que_sigue_a_total_consumos(self):
        consumos = parsear_consumos(TEXTO_VISA)
        comercios = [c["comercio"] for c in consumos]
        assert not any("PAGO" in c for c in comercios)
        assert not any("IMPUESTO" in c for c in comercios)
        assert not any("Plan V" in c for c in comercios)

    def test_referencia_disponible_para_dedup(self):
        consumos = parsear_consumos(TEXTO_VISA)
        assert consumos[0]["referencia"] == "001088"

    def test_amex_tres_consumos(self):
        consumos = parsear_consumos(TEXTO_AMEX)
        assert [c["comercio"] for c in consumos] == ["REGALOS SRL", "EQUUS DEPORTES", "DELIVERY YA"]
        assert consumos[1]["monto_texto"] == "1.185,38"
        assert (consumos[1]["cuota_actual"], consumos[1]["cuotas"]) == (3, 13)

    def test_texto_vacio_no_rompe(self):
        assert parsear_consumos("") == []

    def test_sin_encabezado_de_mes_no_genera_consumos(self):
        """Si nunca aparece un encabezado año+mes válido antes de una
        línea de detalle, no hay forma de saber la fecha -- se descarta
        en vez de inventar un mes."""
        texto = "21 001088 * KIOSCO CENTRO 1.408,33\nTotal Consumos de X 0,00 *"
        assert parsear_consumos(texto) == []
