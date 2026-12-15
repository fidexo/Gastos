"""
tests/test_utils.py — funciones puras de finance/utils.py.

Corren sin red, sin Sheets, sin Telegram: son las candidatas ideales para
test automático, y son justo las que ya nos mordieron 2 veces (timezone
de fechas, det_pago nunca conectado) sin que nada avisara antes de que
Martin lo viera en producción.

Correr: pytest tests/ -v
"""
from datetime import date

import pytest

from finance.utils import (
    MESES, mes_actual, mes_anterior, esc_md, norm, fmt_pesos, parse_fecha,
    resolver_filas_por_etiqueta, factor_deflactor, meses_recientes,
    enmascarar_email, mes_a_serial, limpiar_numero,
)


# ─────────────────────────────────────────────────────────────
# mes_actual / mes_anterior
# ─────────────────────────────────────────────────────────────

class TestMesActual:
    def test_formato(self):
        m = mes_actual()
        assert len(m) == 6
        assert m[3] == "-"
        assert m[:3] in MESES

    def test_usa_meses_compartida(self):
        # No debe tener una lista propia — mismo objeto/contenido que MESES.
        m = mes_actual()
        assert m.split("-")[0] in MESES


class TestMesAnterior:
    @pytest.mark.parametrize("actual,esperado", [
        ("jul-26", "jun-26"),
        ("mar-26", "feb-26"),
        ("dic-26", "nov-26"),
        # El caso que rompía versiones anteriores de esta función en otros
        # archivos si no cruzaban el año bien:
        ("ene-26", "dic-25"),
        ("ene-30", "dic-29"),
    ])
    def test_casos(self, actual, esperado):
        assert mes_anterior(actual) == esperado

    def test_no_muta_meses(self):
        # Que no reordene ni pise la lista compartida al calcular.
        antes = list(MESES)
        mes_anterior("jul-26")
        assert MESES == antes


# ─────────────────────────────────────────────────────────────
# esc_md — el que tiene el guard de None que se agregó al consolidar
# ─────────────────────────────────────────────────────────────

class TestEscMd:
    @pytest.mark.parametrize("texto,esperado", [
        ("MERPAGO*PERTUTTIPLAZA", "MERPAGO\\*PERTUTTIPLAZA"),
        ("NSS*FIRST,COFFEE!_", "NSS\\*FIRST,COFFEE!\\_"),
        ("normal sin nada raro", "normal sin nada raro"),
        # Solo _ * ` [ se escapan (el corchete de CIERRE "]" no, a
        # propósito — así es el spec de Markdown legacy de Telegram).
        ("[corchete] y `backtick`", "\\[corchete] y \\`backtick\\`"),
    ])
    def test_escapa_caracteres_markdown(self, texto, esperado):
        assert esc_md(texto) == esperado

    def test_tolera_none(self):
        # Agregado al consolidar 5 copias en una — antes 4 de las 5 hacían
        # str(None) = "None" (texto), que es un comportamiento distinto.
        assert esc_md(None) is None

    def test_tolera_vacio(self):
        assert esc_md("") == ""

    def test_no_rompe_texto_sin_caracteres_especiales(self):
        assert esc_md("Coto Sucursal 59") == "Coto Sucursal 59"


# ─────────────────────────────────────────────────────────────
# norm — normalización para matching (\b word boundary depende de esto)
# ─────────────────────────────────────────────────────────────

class TestNorm:
    @pytest.mark.parametrize("texto,esperado", [
        ("Papá", "papa"),
        ("BEA LUCI FERREYRA", "bea luci ferreyra"),
        ("Ñandú", "nandu"),
        ("MAYÚSCULAS", "mayusculas"),
        ("sin acentos", "sin acentos"),
    ])
    def test_normaliza(self, texto, esperado):
        assert norm(texto) == esperado

    def test_idempotente(self):
        # Normalizar dos veces da lo mismo que una vez.
        s = "Papá Tomas Ñoño"
        assert norm(norm(s)) == norm(s)


