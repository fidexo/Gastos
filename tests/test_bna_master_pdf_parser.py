"""
tests/test_bna_master_pdf_parser.py — finance/bna_master_pdf_parser.py.

Formato verificado (ago-4) contra un resumen PDF real de Mastercard del
Banco Nación (Martin) y RE-VERIFICADO (24-ago-26) contra un segundo
resumen real (ago-26): el formato de ago-4 (fecha en el MEDIO del
renglón, separador de miles siempre presente, "DETALLES DEL MES" en
plural) ya no aplica -- contra el PDF de ago-26, el parser viejo
devolvía CERO consumos, en silencio, sin ningún error. El texto de acá
es SINTÉTICO (nombres/montos inventados) pero replica la estructura REAL
confirmada: fecha al PRINCIPIO del renglón, sin separador de miles, y
prácticamente sin espacios garantizados entre campos (fecha pegada a la
descripción, cupón pegado al monto) -- varias transacciones pueden
terminar en una sola "línea" de texto sin salto de línea entre medio,
por eso el parser usa `finditer` sobre el tramo completo en vez de
`splitlines()` + un regex por línea.

Bugs reales encontrados al validar contra el PDF real, fijos acá con
test de regresión:
- Un "par que se anula" (mismo comercio, mismo importe, signo opuesto --
  compra + reverso) descuadraba la reconciliación si sólo se tiraba el
  lado negativo y se dejaba el positivo. Se excluyen los DOS.
- "DETALLES DEL MES" (plural, ago-4) ya no aparece -- el resumen real
  trae "DETALLE DEL MES" (singular). Se acepta cualquiera de las dos.
- Los montos sin separador de miles (ej. "45678,90") no matcheaban el
  regex viejo, que exigía grupos de a 3 dígitos separados por puntos.
- Bug real 25-ago-26 (tercer resumen real, "2026.08 Master.pdf"): el
  MISMO banco linealiza un resumen de otro mes con el orden de campos
  INVERTIDO -- comercio PRIMERO, fecha después ("EMOVA SUBTE22-jul.-26
  05035 1.621,00" en vez de "22-jul.-26EMOVA SUBTE 05035 1.621,00"). Con
  un solo regex (fecha-primero), el grupo "desc" quedaba vacío para
  estas líneas -- 29 movimientos reales quedaron PENDIENTE sin
  descripción en la webapp, y el chequeo de duplicados (que compara por
  comercio) no los reconoció como ya cargados por mail semanas atrás,
  duplicándolos. Fix: se prueban los dos órdenes de campo y se toma, por
  cupón (ancla única e inequívoca en ambos formatos), el que dio la
  descripción más larga -- ver `_lineas_consumo` en el módulo. `TEXTO_
  COMERCIO_PRIMERO` abajo es sintético (nombres/montos inventados) pero
  replica la estructura real confirmada contra el PDF real.

Correr: pytest tests/ -v
"""
from finance.bna_master_pdf_parser import (
    detectar_tipo, detectar_titular, detectar_total_titular, detectar_resumen_nro,
    detectar_vencimiento, detectar_cierre, detectar_saldo_actual, detectar_proximo_cierre,
    detectar_proximo_vencimiento,
    total_financiacion_plan_v, total_descuentos_sueltos, parsear_consumos,
    parsear_bloques_adicionales,
)

TEXTO = """MASTERCARD BLACK
FERREYRA PEREZ
Resumen: 000111222333
Vencimiento actual : 02-Jul-26
DETALLE DEL MES NRO CUPONPESOSDOLAR
COMPRAS DEL MES
01-Jun-26APPLE.COM/BILL(USA,USD,5,00)0000120,00
02-Jun-26KIOSCO CENTRO000101000,00
03-Jun-26MEGATONE05/0603202500,00
04-Jun-26REEMBOLSO TIENDA02/0200030800,00
05-Jun-26REEMBOLSO TIENDA02/0200031-800,00
06-Jun-26PLAN SDO.CUOTIF. TNA 70,00%03/1200040 10000,00
06-Jun-26INTERESES 03/12500,00
TOTAL TITULAR FERREYRA PEREZ12000,005,00
TOTAL ADICIONAL FERREYRA BEA0,000,00
COMPRAS DEL MES
07-Jun-26FARMACIA FAMILIA0109902/03900,00
TOTAL ADICIONAL 2900,000,00
"""

