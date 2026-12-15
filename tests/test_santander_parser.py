"""
tests/test_santander_parser.py — parsers de mails Santander (finance/santander_parser.py).

Formatos armados a partir de 2 mails reales que Martin reenvió (ago-3,
Gmail de Dani): un pago con tarjeta ("Pagaste $X") y una transferencia
enviada ("Aviso de transferencia"). A diferencia de BNA, el asunto de pago
trae el monto (varía por mail) y el de transferencia no distingue
enviada/recibida -- ver notas en finance/santander_parser.py.

Correr: pytest tests/ -v
"""
from finance.santander_parser import (
    parse_pago, parse_transferencia, clasificar_mail, parsear,
    REMITENTE_SANTANDER,
)

# Mail real de pago (ago-1-2026), campos "label+valor" tal como los deja
# html_a_texto -- sin espacio entre label y valor, cada uno en su línea.
TEXTO_PAGO = (
    "Información sobre tu pago\n"
    "Te acercamos el detalle de tu consumo con la Tarjeta Santander Visa Crédito terminada en 0002.\n"
    "Monto$51.230,00\n"
    "Cuotas3\n"
    "ComercioEQUUS\n"
    "Fecha01/08/2026\n"
    "Hora14:34\n"
    "Si vos no hiciste este pago, te pedimos que denuncies la tarjeta..."
)

# Bug real (15-sep-26, auditoría cruzada): html_a_texto real inserta un
# salto de línea justo antes de "Tarjeta" (el HTML de Santander cierra un
# bloque -- </div>/</td> -- ahí, ver finance/bna_parser.py::html_a_texto).
# El regex viejo exigía un espacio literal entre "la" y "Tarjeta", así que
# TODOS los consumos de Santander perdían tarjeta/últimos4 desde que existe
# el flujo -- confirmado trayendo un mail real vía Gmail API (no era
# histórico, seguía pasando el 14-sep-26). Estructura real, montos
# sintéticos.
TEXTO_PAGO_CON_SALTO_ANTES_DE_TARJETA = (
    "Información sobre tu pago\n"
    "Te acercamos el detalle de tu consumo con la\n"
    " Tarjeta Santander Visa Crédito terminada en\n"
    " 0002 .\n"
    "Monto\n"
    " $21.789,75 \n"
    "Cuotas\n"
    " 1 \n"
    "Comercio\n"
    " Market Barranca \n"
    "Fecha\n"
    " 14/09/2026 \n"
    "Hora\n"
    " 13:18 \n"
)

# Mail real de transferencia enviada (ago-1-2026): "Cuenta de origen" es
# la propia (Dani), "CBU de Destino" es ajeno -- por eso se la trata
# siempre como ENVIADA (ver nota del módulo).
TEXTO_TRANSFERENCIA = (
    "Información sobre tu transferencia\n"
    "Se realizó la siguiente transferencia a tu nombre:\n"
    "Destinatario27333333334\n"
    "Cuenta de origenCuenta en Pesos XXX-XXX 0001\n"
    "CBU de Destino0000003100000000000003\n"
    "Importe$ 1.405.000,00\n"
    "Número de comprobante11112222\n"
)


class TestParsePago:
    def test_mail_real(self):
        d = parse_pago(TEXTO_PAGO)
        assert d is not None
        assert d["tipo"] == "PAGO"
        assert d["monto_texto"] == "51.230,00"
        assert d["comercio"] == "EQUUS"
        assert d["fecha"] == "01/08/2026"
        assert d["hora"] == "14:34"
        assert d["cuotas"] == 3
        assert d["ultimos4"] == "0002"

    def test_sin_cuotas_default_a_1(self):
        texto = (
            "Monto$10.000,00\n"
            "ComercioKIOSCO\n"
            "Fecha02/08/2026\n"
        )
        d = parse_pago(texto)
        assert d is not None
        assert d["cuotas"] == 1

    def test_texto_sin_match_devuelve_none(self):
        assert parse_pago("un mail cualquiera sin estos campos") is None

    def test_falta_monto_devuelve_none(self):
        texto = "ComercioEQUUS\nFecha01/08/2026\n"
        assert parse_pago(texto) is None

    def test_mail_real_con_salto_de_linea_antes_de_tarjeta(self):
        d = parse_pago(TEXTO_PAGO_CON_SALTO_ANTES_DE_TARJETA)
        assert d is not None
        assert d["tarjeta"] == "Santander Visa Crédito"
        assert d["ultimos4"] == "0002"


class TestParseTransferencia:
    def test_mail_real(self):
        d = parse_transferencia(TEXTO_TRANSFERENCIA)
        assert d is not None
        assert d["tipo"] == "TRANSFERENCIA_ENVIADA"
        assert d["monto_texto"] == "1.405.000,00"
        assert d["quien"] == "27333333334"
        assert d["id_transferencia"] == "11112222"

    def test_sin_importe_devuelve_none(self):
        assert parse_transferencia("Destinatario27333333334\n") is None

    def test_sin_destinatario_no_rompe(self):
        d = parse_transferencia("Importe$ 500,00\n")
        assert d is not None
        assert d["quien"] == ""


class TestClasificarMail:
    def test_pago_por_asunto_con_monto_variable(self):
        assert clasificar_mail(REMITENTE_SANTANDER, "Pagaste $51.230,00") == "PAGO"
        assert clasificar_mail(REMITENTE_SANTANDER, "Pagaste $1.000,00") == "PAGO"

    def test_transferencia(self):
        assert clasificar_mail(REMITENTE_SANTANDER, "Aviso de transferencia") == "TRANSFERENCIA"

    def test_remitente_distinto_devuelve_none(self):
        assert clasificar_mail("otro@banco.com", "Pagaste $100,00") is None

    def test_asunto_desconocido_devuelve_none(self):
        assert clasificar_mail(REMITENTE_SANTANDER, "Novedades de tu cuenta") is None


class TestParsear:
    def test_dispatch_pago(self):
        assert parsear("PAGO", TEXTO_PAGO)["tipo"] == "PAGO"

    def test_dispatch_transferencia(self):
        assert parsear("TRANSFERENCIA", TEXTO_TRANSFERENCIA)["tipo"] == "TRANSFERENCIA_ENVIADA"

    def test_tipo_desconocido_devuelve_none(self):
        assert parsear("OTRO", TEXTO_PAGO) is None
