"""
tests/test_bna_visa_pdf_parser.py — finance/bna_visa_pdf_parser.py.

Formato verificado (ago-4) contra un resumen PDF real de Visa del Banco
Nación (Martin), extraído con pypdf -- el texto de acá es SINTÉTICO
(mismos patrones de layout: nombre del titular repetido en el bloque
postal, bloques "Tarjeta N Total Consumos de NOMBRE", flag de comprobante
de 1 letra variable, créditos con "-" final), no los montos/comercios
reales de su resumen.

Dos bugs reales encontrados al validar contra el PDF real, ambos fijos
acá con test de regresión:
- El flag de comprobante NO es siempre "*" o "K" -- un comprobante real
  (NETFLIX) traía "Q". Restringir el regex a [*K] perdía la línea
  silenciosamente y descuadraba la reconciliación en ~$20.000.
- (la reconciliación de "pares que se anulan" es un bug de
  bna_master_pdf_parser.py, no de este archivo -- ver
  test_bna_master_pdf_parser.py)

Correr: pytest tests/ -v
"""
from finance.bna_visa_pdf_parser import (
    detectar_tipo, detectar_titular, parsear_bloques, detectar_cierre, detectar_resumen_nro,
    detectar_proximo_cierre, detectar_proximo_vencimiento,
)

TEXTO = """PAGINA:
TITULAR DE CUENTA:
CIERRE ACTUAL: 25 Jun 26
VISA SIGNATURE
FERREYRA PEREZ
FERREYRA PEREZ
CALLE FALSA 123
1431 CAP.FEDERAL
       FECHA   COMPROBANTE          DETALLE DE TRANSACCION                                                                 PESOS                  DOLARES
                               SALDO ANTERIOR                                              100.000,00              0,00
       03.06.26                SU PAGO EN PESOS                                             50.000,00-
       04.06.26     058154*    KIOSCO CENTRO                Cuota  13/18                     1.000,00
       05.06.26     787241K    BONIF DESCUENTO                                                  500,00-

       Tarjeta 7102 Total Consumos de FERREYRA BEA                                             1.000,00              0,00  _
       06.06.26     001111*    FARMACIA BARRIO 2                                              2.000,00
       07.06.26     002222Q    ALMACEN 366                                                    3.500,00

       Tarjeta 7101 Total Consumos de PEREZ FERREYRA                                          5.500,00              0,00  _
"""


class TestDetectarTipo:
    def test_reconoce_visa_bna(self):
        assert detectar_tipo(TEXTO) == "VISA"

    def test_sin_titular_de_cuenta_no_matchea(self):
        assert detectar_tipo("un resumen VISA cualquiera sin el label de BNA") is None

    def test_texto_vacio(self):
        assert detectar_tipo("") is None


class TestDetectarTitular:
    def test_nombre_repetido_en_bloque_postal(self):
        assert detectar_titular(TEXTO) == "FERREYRA PEREZ"

    def test_sin_nombre_repetido_devuelve_none(self):
        assert detectar_titular("no hay ningún nombre repetido acá") is None


class TestDetectarCierre:
    """Etapa 2 del checklist de completitud (26-ago-26): fecha_cierre y
    N° de Resumen, verificados contra un resumen PDF real de Visa Signature
    del BNA (misma fuente que el resto del módulo, texto extraído con
    pypdf) -- ver services/pdf_estado_cuenta.py::campos_completos_visa."""

    def test_cierre_actual_inline(self):
        assert detectar_cierre(TEXTO) == {"dia": 25, "mes": 6, "anio": 26}

    def test_sin_cierre_actual_devuelve_none(self):
        assert detectar_cierre("no hay ningún cierre acá") is None


