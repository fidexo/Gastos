"""
tests/test_santander_pdf_parser_v2.py — finance/santander_pdf_parser_v2.py.

Segundo formato de resumen de Santander Río (Visa/Amex), verificado
(3-sep-26) contra un Visa y un Amex reales de Daniela de sep-26 -- el
banco cambió la plantilla del PDF desde el formato original (ago-26, ver
test_santander_pdf_parser.py). El texto de acá es SINTÉTICO (mismos
patrones de layout: encabezado "Resumen {marca} N°", fecha completa
heredada por DÍA -no por mes-, cuota "N de M", comprobante de 6 dígitos,
corte "Movimientos de"/"Subtotal de"), no los montos/comercios reales de
Dani, mismo criterio que el formato original para no commitear su
historial de gastos a git.

Correr: pytest tests/ -v
"""
from finance.santander_pdf_parser_v2 import (
    detectar_tipo, detectar_titular, detectar_ultimos4, detectar_total_consumos,
    detectar_cierre, detectar_vencimiento, detectar_saldo_actual, parsear_consumos,
    detectar_proximo_cierre, detectar_proximo_vencimiento,
)

TEXTO_VISA = """Resumen Visa N° 000100001
Perez Juana
Calle Falsa 123 , CP1000
Villa Ficcion, Buenos Aires
Cuenta Nº 1000000001
Sucursal Centrica (93)
CUIT: 30-50000845-4
Total a pagar
En pesos
$ 29.389,51
En dólares
U$S 0,00
Período
Período de consumos
Cierre
anterior
30/07/26
Vencimiento
anterior
07/08/26
Cierre
actual
27/08/26
Vencimiento
actual
04/09/26
Próximo
cierre
01/10/26
Próximo
vencimiento
09/10/26
Tarjetas incluidas en el resumen
Terminada en 4821
de Perez Juana
Total consumido
$ 29.289,51
U$S 0,00
Pago anterior y devoluciones
Fecha Descripción Monto en pesos Monto en dólares
07/08/26 Saldo anterior $ 50.000,00
04/08/26 Su pago en pesos -$ 50.000,00
Movimientos de Perez Juana
Visa crédito terminada en 4821
Fecha Descripción Cuota Comprobante Monto en pesos Monto en dólares
21/11/25 Kiosco centro 8 de 12 001088 $ 1.408,33
26/05/26 Tienda ropa 662356 $ 10.000,00
Super local 366 134465 $ 4.187,50
Farmacia barrio 2 285920 $ 5.045,00
28/05/26 Zapateria 1 de 3 076489 $ 6.336,68
Copia fiel de carácter informativo 2 de 6
Fecha Descripción Cuota Comprobante Monto en pesos Monto en dólares
21/06/26 Payu-uber 760398 008516 $ 20,00
30/06/26 Kiosco 484 137636 $ 2.292,00
Subtotal de Perez Juana $ 29.289,51 U$S 0,00
Impuestos, intereses y percepciones
Fecha Descripción Monto en pesos Monto en dólares
02/07/26 Impuesto de sellos $ $ 100,00
Total a pagar $ 29.389,51 U$S 0,00
"""

TEXTO_AMEX = """Resumen American Express N° 000100002
Perez Juana
Calle Falsa 123 , CP1000
Villa Ficcion, Buenos Aires
Cuenta Nº 1000000002
Sucursal Centrica (93)
CUIT: 30-50000845-4
Total a pagar
En pesos
$ 12.798,71
En dólares
U$S 0,00
Tarjetas incluidas en el resumen
Terminada en 7104
de Perez Juana
Total consumido
$ 12.748,71
U$S 0,00
Pago anterior y devoluciones
Fecha Descripción Monto en pesos Monto en dólares
04/08/26 Saldo anterior $ 5.000,00
Movimientos de Perez Juana
American Express crédito terminada en 7104
Fecha Descripción Cuota Comprobante Monto en pesos Monto en dólares
26/04/26 Regalos srl 3 de 3 485404 $ 8.833,33
30/04/26 Equus deportes 3 de 13 100066 $ 1.185,38
09/07/26 Delivery ya 759999 $ 2.730,00
Subtotal de Perez Juana $ 12.748,71 U$S 0,00
Impuestos, intereses y percepciones
Fecha Descripción Monto en pesos Monto en dólares
23/07/26 Impuesto de sellos $ $ 50,00
"""