# ─────────────────────────────────────────────────────────────
# fmt_pesos
# ─────────────────────────────────────────────────────────────

class TestFmtPesos:
    @pytest.mark.parametrize("valor,esperado", [
        (1000, "$1.000"),
        (1234567, "$1.234.567"),
        (0, "$0"),
        (500.7, "$501"),  # redondea, no trunca
        (-5000, "$-5.000"),
    ])
    def test_formatea(self, valor, esperado):
        assert fmt_pesos(valor) == esperado


# ─────────────────────────────────────────────────────────────
# parse_fecha — el más peligroso: entran seriales, texto e ISO mezclados
# ─────────────────────────────────────────────────────────────

class TestParseFecha:
    def test_none(self):
        assert parse_fecha(None) is None

    def test_vacio(self):
        assert parse_fecha("") is None
        assert parse_fecha("   ") is None

    def test_formato_mes_texto(self):
        assert parse_fecha("jul-26") == date(2026, 7, 1)
        assert parse_fecha("ene-25") == date(2025, 1, 1)

    def test_formato_mes_texto_con_punto(self):
        assert parse_fecha("jul.-26") == date(2026, 7, 1)

    def test_septiembre_con_4_letras(self):
        # Bug real (jul-29): Google Sheets con locale es_AR/es_MX formatea
        # septiembre como "sept" (4 letras) -- el resto de los meses son
        # naturalmente de 3. Con el regex viejo (exactamente {3}) esta
        # columna se descartaba en silencio en cualquier lugar que lea
        # headers formateados (DashboardService, RESUMEN_PROYECTADO).
        # Confirmado en vivo contra RESUMEN_PROYECTADO del Sheet de Dani.
        assert parse_fecha("sept-26") == date(2026, 9, 1)
        assert parse_fecha("sep-26") == date(2026, 9, 1)  # sigue andando

    def test_formato_iso(self):
        assert parse_fecha("2026-07-15") == date(2026, 7, 15)

    def test_formato_iso_con_hora(self):
        assert parse_fecha("2026-07-15 10:30:00") == date(2026, 7, 15)

    def test_formato_dd_mm_aaaa(self):
        assert parse_fecha("15/07/2026") == date(2026, 7, 15)

    def test_formato_serial_sheets(self):
        # 46204 = 1° de julio 2026 (ya verificado contra la planilla real
        # en la sesión de VENCIMIENTOS/Splitwise).
        assert parse_fecha(46204) == date(2026, 7, 1)
        assert parse_fecha("46204") == date(2026, 7, 1)

    def test_serial_fuera_de_rango_no_se_interpreta_como_fecha(self):
        # El guard 30000 < n < 60000 existe para no confundir un monto
        # chico (ej "500") con un serial de fecha.
        assert parse_fecha("500") is None
        assert parse_fecha("99999") is None

    def test_texto_no_reconocido(self):
        assert parse_fecha("no es una fecha") is None


# ─────────────────────────────────────────────────────────────
# resolver_filas_por_etiqueta — busca fila por texto, no por número fijo
# (reemplazo del bug real de RESUMEN_FILAS hardcodeado, jul-26)
# ─────────────────────────────────────────────────────────────

