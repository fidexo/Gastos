"""
tests/test_cargas_manuales_guard.py — SheetsService._sync_actualizar_bruto_tarjeta.

El guard de estructura de CARGAS MANUALES para los conceptos de "Cargar
manual" (Depto/Expensas/Garage/Sueldo/Otros ingresos) se retiró del todo
9-sep-26 (C2, onboarding Fase 1 lote 2: espejo a Sheets 100% dado de baja,
confirmado con Martin). El guard del bruto de tarjeta (Visa/Mastercard/MP)
que sigue abajo es una feature DISTINTA, no tocada por ese corte.

Correr: pytest tests/ -v
"""
import asyncio
from unittest.mock import AsyncMock

import pytest

from services.sheets import SheetsService

# ─────────────────────────────────────────────────────────────
# SheetsService._sync_actualizar_bruto_tarjeta -- fase 1 (23-ago-26) de
# automatizar el cierre del resumen desde el import de PDF (ver
# services/pdf_estado_cuenta.py::_actualizar_bruto_cargas_manuales). Filas
# fijas de "TARJETAS BRUTO (referencia)" (Visa=3, Mastercard=4, MP=5), mismo
# guard de estructura que el resto de CARGAS MANUALES -- PISA (no suma)
# porque es el SALDO ACTUAL declarado del PDF, un valor único por mes.
# ─────────────────────────────────────────────────────────────

class _CeldaFake:
    def __init__(self, value):
        self.value = value


class _WorksheetCargasManualesFake:
    def __init__(self, columna_a, valores=None):
        self._columna_a = columna_a  # lista, índice 0 = fila 1
        self._valores = valores or {}  # {(fila, col): texto}

    def cell(self, fila, col):
        if col == 1:
            valor = self._columna_a[fila - 1] if len(self._columna_a) >= fila else ""
        else:
            valor = self._valores.get((fila, col), "")
        return _CeldaFake(valor)

    def update_cell(self, fila, col, val):
        self._valores[(fila, col)] = val


class _SpreadsheetCargasManualesFake:
    def __init__(self, ws):
        self._ws = ws

    def worksheet(self, nombre):
        return self._ws


class TestActualizarBrutoTarjeta:
    ETIQUETAS_BRUTO = ["concepto", "TARJETAS BRUTO (referencia)", "Visa ", "Mastercard", "Tarjeta MP"]

    def _svc(self, columna_a):
        svc = SheetsService("id-fake")
        ws = _WorksheetCargasManualesFake(columna_a)
        svc._get_spreadsheet = lambda: _SpreadsheetCargasManualesFake(ws)
        return svc, ws

    def test_escribe_el_bruto_en_la_fila_de_visa(self):
        svc, ws = self._svc(self.ETIQUETAS_BRUTO)
        svc._sync_actualizar_bruto_tarjeta("Visa", 1595834, 10, "CARGAS MANUALES")
        assert ws.cell(3, 10).value == 1595834

    def test_escribe_el_bruto_en_la_fila_de_mastercard(self):
        svc, ws = self._svc(self.ETIQUETAS_BRUTO)
        svc._sync_actualizar_bruto_tarjeta("Mastercard", 1952656, 10, "CARGAS MANUALES")
        assert ws.cell(4, 10).value == 1952656

    def test_escribe_el_bruto_mp_en_tarjeta_mp(self):
        svc, ws = self._svc(self.ETIQUETAS_BRUTO)
        svc._sync_actualizar_bruto_tarjeta("MP", 3490, 10, "CARGAS MANUALES")
        assert ws.cell(5, 10).value == 3490

    def test_redondea_el_monto(self):
        svc, ws = self._svc(self.ETIQUETAS_BRUTO)
        svc._sync_actualizar_bruto_tarjeta("Visa", 1595834.4, 10, "CARGAS MANUALES")
        assert ws.cell(3, 10).value == 1595834

    def test_pisa_en_vez_de_sumar(self):
        svc, ws = self._svc(self.ETIQUETAS_BRUTO)
        svc._sync_actualizar_bruto_tarjeta("Visa", 1000000, 10, "CARGAS MANUALES")
        svc._sync_actualizar_bruto_tarjeta("Visa", 2000000, 10, "CARGAS MANUALES")
        assert ws.cell(3, 10).value == 2000000

    def test_tarjeta_desconocida_da_keyerror(self):
        svc, _ = self._svc(self.ETIQUETAS_BRUTO)
        with pytest.raises(KeyError):
            svc._sync_actualizar_bruto_tarjeta("Amex", 1000, 10, "CARGAS MANUALES")

    def test_fila_corrida_dispara_error_claro(self):
        columna_a = ["concepto", "TARJETAS BRUTO (referencia)", "algo distinto"]
        svc, _ = self._svc(columna_a)
        with pytest.raises(RuntimeError, match=r"fila 3.*Visa"):
            svc._sync_actualizar_bruto_tarjeta("Visa", 1000, 10, "CARGAS MANUALES")

    def test_tarjeta_sin_fila_confirma_postgres_y_omite_espejo(self, monkeypatch):
        from services import manual_charges_db

        svc, _ = self._svc(self.ETIQUETAS_BRUTO)
        svc._database_url = "postgresql://fake"
        svc._detected_movements_user_id = "user-dani"
        svc.verificar_mes_columna = AsyncMock(side_effect=AssertionError("no debe leer Sheets"))
        store = AsyncMock()
        monkeypatch.setattr(manual_charges_db, "ManualChargesStore", lambda _url: store)

        asyncio.run(svc.actualizar_bruto_tarjeta("Amex", 1234, "sep-26"))

        store.upsert_reemplazar.assert_awaited_once_with(
            user_id="user-dani", concept="amex", period="sep-26",
            amount=1234.0, confirmed=True)
        store.close.assert_awaited_once()

    def test_tarjeta_de_otro_sheet_que_coincide_de_nombre_omite_el_espejo(self, monkeypatch):
        """Bug real, 3-sep-26: "visa" SÍ es una clave real de
        _FILAS_TARJETAS_BRUTO (la de Martín, fila 3) -- pero Dani también
        tiene una tarjeta "Visa" y su Sheet no tiene hoja CARGAS MANUALES
        en absoluto. El nombre de tarjeta no alcanza para decidir si el
        espejo aplica: hace falta que sea el Sheet de Martín."""
        from services import manual_charges_db

        svc, _ = self._svc(self.ETIQUETAS_BRUTO)
        svc.spreadsheet_id = "sheet-de-dani"  # distinto de config.SHEET_ID
        svc._database_url = "postgresql://fake"
        svc._detected_movements_user_id = "user-dani"
        svc.verificar_mes_columna = AsyncMock(side_effect=AssertionError("no debe leer Sheets"))
        store = AsyncMock()
        monkeypatch.setattr(manual_charges_db, "ManualChargesStore", lambda _url: store)

        asyncio.run(svc.actualizar_bruto_tarjeta("Visa", 767892, "sep-26"))

        store.upsert_reemplazar.assert_awaited_once_with(
            user_id="user-dani", concept="visa", period="sep-26",
            amount=767892.0, confirmed=True)