class TestDetectarTipo:
    def test_visa(self):
        assert detectar_tipo(TEXTO_VISA) == "VISA"

    def test_amex(self):
        assert detectar_tipo(TEXTO_AMEX) == "AMEX"

    def test_sin_match_devuelve_none(self):
        assert detectar_tipo("un texto cualquiera") is None

    def test_no_matchea_formato_viejo_en_mayusculas(self):
        """El formato viejo (VISA suelto en mayúsculas) no tiene el
        encabezado "Resumen {marca} N°" de este formato -- ver
        finance/santander_pdf_parser.py para ese detector."""
        assert detectar_tipo("Santander Río\nRESUMEN DE CUENTA\nVISA\n") is None


class TestDetectarTitular:
    def test_titular_visa(self):
        assert detectar_titular(TEXTO_VISA) == "Perez Juana"

    def test_titular_amex(self):
        assert detectar_titular(TEXTO_AMEX) == "Perez Juana"


class TestDetectarUltimos4:
    def test_visa(self):
        assert detectar_ultimos4(TEXTO_VISA) == "4821"

    def test_amex(self):
        assert detectar_ultimos4(TEXTO_AMEX) == "7104"


class TestDetectarCierreYVencimiento:
    """Bug real, 3-sep-26: el PDF trae estos datos clarísimos en el
    encabezado ("Cierre actual" / "Vencimiento actual") -- el primer
    intento de este módulo no los extraía y el frontend mostraba
    "No detectada" como si faltaran."""

    def test_cierre_actual(self):
        assert detectar_cierre(TEXTO_VISA) == {"dia": 27, "mes": 8, "anio": 26}

    def test_vencimiento_actual(self):
        assert detectar_vencimiento(TEXTO_VISA) == {"dia": 4, "mes": 9, "anio": 26}

    def test_no_confunde_con_proximo_cierre_ni_vencimiento_anterior(self):
        """"Cierre"/"Vencimiento" aparecen 3 veces cada uno en el
        encabezado (anterior, actual, próximo) -- solo el "actual"
        interesa acá."""
        assert detectar_cierre(TEXTO_VISA) != {"dia": 30, "mes": 7, "anio": 26}  # anterior
        assert detectar_cierre(TEXTO_VISA) != {"dia": 1, "mes": 10, "anio": 26}  # próximo
        assert detectar_vencimiento(TEXTO_VISA) != {"dia": 7, "mes": 8, "anio": 26}  # anterior

    def test_sin_match_devuelve_none(self):
        assert detectar_cierre("un texto cualquiera") is None
        assert detectar_vencimiento("un texto cualquiera") is None
        assert detectar_proximo_cierre("un texto cualquiera") is None

    def test_proximo_cierre(self):
        """29-oct-26: hasta qué día entran consumos en el resumen que viene."""
        assert detectar_proximo_cierre(TEXTO_VISA) == {"dia": 1, "mes": 10, "anio": 26}
        assert detectar_proximo_vencimiento(TEXTO_VISA) == {"dia": 9, "mes": 10, "anio": 26}


class TestDetectarSaldoActual:
    """Bruto de tarjeta (3-sep-26, paridad con BNA): "Total a pagar" es el
    SALDO ACTUAL completo (consumos + impuestos + remanente), no la suma
    de consumos nuevos -- por eso es un monto DISTINTO de
    detectar_total_consumos ("Subtotal de")."""

    def test_visa(self):
        assert detectar_saldo_actual(TEXTO_VISA) == "29.389,51"

    def test_amex(self):
        assert detectar_saldo_actual(TEXTO_AMEX) == "12.798,71"

    def test_no_matchea_el_total_a_pagar_del_final_sin_en_pesos_en_el_medio(self):
        """"Total a pagar" se repite al final junto a Impuestos, en una
        sola línea sin "En pesos" en el medio -- no debe confundirse con
        el del encabezado si algún día difieren."""
        texto = "Total a pagar $ 999,99 U$S 0,00"
        assert detectar_saldo_actual(texto) is None

    def test_sin_match_devuelve_none(self):
        assert detectar_saldo_actual("un texto cualquiera") is None