class TestResolverFilasPorEtiqueta:
    def test_encuentra_cada_etiqueta_en_su_fila(self):
        columna_a = ["Título", "Ingresos", "Gastos", "Saldo"]
        etiquetas = {"ingresos": "Ingresos", "saldo": "Saldo"}
        assert resolver_filas_por_etiqueta(columna_a, etiquetas) == {"ingresos": 2, "saldo": 4}

    def test_inmune_a_filas_insertadas_arriba(self):
        # El bug real que reemplaza: insertar "Reintegro Papá/Tomas" arriba
        # de Ingresos/Saldo no debe correr los resultados.
        columna_a = ["Título", "Reintegro Papá", "Reintegro Tomas", "Ingresos", "Saldo"]
        etiquetas = {"ingresos": "Ingresos", "saldo": "Saldo"}
        assert resolver_filas_por_etiqueta(columna_a, etiquetas) == {"ingresos": 4, "saldo": 5}

    def test_ignora_mayusculas_y_espacios_de_sobra(self):
        columna_a = ["  INGRESOS  "]
        assert resolver_filas_por_etiqueta(columna_a, {"ingresos": "Ingresos"}) == {"ingresos": 1}

    def test_etiqueta_no_encontrada_queda_afuera_sin_error(self):
        columna_a = ["Ingresos"]
        etiquetas = {"ingresos": "Ingresos", "saldo": "Saldo"}
        assert resolver_filas_por_etiqueta(columna_a, etiquetas) == {"ingresos": 1}

    def test_columna_vacia_no_rompe(self):
        assert resolver_filas_por_etiqueta([], {"ingresos": "Ingresos"}) == {}

    def test_etiquetas_vacias_no_rompe(self):
        assert resolver_filas_por_etiqueta(["Ingresos"], {}) == {}

    def test_valores_none_no_rompen(self):
        columna_a = [None, "Ingresos", None]
        assert resolver_filas_por_etiqueta(columna_a, {"ingresos": "Ingresos"}) == {"ingresos": 2}

    def test_duplicado_toma_la_primera_ocurrencia(self):
        columna_a = ["Ingresos", "Otra cosa", "Ingresos"]
        assert resolver_filas_por_etiqueta(columna_a, {"ingresos": "Ingresos"}) == {"ingresos": 1}


# ─────────────────────────────────────────────────────────────
# factor_deflactor — pesos constantes (ajuste por inflación real)
# ─────────────────────────────────────────────────────────────

class TestFactorDeflactor:
    def test_mismo_mes_devuelve_uno(self):
        assert factor_deflactor({}, "jul-26", "jul-26") == 1.0

    def test_un_mes_de_diferencia(self):
        infl = {"jul-26": 2.0}  # inflación de jul-26 (posterior a jun-26)
        # $100 de jun-26 equivalen a $102 "de jul-26" (subió 2% en el medio).
        factor = factor_deflactor(infl, "jun-26", "jul-26")
        assert round(factor, 4) == 1.02

    def test_varios_meses_se_acumulan_compuesto(self):
        infl = {"jun-26": 2.0, "jul-26": 3.0}
        # may-26 -> jul-26: acumula jun (2%) Y jul (3%), compuesto, no sumado.
        factor = factor_deflactor(infl, "may-26", "jul-26")
        assert round(factor, 6) == round(1.02 * 1.03, 6)

    def test_no_cuenta_la_inflacion_del_propio_mes_historico(self):
        # La inflación de mes_historico ya pasó antes de que ese peso
        # "naciera" ahí — no debe entrar en el cálculo.
        infl = {"may-26": 99.0, "jun-26": 2.0, "jul-26": 3.0}
        factor = factor_deflactor(infl, "may-26", "jul-26")
        assert round(factor, 6) == round(1.02 * 1.03, 6)

    def test_falta_un_mes_en_el_medio_devuelve_none(self):
        infl = {"jul-26": 3.0}  # falta jun-26
        assert factor_deflactor(infl, "may-26", "jul-26") is None

    def test_cruza_de_anio(self):
        infl = {"ene-26": 2.5}
        factor = factor_deflactor(infl, "dic-25", "ene-26")
        assert round(factor, 4) == 1.025

    def test_diccionario_vacio_con_meses_distintos_devuelve_none(self):
        assert factor_deflactor({}, "may-26", "jul-26") is None


# ─────────────────────────────────────────────────────────────
# meses_recientes — extraída (jul-24) de handlers/mp_callbacks.py y
# handlers/bna_callbacks.py, que la tenían copiada dos veces (_meses_recientes,
# mismo nombre, mismo cuerpo). Nunca tuvo test propio en ninguno de los dos.
# ─────────────────────────────────────────────────────────────