# Bug real 25-ago-26 -- mismo banco, comercio ANTES de la fecha (al revés
# de TEXTO de arriba). Sintético (nombres/montos inventados), replica la
# estructura real confirmada contra "2026.08 Master.pdf": sin espacio
# entre comercio y fecha, la cuota (si hay) pegada entre comercio y
# fecha (no entre comercio y cupón como en el otro orden), espacio antes
# de cupón y monto.
TEXTO_COMERCIO_PRIMERO = """MASTERCARD BLACK
FERREYRA PEREZ
Resumen: 000111222444
Vencimiento actual : 02-sep.-26
DETALLES DEL MES NRO CUPONPESOSDOLAR
COMPRAS DEL MES
KIOSCO NORTE22-jul.-26 05035 1.621,00
APPLE.COM/BILL  (USA,USD,       20,00)23-jul.-26 00791 20,00
FARMACIA SUR                      05/1226-jul.-26 06335 2.000,00
TOTAL TITULAR FERREYRA PEREZ 3.621,00 20,00
TOTAL ADICIONAL FERREYRA BEA 0,00 0,00
"""

# Bug real 25-ago-26 (mismo resumen que TEXTO_COMERCIO_PRIMERO, encontrado
# armando el checklist de completitud): el header de ESTE resumen linealiza
# "valores, después etiquetas" -- la fecha de vencimiento NO queda pegada a
# su etiqueta como en TEXTO/TEXTO_COMERCIO_PRIMERO de arriba, sino dos
# líneas antes de un bloque de 4 etiquetas ("Estado de cuenta al:" /
# "Vencimiento actual:" / "Saldo actual: $" / "Pago Minimo: $"). Con el
# regex viejo (que exige la fecha pegada a la etiqueta), detectar_vencimiento
# devolvía None en silencio -- VENCIMIENTOS nunca se actualizó para este
# resumen real hasta que se detectó. Sintético (nombres/montos inventados)
# pero replica la estructura real confirmada contra "2026.08 Master.pdf".
TEXTO_HEADER_BLOQUE = """MASTERCARD BLACK
FERREYRA PEREZ
N° Resumen: 000111222555
20-ago.-26
02-sep.-26
1.234.567,89
123.400,00
Estado de cuenta al:
Vencimiento actual:
Saldo actual:   $
Pago Minimo:  $
"""

# Bug real (26-oct-26, resumen de oct-26): un descuento aplicado suelto por
# el banco (ej. "DTO.VER"), sin ningún positivo que lo cancele, SÍ entra en
# TOTAL TITULAR pero parsear_consumos lo descartaba en vez de restarlo --
# la reconciliación se descuadraba en el importe exacto del descuento
# (917,00 acá) y el PDF quedaba marcado "no coincide" sin ningún error real.
TEXTO_CON_DESCUENTO_SUELTO = """MASTERCARD BLACK
FERREYRA PEREZ
Resumen: 000111222666
Vencimiento actual : 02-Jul-26
DETALLE DEL MES NRO CUPONPESOSDOLAR
COMPRAS DEL MES
02-Jun-26KIOSCO CENTRO000101000,00
03-Jun-26MEGATONE05/0603202500,00
07-Jun-26DTO.VER00042-917,00
TOTAL TITULAR FERREYRA PEREZ583,00
"""

TEXTO_HEADER_INLINE_REAL = """N� de Resumen
MASTERCARD BLACK
071-1000000-0-7
099000000136
Estado de cuenta al : 20-Ago-26 Saldo actual: $ 1.234.567,89 U$S 12,34
Vencimiento actual : 02-Sep-26 Pago Minimo: $ 123.400,00
"""


class TestDetectarTipo:
    def test_reconoce_mastercard(self):
        assert detectar_tipo(TEXTO) == "MASTERCARD"

    def test_sin_mastercard_no_matchea(self):
        assert detectar_tipo("un resumen cualquiera") is None


class TestDetectarTitular:
    def test_nombre_de_total_titular(self):
        assert detectar_titular(TEXTO) == "FERREYRA PEREZ"

    def test_total_titular_y_resumen_nro(self):
        assert detectar_total_titular(TEXTO) == "12000,00"
        assert detectar_resumen_nro(TEXTO) == "000111222333"

    def test_numero_en_header_inline_real(self):
        assert detectar_resumen_nro(TEXTO_HEADER_INLINE_REAL) == "099000000136"