class TestDetectarProximoCierre:
    """29-oct-26: estructura real de pypdf (resúmenes jun-ago-26) -- las
    etiquetas "PROXIMO CIERRE"/"PROXIMO VTO." quedan arriba y los valores
    son el último dato de dos renglones más abajo. Montos inventados."""

    TEXTO = (
        "CIERRE ACTUAL: 20 Ago 26\n"
        "VENCIMIENTO SALDO $ SALDO U$S PAGO MIN.$ PAGO MIN.U$S\n"
        "02 Sep 26 1.000.000,00 0,00 100.000,00 -,--\n"
        "VTO. ANTERIOR      SALDO ANTERIOR  $     U$S      PROXIMO CIERRE\n"
        "CIERRE ANTERIOR    PAGO MIN. ANT.     $           PROXIMO VTO.\n"
        "TNA U$S 0,000 %\n"
        "6,743 %\n"
        "05 Ago 26 1500000,00 0,00 24 Sep 26\n"
        "23 Jul 26 150000,00 07 Oct 26\n"
    )

    def test_ultimo_dato_del_renglon(self):
        assert detectar_proximo_cierre(self.TEXTO) == {"dia": 24, "mes": 9, "anio": 26}
        assert detectar_proximo_vencimiento(self.TEXTO) == {"dia": 7, "mes": 10, "anio": 26}

    def test_no_confunde_con_la_linea_del_vencimiento_actual(self):
        texto = self.TEXTO.replace("05 Ago 26 1500000,00 0,00 24 Sep 26\n", "")
        assert detectar_proximo_cierre(texto) is None

    def test_sin_bloque_devuelve_none(self):
        assert detectar_proximo_cierre(TEXTO) is None


TEXTO_CON_RESUMEN_NRO = TEXTO.replace(
    "VISA SIGNATURE\nFERREYRA PEREZ\nFERREYRA PEREZ\n",
    "VISA SIGNATURE\n0666345 - 04 - 1 - CR1002\nFERREYRA PEREZ\nFERREYRA PEREZ\n",
)


class TestDetectarResumenNro:
    def test_sin_la_linea_no_matchea(self):
        """El fixture base (TEXTO) no trae la línea de N° de Resumen antes
        del nombre repetido -- no debe inventar nada."""
        assert detectar_resumen_nro(TEXTO) is None

    def test_ancla_a_la_linea_previa_al_nombre_repetido(self):
        assert detectar_resumen_nro(TEXTO_CON_RESUMEN_NRO) == "0666345 - 04 - 1 - CR1002"


class TestParsearBloques:
    def test_tres_bloques_en_orden(self):
        bloques = parsear_bloques(TEXTO)
        assert [b["tarjeta"] for b in bloques] == ["7102", "7101"]
        assert bloques[0]["nombre"] == "FERREYRA BEA"
        assert bloques[1]["nombre"] == "PEREZ FERREYRA"

    def test_credito_excluido_del_bloque(self):
        bloques = parsear_bloques(TEXTO)
        comercios = [c["comercio"] for c in bloques[0]["consumos"]]
        assert "BONIF DESCUENTO" not in comercios
        assert comercios == ["KIOSCO CENTRO"]

    def test_pago_no_genera_consumo(self):
        bloques = parsear_bloques(TEXTO)
        comercios = [c["comercio"] for c in bloques[0]["consumos"]]
        assert not any("PAGO" in c for c in comercios)

    def test_flag_de_comprobante_de_una_letra_cualquiera(self):
        """Regresión: NETFLIX real traía flag 'Q', no sólo '*'/'K'."""
        bloques = parsear_bloques(TEXTO)
        almacen = next(c for c in bloques[1]["consumos"] if c["comercio"] == "ALMACEN 366")
        assert almacen["referencia"] == "002222"
        assert almacen["monto_texto"] == "3.500,00"

    def test_no_confunde_numero_del_comercio_con_el_monto(self):
        bloques = parsear_bloques(TEXTO)
        almacen = next(c for c in bloques[1]["consumos"] if "ALMACEN" in c["comercio"])
        assert almacen["comercio"] == "ALMACEN 366"
        assert almacen["monto_texto"] == "3.500,00"

    def test_cuota_detectada(self):
        bloques = parsear_bloques(TEXTO)
        kiosco = next(c for c in bloques[0]["consumos"] if c["comercio"] == "KIOSCO CENTRO")
        assert (kiosco["cuota_actual"], kiosco["cuotas"]) == (13, 18)

    def test_cine_fan_black_conserva_el_marcador_como_sugerencia(self):
        """9-sep-26 (decisión explícita de cuotas al aceptar): el parser ya
        no decide si es cuota o no -- eso lo confirma el usuario al
        aceptar el movimiento pendiente. El parser sigue extrayendo el
        N/M estructurado del PDF tal cual (10/18 para CINE FAN BLACK, un
        código de promo que el banco imprime igual que una cuota real);
        antes ese caso puntual se anulaba acá con un hardcode por
        substring (`finance/pdf_installments.py`, retirado)."""
        texto = TEXTO.replace(
            "FARMACIA BARRIO 2                                              2.000,00",
            "CINE FAN BLACK                Cuota  10/18                     2.000,00",
        )
        bloques = parsear_bloques(texto)
        consumo = next(c for c in bloques[1]["consumos"] if c["comercio"] == "CINE FAN BLACK")

        assert (consumo["cuota_actual"], consumo["cuotas"]) == (10, 18)

    def test_barra_n_en_nombre_sin_palabra_cuota_no_es_plan(self):
        texto = TEXTO.replace(
            "FARMACIA BARRIO 2                                              2.000,00",
            "SUSCRIPCION BLACK /18                                          2.000,00",
        )
        bloques = parsear_bloques(texto)
        consumo = next(c for c in bloques[1]["consumos"] if "/18" in c["comercio"])

        assert consumo["comercio"] == "SUSCRIPCION BLACK /18"
        assert consumo["cuota_actual"] is None
        assert consumo["cuotas"] is None

    def test_total_declarado_por_bloque(self):
        bloques = parsear_bloques(TEXTO)
        assert bloques[0]["total_texto"] == "1.000,00"
        assert bloques[1]["total_texto"] == "5.500,00"