class TestMesesRecientes:
    def test_devuelve_anterior_actual_siguiente_y_uno_mas(self):
        meses = meses_recientes(4)
        assert len(meses) == 4
        actual = mes_actual()
        idx_actual = meses.index(actual)
        assert idx_actual == 1  # anterior, ACTUAL, siguiente, +2

    def test_respeta_la_cantidad_pedida(self):
        assert len(meses_recientes(2)) == 2
        assert len(meses_recientes(1)) == 1

    def test_cruza_de_anio_sin_romper(self):
        # No depende de la fecha real del sistema para no ser un test frágil
        # por calendario — solo confirma que no explota y da 4 únicos.
        meses = meses_recientes(4)
        assert len(set(meses)) == 4


# ─────────────────────────────────────────────────────────────
# enmascarar_email (H8, auditoría 7-sep-26)
# ─────────────────────────────────────────────────────────────

class TestEnmascararEmail:
    def test_deja_primera_letra_y_dominio(self):
        assert enmascarar_email("martin@gmail.com") == "m***@gmail.com"

    def test_vacio_o_sin_arroba_no_explota(self):
        assert enmascarar_email("") == "***"
        assert enmascarar_email("no-es-un-email") == "***"


# ─────────────────────────────────────────────────────────────
# mes_a_serial / limpiar_numero (onboarding Fase 1, lote 2, tajada B1,
# 9-sep-26: movidas acá desde SheetsService -- puro cálculo, sin gspread.
# SheetsService.mes_a_serial/limpiar_numero siguen existiendo como wrapper
# de compatibilidad para sus callers legacy, ver services/sheets.py).
# ─────────────────────────────────────────────────────────────

class TestMesASerial:
    def test_convierte_mes_corto_al_serial_de_excel(self):
        # 1-jul-2026 = serial 46204 (días desde 30-dic-1899, convención
        # Excel/Sheets que usa todo el proyecto).
        assert mes_a_serial("jul-26") == (date(2026, 7, 1) - date(1899, 12, 30)).days

    def test_formato_invalido_lanza_value_error(self):
        with pytest.raises(ValueError, match="Formato de mes inválido"):
            mes_a_serial("no-es-un-mes")
        with pytest.raises(ValueError, match="Formato de mes inválido"):
            mes_a_serial("jul")


class TestLimpiarNumero:
    def test_miles_con_punto(self):
        assert limpiar_numero("15.000") == 15000
        assert limpiar_numero("2.083.590") == 2083590

    def test_decimal_con_coma(self):
        assert limpiar_numero("1,50") == 2  # redondeo, siempre entero

    def test_miles_con_coma_y_decimal_con_punto(self):
        assert limpiar_numero("2,083,590") == 2083590
        assert limpiar_numero("1.50") == 2

    def test_ultimo_separador_manda_cuando_hay_los_dos(self):
        assert limpiar_numero("1.234,56") == 1235  # coma decimal, punto de miles
        assert limpiar_numero("1,234.56") == 1235  # punto decimal, coma de miles

    def test_negativo_con_signo_o_parentesis(self):
        assert limpiar_numero("-5000") == -5000
        assert limpiar_numero("(5000)") == -5000

    def test_notacion_informal_de_miles(self):
        assert limpiar_numero("25k") == 25000
        assert limpiar_numero("2mil") == 2000

    def test_simbolo_pesos_y_espacios_se_ignoran(self):
        assert limpiar_numero("$ 15.000") == 15000

    def test_vacio_lanza_value_error(self):
        with pytest.raises(ValueError, match="vacío"):
            limpiar_numero("")

    def test_texto_no_numerico_lanza_value_error(self):
        with pytest.raises(ValueError, match="válido"):
            limpiar_numero("abc")