class TestDetectarVencimiento:
    """Fase 3 (24-ago-26), VENCIMIENTOS -- ver Paso 6 de la skill
    cargar-resumen-mati-sheets. Verificado contra el PDF real: 'Vencimiento
    actual : 02-Sep-26' (sin espacio garantizado antes/después de los
    guiones en otros campos del mismo resumen, por eso el regex no exige
    ninguno más allá del ':' inicial)."""

    def test_dia_mes_anio(self):
        assert detectar_vencimiento(TEXTO) == {"dia": 2, "mes": 7, "anio": 26}

    def test_sin_vencimiento_devuelve_none(self):
        assert detectar_vencimiento("MASTERCARD BLACK\nsin esa línea\n") is None

    def test_formato_header_bloque_valores_antes_que_etiquetas(self):
        """Bug real 25-ago-26 -- ver TEXTO_HEADER_BLOQUE."""
        assert detectar_vencimiento(TEXTO_HEADER_BLOQUE) == {"dia": 2, "mes": 9, "anio": 26}


class TestDetectarCierre:
    """Fecha de CIERRE ('Estado de cuenta al') -- checklist de completitud
    de PDF (25-ago-26, pedido de Martin): decide a qué resumen entra un
    consumo. Solo existe en el formato nuevo del header (TEXTO_HEADER_BLOQUE);
    el viejo (TEXTO) no la imprime en ningún lado reconocible."""

    def test_dia_mes_anio(self):
        assert detectar_cierre(TEXTO_HEADER_BLOQUE) == {"dia": 20, "mes": 8, "anio": 26}

    def test_formato_viejo_sin_cierre_reconocible_devuelve_none(self):
        assert detectar_cierre(TEXTO) is None

    def test_formato_inline_real(self):
        assert detectar_cierre(TEXTO_HEADER_INLINE_REAL) == {"dia": 20, "mes": 8, "anio": 26}


class TestDetectarProximoCierre:
    """29-oct-26: mismo header en bloque que TEXTO_HEADER_BLOQUE; el próximo
    cierre sale después de las etiquetas, pegado al saldo en U$S. Estructura
    real de "Ultimo_Resumen" de oct-26, montos inventados."""

    TEXTO = TEXTO_HEADER_BLOQUE + (
        "Próximo Cierre:\n"
        "Próximo Vencimiento:\n"
        "U$SCierre Anterior:\n"
        "Vencimiento Anterior: $\n"
        "$\n"
        "07-oct.-26\n"
        "1.000.000,00\n"
        "100.000,00\n"
        "12,34 19-nov.-26\n"
        "02-dic.-26\n"
        "24-sep.-26 Compras Anteriores:\n"
    )

    def test_dia_mes_anio(self):
        assert detectar_proximo_cierre(self.TEXTO) == {"dia": 19, "mes": 11, "anio": 26}
        assert detectar_proximo_vencimiento(self.TEXTO) == {"dia": 2, "mes": 12, "anio": 26}

    def test_no_lo_confunde_con_el_cierre_actual(self):
        assert detectar_cierre(self.TEXTO) == {"dia": 20, "mes": 8, "anio": 26}

    def test_formato_viejo_devuelve_none(self):
        assert detectar_proximo_cierre(TEXTO) is None
        assert detectar_proximo_cierre(TEXTO_HEADER_BLOQUE) is None


def test_detectar_saldo_actual_formato_inline_real():
    assert detectar_saldo_actual(TEXTO_HEADER_INLINE_REAL) == "1.234.567,89"


class TestParsearBloquesAdicionales:
    """Fase 2 (24-ago-26), familia en lump-sum -- ver ADICIONALES_
    MASTERCARD_POR_NOMBRE en finance/constants.py para el mapeo real a
    nombre corto (Martin confirmó los dos casos reales del fixture)."""

    def test_encuentra_los_dos_bloques(self):
        bloques = parsear_bloques_adicionales(TEXTO)
        assert bloques == [
            {"nombre": "FERREYRA BEA", "total_texto": "0,00"},
            {"nombre": "2", "total_texto": "900,00"},
        ]

    def test_sin_adicionales_devuelve_vacio(self):
        assert parsear_bloques_adicionales(
            "MASTERCARD\nTOTAL TITULAR PEREZ100,00\n") == []