TEXTO_CON_PROPINA = TEXTO.replace(
    "       06.06.26     001111*    FARMACIA BARRIO 2                                              2.000,00\n",
    "       06.06.26     001111*    FARMACIA BARRIO 2                                              2.000,00\n"
    "       08.06.26     022527K    PROPINA*RAPPI                                                  2.000,00\n"
    "       08.06.26     022527K    RAPPI                                                         21.111,00\n",
)


class TestFusionDePropinas:
    """Bug real (24-ago-26), confirmado por Martin contra el texto real del
    PDF: Rappi cobra compra+propina juntas al momento de la compra (un solo
    monto, así lo reporta el mail del banco), pero el resumen las imprime
    como DOS líneas separadas con el MISMO comprobante -- sin fusionarlas,
    GASTOS TC (que asume Nro Op único por mes) se queda con una sola de
    las dos, perdiendo la otra en silencio."""

    def test_propina_y_compra_se_fusionan_en_un_solo_consumo(self):
        bloques = parsear_bloques(TEXTO_CON_PROPINA)
        comercios = [c["comercio"] for c in bloques[1]["consumos"]]
        assert comercios == ["FARMACIA BARRIO 2", "RAPPI", "ALMACEN 366"]

    def test_el_monto_fusionado_suma_compra_mas_propina(self):
        bloques = parsear_bloques(TEXTO_CON_PROPINA)
        rappi = next(c for c in bloques[1]["consumos"] if c["comercio"] == "RAPPI")
        assert rappi["monto_texto"] == "23.111,00"

    def test_conserva_referencia_y_flag_de_la_linea_de_compra(self):
        bloques = parsear_bloques(TEXTO_CON_PROPINA)
        rappi = next(c for c in bloques[1]["consumos"] if c["comercio"] == "RAPPI")
        assert (rappi["referencia"], rappi["flag"]) == ("022527", "K")

    def test_propina_huerfana_sin_compra_hermana_no_se_pierde(self):
        """Comprobante de la propina que no matchea ninguna otra línea del
        bloque (no debería pasar en la práctica) -- se deja como su
        propio consumo en vez de descartarla."""
        texto = TEXTO.replace(
            "       06.06.26     001111*    FARMACIA BARRIO 2                                              2.000,00\n",
            "       06.06.26     001111*    FARMACIA BARRIO 2                                              2.000,00\n"
            "       08.06.26     999999K    PROPINA*RAPPI                                                  2.000,00\n",
        )
        bloques = parsear_bloques(texto)
        comercios = [c["comercio"] for c in bloques[1]["consumos"]]
        assert "PROPINA*RAPPI" in comercios

    def test_reconciliacion_no_se_rompe_por_la_fusion(self):
        """La suma total del bloque no cambia al fusionar -- solo se
        reagrupan dos líneas en una."""
        bloques = parsear_bloques(TEXTO_CON_PROPINA)
        suma = sum(float(c["monto_texto"].replace(".", "").replace(",", ".")) for c in bloques[1]["consumos"])
        assert suma == 2000.0 + 3500.0 + 23111.0


