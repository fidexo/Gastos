"""
tests/test_sheets_guards.py — guard de estructura de services/sheets.py.

_verificar_encabezado_cuotas confirma que las columnas AB-AF de CUOTAS
(Total pend./N/Monto/Mes fin/Inicio) siguen en el lugar que _sync_leer_cuotas
espera, antes de confiar en esos índices fijos. Hasta jul-26 esa función leía
la hoja "NO VERIFICADO contra datos reales" (comentario textual en el código);
se confirmó contra CUOTAS!A2:AF2 real y se le agregó este guard.

No instancia una conexión real a Sheets: SheetsService.__init__ no conecta
de forma eager, así que se puede instanciar con un ID cualquiera para testear
métodos que no llaman a _get_spreadsheet().

Correr: pytest tests/ -v
"""
import pytest

from services.sheets import SheetsService

ENCABEZADO_REAL = (
    ["Comercio / ítem", "Nro Operación", "Categoría", "Cuotas",
     "dic-25", "ene-26", "feb-26", "mar-26", "abr-26", "may-26", "jun-26",
     "jul-26", "ago-26", "sept-26", "oct-26", "nov-26", "dic-26", "ene-27",
     "feb-27", "mar-27", "abr-27", "may-27", "jun-27", "jul-27", "ago-27",
     "sept-27", "oct-27"]
    + ["Total pend.", "N", "Monto", "Mes fin", "Inicio"]
)


class TestVerificarEncabezadoCuotas:
    def test_encabezado_real_no_dispara_error(self):
        SheetsService("id-fake")._verificar_encabezado_cuotas(ENCABEZADO_REAL)

    def test_columna_movida_dispara_error_claro(self):
        encabezado = list(ENCABEZADO_REAL)
        encabezado.insert(27, "Columna nueva")  # corre todo lo de AB en adelante
        with pytest.raises(RuntimeError, match=r"columna 28.*Total pend\."):
            SheetsService("id-fake")._verificar_encabezado_cuotas(encabezado)

    def test_encabezado_corto_dispara_error(self):
        with pytest.raises(RuntimeError):
            SheetsService("id-fake")._verificar_encabezado_cuotas(["Comercio / ítem"])

    def test_no_distingue_mayusculas_ni_espacios(self):
        encabezado = list(ENCABEZADO_REAL)
        encabezado[29] = "  monto  "
        SheetsService("id-fake")._verificar_encabezado_cuotas(encabezado)