class TestParsearConsumos:
    def test_solo_los_consumos_del_titular(self):
        consumos = parsear_consumos(TEXTO)
        comercios = [c["comercio"] for c in consumos]
        assert "FARMACIA FAMILIA" not in comercios  # después de TOTAL TITULAR, es del adicional

    def test_excluye_linea_usd_sin_columna_pesos(self):
        consumos = parsear_consumos(TEXTO)
        assert not any("APPLE" in c["comercio"] for c in consumos)

    def test_excluye_bloque_plan_v(self):
        consumos = parsear_consumos(TEXTO)
        comercios = [c["comercio"] for c in consumos]
        assert not any("PLAN SDO" in c for c in comercios)
        assert not any(c == "INTERESES" for c in comercios)

    def test_par_que_se_anula_se_excluye_completo(self):
        """Regresión: dejar sólo el positivo del par descuadraba la
        reconciliación en el importe completo del par."""
        consumos = parsear_consumos(TEXTO)
        comercios = [c["comercio"] for c in consumos]
        assert "REEMBOLSO TIENDA" not in comercios

    def test_consumos_normales_quedan(self):
        consumos = parsear_consumos(TEXTO)
        assert [c["comercio"] for c in consumos] == ["KIOSCO CENTRO", "MEGATONE"]

    def test_fecha_al_principio_del_renglon_se_parsea_bien(self):
        consumos = parsear_consumos(TEXTO)
        kiosco = next(c for c in consumos if c["comercio"] == "KIOSCO CENTRO")
        assert (kiosco["dia"], kiosco["mes"], kiosco["anio"]) == (2, 6, 26)
        assert kiosco["cupon"] == "00010"
        assert kiosco["monto_texto"] == "1000,00"

    def test_monto_sin_separador_de_miles_se_parsea_bien(self):
        """Bug real (24-ago-26): el regex viejo exigía grupos de a 3
        dígitos separados por puntos, así que un monto de 5+ dígitos sin
        separador (ej. '25000,01') nunca matcheaba."""
        consumos = parsear_consumos(TEXTO)
        megatone = next(c for c in consumos if c["comercio"] == "MEGATONE")
        assert megatone["monto_texto"] == "500,00"

    def test_cuota_detectada(self):
        consumos = parsear_consumos(TEXTO)
        megatone = next(c for c in consumos if c["comercio"] == "MEGATONE")
        assert (megatone["cuota_actual"], megatone["cuotas"]) == (5, 6)

    def test_sin_detalle_del_mes_no_rompe(self):
        assert parsear_consumos("un texto sin la sección esperada") == []

    def test_sin_total_titular_no_rompe(self):
        assert parsear_consumos("DETALLE DEL MES\n01-jun-26KIOSCO0000199,00") == []


