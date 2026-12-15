"""
tests/test_sheets_indicador_bcra.py — SheetsService._sync_leer_indicador_bcra.

Lee la serie histórica de un indicador BCRA (Dólar oficial/blue/MEP,
Inflación mensual) ya cargada en RESUMEN por sync_bcra_job. Nunca tuvo test
propio — es el contraparte de lectura de _sync_actualizar_indicador_bcra
(que sí estaba cubierto indirectamente). Mockea gspread (MagicMock), no
toca la hoja real.

Correr: pytest tests/ -v
"""
from unittest.mock import MagicMock

from services.sheets import SheetsService


def _sheets_con_worksheet(col_a, header_row, valor_row):
    """Arma un SheetsService cuyo _get_spreadsheet() devuelve un worksheet
    fake con la columna A, la fila de encabezado (fila 2) y una fila de
    datos ya preparadas. col_a debe tener la etiqueta buscada en una fila
    DISTINTA de la 2 (la 2 es el encabezado de meses, como en la hoja real
    — RESUMEN siempre tiene los indicadores más abajo)."""
    svc = SheetsService("id-fake")
    ws = MagicMock()
    ws.col_values.return_value = col_a

    def _get(rango, value_render_option=None):
        if rango == "A2:ZZ2":
            return [header_row]
        return [valor_row]

    ws.get.side_effect = _get
    sh = MagicMock()
    sh.worksheet.return_value = ws
    svc._get_spreadsheet = lambda: sh
    return svc


class TestLeerIndicadorBcra:
    def test_lee_los_meses_ya_cargados(self):
        col_a = ["RESUMEN MENSUAL", "concepto", "Dólar oficial"]
        header = ["concepto", "jun-26", "jul-26", "ago-26"]
        valores = ["Dólar oficial", 1450, 1510, ""]  # ago-26 todavía sin cargar
        svc = _sheets_con_worksheet(col_a, header, valores)
        out = svc._sync_leer_indicador_bcra("Dólar oficial")
        assert out == {"jun-26": 1450.0, "jul-26": 1510.0}

    def test_etiqueta_no_encontrada_devuelve_vacio(self):
        svc = _sheets_con_worksheet(["RESUMEN MENSUAL", "concepto"], [], [])
        assert svc._sync_leer_indicador_bcra("Dólar MEP") == {}

    def test_busqueda_de_etiqueta_ignora_mayusculas(self):
        col_a = ["título", "concepto", "inflación mensual"]
        header = ["concepto", "jul-26"]
        valores = ["inflación mensual", 2.1]
        svc = _sheets_con_worksheet(col_a, header, valores)
        assert svc._sync_leer_indicador_bcra("Inflación Mensual") == {"jul-26": 2.1}

    def test_preserva_decimales_no_los_redondea(self):
        # Regresión: limpiar_numero() redondea a entero, por eso esta lectura
        # usa UNFORMATTED_VALUE + float() directo en vez de reusarlo.
        col_a = ["título", "concepto", "Inflación mensual"]
        header = ["concepto", "jul-26"]
        valores = ["Inflación mensual", 2.1]
        svc = _sheets_con_worksheet(col_a, header, valores)
        assert svc._sync_leer_indicador_bcra("Inflación mensual")["jul-26"] == 2.1

    def test_columnas_sin_fecha_valida_se_ignoran(self):
        col_a = ["título", "concepto", "Dólar blue"]
        header = ["concepto", "Total", "jul-26"]
        valores = ["Dólar blue", 999999, 1550]
        svc = _sheets_con_worksheet(col_a, header, valores)
        assert svc._sync_leer_indicador_bcra("Dólar blue") == {"jul-26": 1550.0}
