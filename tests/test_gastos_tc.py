"""
tests/test_gastos_tc.py — services/sheets.py::_sync_buscar_categoria_cuota_historica.

guardar_gasto_tc/_sync_gasto_tc_existente/gasto_tc_existente (Fase 1,
23-ago-26) se borraron el 8-sep-26 junto con sus tests -- quedaron sin
caller productivo desde el corte de A2 (desligar Sheets), y ya se decidió
el alcance: sin scripts ni tests legacy que los usaran directo, no había
motivo para conservarlos (ver memoria de arquitectura). Lo que queda acá
es _sync_buscar_categoria_cuota_historica (Fase 6, 24-ago-26), que sigue
con caller real en services/pdf_estado_cuenta.py::_resolver_contra_cuotas_existentes.

Correr: pytest tests/ -v
"""
from services.sheets import SheetsService


class _WorksheetFake:
    def __init__(self, filas):
        self._filas = filas
        self.appended = []
        self.formateado = []
        self.lecturas = 0

    def get_all_values(self):
        self.lecturas += 1
        return self._filas

    def append_row(self, fila, value_input_option=None):
        self.appended.append(fila)
        self._filas.append(fila)

    def format(self, rango, formato):
        self.formateado.append((rango, formato))


class _SpreadsheetFake:
    def __init__(self, ws):
        self._ws = ws

    def worksheet(self, nombre):
        return self._ws


def _svc_con(filas=None):
    svc = SheetsService("id-fake")
    ws = _WorksheetFake(filas if filas is not None else [["Mes", "Tarjeta", "Nro Op", "Descripción", "Monto", "Categoría"]])
    svc._get_spreadsheet = lambda: _SpreadsheetFake(ws)
    return svc, ws


class TestBuscarCategoriaCuotaHistorica:
    """Fase 6 (24-ago-26): una cuota en curso (cuota_actual > 1) hereda
    categoría/compartido de un mes anterior con el MISMO Nro Op -- ver
    services/pdf_estado_cuenta.py::_resolver_contra_cuotas_existentes."""

    def test_encuentra_categoria_y_compartido_de_un_mes_anterior(self):
        filas = [
            ["Mes", "Tarjeta", "Nro Op", "Descripción", "Monto", "Categoría", "Cat. sugerida", "Compartido"],
            ["jul-26", "VISA", "003333*", "COMPU SHOP /12", 5000, "Hogar", "", 2500],
        ]
        svc, _ = _svc_con(filas)
        assert svc._sync_buscar_categoria_cuota_historica("VISA", "003333*") == {
            "categoria": "Hogar", "compartido_valor": 2500.0,
        }

    def test_sin_compartido_devuelve_none_en_ese_campo(self):
        filas = [
            ["Mes", "Tarjeta", "Nro Op", "Descripción", "Monto", "Categoría"],
            ["jul-26", "VISA", "003333*", "COMPU SHOP /12", 5000, "Hogar"],
        ]
        svc, _ = _svc_con(filas)
        assert svc._sync_buscar_categoria_cuota_historica("VISA", "003333*") == {
            "categoria": "Hogar", "compartido_valor": None,
        }

    def test_sin_historial_devuelve_none(self):
        filas = [["Mes", "Tarjeta", "Nro Op", "Descripción", "Monto", "Categoría"]]
        svc, _ = _svc_con(filas)
        assert svc._sync_buscar_categoria_cuota_historica("VISA", "003333*") is None

    def test_no_matchea_con_tarjeta_distinta(self):
        filas = [
            ["Mes", "Tarjeta", "Nro Op", "Descripción", "Monto", "Categoría"],
            ["jul-26", "VISA", "003333*", "COMPU SHOP /12", 5000, "Hogar"],
        ]
        svc, _ = _svc_con(filas)
        assert svc._sync_buscar_categoria_cuota_historica("MC", "003333*") is None

    def test_sin_categoria_en_la_fila_no_matchea(self):
        """Fila con Nro Op correcto pero categoría vacía (raro, pero no
        inventa una categoría a partir de una fila incompleta)."""
        filas = [
            ["Mes", "Tarjeta", "Nro Op", "Descripción", "Monto", "Categoría"],
            ["jul-26", "VISA", "003333*", "COMPU SHOP /12", 5000, ""],
        ]
        svc, _ = _svc_con(filas)
        assert svc._sync_buscar_categoria_cuota_historica("VISA", "003333*") is None