class TestParsearConsumosComercioPrimero:
    """Bug real 25-ago-26: mismo banco, mismo tipo de tarjeta, pero un
    tercer resumen real ('2026.08 Master.pdf') imprime el comercio ANTES
    de la fecha en vez de después -- ver TEXTO_COMERCIO_PRIMERO y el
    docstring del módulo. Sin este fix, el comercio quedaba vacío para
    las 3 líneas de acá (confirmado: pasó de verdad, 29 movimientos
    reales quedaron pendientes sin descripción)."""

    def test_comercio_normal_se_extrae_bien(self):
        consumos = parsear_consumos(TEXTO_COMERCIO_PRIMERO)
        kiosco = next(c for c in consumos if c["comercio"] == "KIOSCO NORTE")
        assert (kiosco["dia"], kiosco["mes"], kiosco["anio"]) == (22, 7, 26)
        assert kiosco["cupon"] == "05035"
        assert kiosco["monto_texto"] == "1.621,00"

    def test_ningun_comercio_queda_vacio(self):
        consumos = parsear_consumos(TEXTO_COMERCIO_PRIMERO)
        assert all(c["comercio"].strip() for c in consumos)

    def test_excluye_linea_usd_aunque_este_al_reves(self):
        """La línea de APPLE.COM/BILL es en USD (sin columna de pesos) --
        tiene que seguir excluyéndose aunque el comercio venga antes de
        la fecha, no solo cuando viene después."""
        consumos = parsear_consumos(TEXTO_COMERCIO_PRIMERO)
        assert not any("APPLE" in c["comercio"] for c in consumos)

    def test_cuota_pegada_a_la_fecha_se_detecta(self):
        consumos = parsear_consumos(TEXTO_COMERCIO_PRIMERO)
        farmacia = next(c for c in consumos if c["comercio"] == "FARMACIA SUR")
        assert (farmacia["cuota_actual"], farmacia["cuotas"]) == (5, 12)

    def test_cine_fan_black_conserva_el_marcador_como_sugerencia(self):
        """9-sep-26 (decisión explícita de cuotas al aceptar): el parser ya
        no decide si es cuota o no -- eso lo confirma el usuario al
        aceptar el movimiento pendiente. El parser sigue extrayendo el
        N/M estructurado del PDF tal cual (10/18 para CINE FAN BLACK, un
        código de promo que el banco imprime igual que una cuota real);
        antes ese caso puntual se anulaba acá con un hardcode por
        substring (`finance/pdf_installments.py`, retirado)."""
        texto = """MASTERCARD BLACK
DETALLE DEL MES NRO CUPONPESOSDOLAR
CUOTAS DEL MES
18-ago.-26 CINE FAN BLACK 10/18 00211 1.234,00
TOTAL TITULAR PERSONA PRUEBA 1.234,00 0,00
"""

        consumo = parsear_consumos(texto)[0]

        assert consumo["comercio"] == "CINE FAN BLACK"
        assert (consumo["cuota_actual"], consumo["cuotas"]) == (10, 18)

    def test_reconciliacion_exacta_contra_total_titular(self):
        """El chequeo real que confirmó el fix contra el PDF real: la
        suma de lo parseado tiene que dar EXACTO el TOTAL TITULAR
        declarado (3.621,00 = 1.621,00 + 2.000,00; el de USD ya se excluyó)."""
        consumos = parsear_consumos(TEXTO_COMERCIO_PRIMERO)
        suma = sum(float(c["monto_texto"].replace(".", "").replace(",", ".")) for c in consumos)
        assert suma == 3621.00


class TestTotalFinanciacionPlanV:
    def test_suma_plan_sdo_y_sus_intereses(self):
        assert total_financiacion_plan_v(TEXTO) == 10500.0

    def test_reconciliacion_completa_con_el_titular(self):
        consumos = parsear_consumos(TEXTO)
        suma = sum(
            float(c["monto_texto"].replace(".", "").replace(",", "."))
            for c in consumos
        )
        declarado = float(detectar_total_titular(TEXTO).replace(".", "").replace(",", "."))
        assert suma + total_financiacion_plan_v(TEXTO) == declarado

    def test_sin_bloque_plan_v_devuelve_cero(self):
        texto = "DETALLE DEL MES\n01-jun-26KIOSCO0000199,00\nTOTAL TITULAR X100,00"
        assert total_financiacion_plan_v(texto) == 0.0


class TestTotalDescuentosSueltos:
    """Bug real (26-oct-26): un descuento suelto del banco (ej. "DTO.VER"),
    sin positivo que lo cancele, entra en TOTAL TITULAR pero parsear_consumos
    lo descarta -- sin restarlo, la reconciliación se descuadraba en el
    importe exacto del descuento."""

    def test_par_que_se_anula_no_cuenta_como_descuento_suelto(self):
        """TEXTO ya tiene un par REEMBOLSO TIENDA +800/-800 que se cancela
        -- no es un descuento suelto, no debe restarse de nuevo."""
        assert total_descuentos_sueltos(TEXTO) == 0.0

    def test_descuento_suelto_se_detecta(self):
        assert total_descuentos_sueltos(TEXTO_CON_DESCUENTO_SUELTO) == -917.0

    def test_reconciliacion_completa_con_el_titular(self):
        consumos = parsear_consumos(TEXTO_CON_DESCUENTO_SUELTO)
        suma = sum(
            float(c["monto_texto"].replace(".", "").replace(",", "."))
            for c in consumos
        )
        declarado = float(
            detectar_total_titular(TEXTO_CON_DESCUENTO_SUELTO).replace(".", "").replace(",", "."))
        assert suma + total_descuentos_sueltos(TEXTO_CON_DESCUENTO_SUELTO) == declarado

    def test_sin_tramo_titular_devuelve_cero(self):
        assert total_descuentos_sueltos("un texto sin la sección esperada") == 0.0