# Bug real (nov-26): una devolución con comprobante SIN flag dentro del
# bloque del titular ("001357" a secas, devolución parcial de CotoDigital)
# entra restando en "Total Consumos" del bloque, pero el parser la
# descartaba sin compensar y la reconciliación daba "no coincide" en el
# importe exacto de la devolución. Montos y comercios inventados, mismo
# layout que el PDF real (2.000 + 3.500 - 700 = 4.800).
TEXTO_CON_DEVOLUCION = """PAGINA:
TITULAR DE CUENTA:
VISA SIGNATURE
FERREYRA PEREZ
FERREYRA PEREZ
                               SALDO ANTERIOR                                              100.000,00              0,00
       03.06.26                SU PAGO EN PESOS                                             100.000,00-                  _
       06.06.26     001111*    SUPER ONLINE/SU                                                2.000,00
       07.06.26     002222Q    ALMACEN 366                                                    3.500,00
       08.06.26     003333     SUPER ONLINE/SU                                                  700,00-
       Tarjeta 7101 Total Consumos de PEREZ FERREYRA                                          4.800,00              0,00  _
       19.06.26                IVA RG 4240 21%(   1000,00)                                      210,00
"""


def _num(texto):
    return float(texto.replace(".", "").replace(",", "."))


class TestCreditosSueltos:
    def test_devolucion_sin_flag_queda_como_credito_suelto(self):
        bloque = parsear_bloques(TEXTO_CON_DEVOLUCION)[0]
        assert bloque["creditos_sueltos"] == [{
            "referencia": "003333", "flag": "", "comercio": "SUPER ONLINE/SU", "monto_texto": "700,00",
        }]

    def test_la_devolucion_nunca_se_itemiza(self):
        bloque = parsear_bloques(TEXTO_CON_DEVOLUCION)[0]
        assert [(c["comercio"], c["monto_texto"]) for c in bloque["consumos"]] == [
            ("SUPER ONLINE/SU", "2.000,00"), ("ALMACEN 366", "3.500,00"),
        ]

    def test_consumos_menos_creditos_cierra_contra_el_total_del_bloque(self):
        bloque = parsear_bloques(TEXTO_CON_DEVOLUCION)[0]
        neto = (sum(_num(c["monto_texto"]) for c in bloque["consumos"])
                - sum(_num(c["monto_texto"]) for c in bloque["creditos_sueltos"]))
        assert neto == _num(bloque["total_texto"])

    def test_su_pago_no_es_credito_del_bloque(self):
        """El pago cae antes del primer bloque (no trae comprobante en el
        PDF real) y nunca forma parte de su total -- tampoco si trajera
        comprobante."""
        texto = TEXTO_CON_DEVOLUCION.replace(
            "03.06.26                SU PAGO EN PESOS", "03.06.26     009999     SU PAGO EN PESOS")
        bloque = parsear_bloques(texto)[0]
        assert all("PAGO" not in cr["comercio"] for cr in bloque["creditos_sueltos"])

    def test_credito_con_flag_tambien_cuenta(self):
        bloques = parsear_bloques(TEXTO)
        assert [cr["comercio"] for cr in bloques[0]["creditos_sueltos"]] == ["BONIF DESCUENTO"]
        assert bloques[0]["creditos_sueltos"][0]["flag"] == "K"

    def test_reverso_de_una_compra_del_bloque_no_es_suelto(self):
        """Par que se anula (mismo comercio, mismo importe): el positivo
        sigue itemizándose, así que el crédito no se descuenta -- la
        reconciliación sigue marcando la compra anulada."""
        texto = TEXTO_CON_DEVOLUCION.replace(
            "003333     SUPER ONLINE/SU                                                  700,00-",
            "003333     SUPER ONLINE/SU                                                2.000,00-",
        )
        bloque = parsear_bloques(texto)[0]
        assert bloque["creditos_sueltos"] == []
        assert "SUPER ONLINE/SU" in [c["comercio"] for c in bloque["consumos"]]

    def test_positivo_sin_flag_se_sigue_descartando(self):
        texto = TEXTO_CON_DEVOLUCION.replace("700,00-", "700,00")
        bloque = parsear_bloques(texto)[0]
        assert len(bloque["consumos"]) == 2
        assert bloque["creditos_sueltos"] == []

    def test_lineas_de_impuestos_sin_comprobante_no_se_toman(self):
        bloque = parsear_bloques(TEXTO_CON_DEVOLUCION)[0]
        assert not any("IVA" in c["comercio"] for c in bloque["consumos"] + bloque["creditos_sueltos"])