class TestDetectarTotalConsumos:
    def test_visa(self):
        assert detectar_total_consumos(TEXTO_VISA) == "29.289,51"

    def test_amex(self):
        assert detectar_total_consumos(TEXTO_AMEX) == "12.748,71"


class TestParsearConsumos:
    def test_visa_siete_consumos_en_orden(self):
        consumos = parsear_consumos(TEXTO_VISA)
        assert [c["comercio"] for c in consumos] == [
            "Kiosco centro", "Tienda ropa", "Super local 366", "Farmacia barrio 2",
            "Zapateria", "Payu-uber 760398", "Kiosco 484",
        ]

    def test_hereda_fecha_del_ultimo_renglon_con_fecha_propia(self):
        """Solo el primer consumo de cada día trae la fecha -- los
        siguientes del MISMO día la heredan (a diferencia del formato
        viejo, que hereda por mes)."""
        consumos = parsear_consumos(TEXTO_VISA)
        assert (consumos[0]["anio"], consumos[0]["mes"], consumos[0]["dia"]) == (25, 11, 21)
        assert (consumos[1]["anio"], consumos[1]["mes"], consumos[1]["dia"]) == (26, 5, 26)
        # "Super local 366" y "Farmacia barrio 2" no traen fecha propia --
        # heredan el 26/05/26 de "Tienda ropa".
        assert (consumos[2]["anio"], consumos[2]["mes"], consumos[2]["dia"]) == (26, 5, 26)
        assert (consumos[3]["anio"], consumos[3]["mes"], consumos[3]["dia"]) == (26, 5, 26)
        assert (consumos[4]["anio"], consumos[4]["mes"], consumos[4]["dia"]) == (26, 5, 28)

    def test_no_confunde_numero_del_comercio_con_el_comprobante(self):
        """Regresión equivalente a la del formato viejo: 'Payu-uber 760398'
        trae un número propio del comercio ANTES del comprobante real
        (008516) -- el backtracking de la descripción no-greedy tiene que
        absorber el primero y dejar el segundo (el que precede al '$')
        como comprobante."""
        consumos = parsear_consumos(TEXTO_VISA)
        payu = next(c for c in consumos if c["comercio"] == "Payu-uber 760398")
        assert payu["referencia"] == "008516"
        assert payu["monto_texto"] == "20,00"

    def test_cuotas_detectadas(self):
        consumos = parsear_consumos(TEXTO_VISA)
        kiosco = next(c for c in consumos if c["comercio"] == "Kiosco centro")
        assert (kiosco["cuota_actual"], kiosco["cuotas"]) == (8, 12)
        tienda = next(c for c in consumos if c["comercio"] == "Tienda ropa")
        assert tienda["cuota_actual"] is None and tienda["cuotas"] is None

    def test_no_incluye_pagos_ni_lo_que_sigue_a_subtotal(self):
        consumos = parsear_consumos(TEXTO_VISA)
        comercios = [c["comercio"] for c in consumos]
        assert not any("Saldo anterior" in c or "Su pago" in c for c in comercios)
        assert not any("Impuesto" in c for c in comercios)

    def test_no_incluye_encabezados_de_columna_repetidos(self):
        """El encabezado "Fecha Descripción Cuota Comprobante..." se
        repite en cada página del detalle (ver "Copia fiel..." en medio
        del bloque) -- no debe colarse como si fuera un renglón."""
        consumos = parsear_consumos(TEXTO_VISA)
        assert not any(c["comercio"].startswith("Fecha") for c in consumos)

    def test_referencia_es_el_comprobante_de_6_digitos(self):
        consumos = parsear_consumos(TEXTO_VISA)
        assert consumos[0]["referencia"] == "001088"

    def test_amex_tres_consumos(self):
        consumos = parsear_consumos(TEXTO_AMEX)
        assert [c["comercio"] for c in consumos] == ["Regalos srl", "Equus deportes", "Delivery ya"]
        assert consumos[1]["monto_texto"] == "1.185,38"
        assert (consumos[1]["cuota_actual"], consumos[1]["cuotas"]) == (3, 13)

    def test_texto_vacio_no_rompe(self):
        assert parsear_consumos("") == []

    def test_sin_seccion_movimientos_no_genera_consumos(self):
        assert parsear_consumos("un texto cualquiera sin la seccion esperada") == []
