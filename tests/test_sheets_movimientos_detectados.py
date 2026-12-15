"""
tests/test_sheets_movimientos_detectados.py — SheetsService, hoja
MOVIMIENTOS DETECTADOS.

Bug real (jul-26): los consumos/transferencias con botones Cargar/Ignorar
vivían SOLO en bot_data (memoria). Un reinicio del bot los perdía para
siempre aunque el mail/pago ya estuviera "visto" — sin forma de
recuperarlos salvo editar bna_vistos.json/mp_vistos.json a mano (como pasó
en vivo: 10 consumos BNA quedaron sin cargar entre el 22 y el 24/07). Esta
hoja es la fuente de verdad de qué se detectó y qué se hizo con eso.

24-sep-26: los lectores _sync_leer_movimientos_pendientes/_historial/
_leer_movimiento/_leer_avisos_telegram_pendientes y
_sync_existe_movimiento_por_monto_fecha se borraron de services/sheets.py
(código muerto, hallazgo de auditoría -- sus wrappers async públicos ya
delegan en Postgres desde el corte de A1, nunca los llamaban). Sus tests
se borraron con ellos; _sync_cancelar_movimiento_pendiente sigue vivo
(espejo best-effort a Sheets desde cancelar_movimiento_pendiente) y
conserva los suyos.

Correr: pytest tests/ -v
"""
import asyncio
from unittest.mock import AsyncMock, MagicMock

from gspread.exceptions import WorksheetNotFound

from services.sheets import SheetsService


class _WorksheetFake:
    def __init__(self, filas=None):
        self.title = SheetsService.HOJA_MOVIMIENTOS_DETECTADOS
        self._filas = filas if filas is not None else [SheetsService._CABECERA_MOVIMIENTOS_DETECTADOS]
        self.appended = []
        self.append_ranges = []
        self.updates = []  # [(range_name, values)]
        self.col_count = max((len(f) for f in self._filas), default=0)
        self.resize_calls = []

    def get_all_values(self):
        return self._filas

    def row_values(self, fila_num):
        return self._filas[fila_num - 1]

    def append_row(self, fila, table_range=None):
        self.appended.append(fila)
        self.append_ranges.append(table_range)
        self._filas.append(fila)

    def update(self, values, range_name):
        self.updates.append((range_name, values))
        self._aplicar(range_name, values)

    def batch_update(self, datos, value_input_option=None):
        for item in datos:
            self.updates.append((item["range"], item["values"]))
            self._aplicar(item["range"], item["values"])

    def resize(self, rows=None, cols=None):
        self.resize_calls.append({"rows": rows, "cols": cols})
        if cols is not None:
            self.col_count = cols

    def _aplicar(self, range_name, values):
        # aplica el update a la fila correspondiente, como Sheets real
        celda_inicio = range_name.split(":")[0]  # "G2:H2" -> "G2"
        col_inicio = ord(celda_inicio[0]) - ord("A")
        fila_num = int(celda_inicio[1:])
        for i, v in enumerate(values[0]):
            while len(self._filas[fila_num - 1]) <= col_inicio + i:
                self._filas[fila_num - 1].append("")
            self._filas[fila_num - 1][col_inicio + i] = v


class _SpreadsheetFake:
    def __init__(self, ws, existe=True):
        self._ws = ws
        self._existe = existe

    def worksheet(self, nombre):
        if not self._existe:
            raise WorksheetNotFound("hoja no encontrada")
        return self._ws

    def add_worksheet(self, title, rows, cols):
        self._existe = True
        return self._ws


def _svc_con(filas=None, hoja_existe=True):
    svc = SheetsService("id-fake")
    ws = _WorksheetFake(filas)
    sh = _SpreadsheetFake(ws, existe=hoja_existe)
    svc._get_spreadsheet = lambda: sh
    return svc, ws


class TestCortePostgres:
    def test_lectura_pendientes_no_toca_sheets(self):
        svc = SheetsService("id", detected_movements_store=AsyncMock(),
                            detected_movements_user_id="user-id")
        svc._detected_movements_store.pendientes = AsyncMock(return_value=[{"id": "pg-1"}])

        assert asyncio.run(svc.leer_movimientos_pendientes()) == [{"id": "pg-1"}]

    def test_registrar_delega_en_postgres_sin_espejo(self):
        """8-sep-26 (A1, desligar Sheets): registrar_movimiento_detectado
        ya no escribe nada en Sheets -- Postgres (fincheck.detected_
        movements) es la única fuente de verdad."""
        store = AsyncMock()
        store.registrar = AsyncMock(return_value=True)
        svc = SheetsService("id", detected_movements_store=store,
                            detected_movements_user_id="user-id")

        asyncio.run(svc.registrar_movimiento_detectado(
            "BNA", "mail-1", "gasto", "Kiosco", 5000))

        store.registrar.assert_awaited_once()
        assert store.registrar.await_args.kwargs["cuota_actual"] == 1


class TestCancelarMovimientoPendiente:
    """ago-17: compra + reversa del mismo consumo (gmail_watcher_webapp.py)
    se anulan entre sí -- esto es lo que busca y cancela la compra
    PENDIENTE cuando llega su reversa."""

    def test_cancela_la_pendiente_que_matchea_fuente_detalle_y_monto(self):
        filas = [
            SheetsService._CABECERA_MOVIMIENTOS_DETECTADOS,
            ["17/08/2026 04:17:00", "BNA", "mid1", "gasto", "Cabify", 4500, "PENDIENTE", ""],
        ]
        svc, ws = _svc_con(filas=filas)

        assert svc._sync_cancelar_movimiento_pendiente("BNA", "Cabify", 4500) is True

        assert ws._filas[1][6] == "IGNORADO"
        assert ws._filas[1][7]  # fecha_resolucion quedó seteada

    def test_no_matchea_si_el_monto_es_distinto(self):
        filas = [
            SheetsService._CABECERA_MOVIMIENTOS_DETECTADOS,
            ["17/08/2026 04:17:00", "BNA", "mid1", "gasto", "Cabify", 4500, "PENDIENTE", ""],
        ]
        svc, ws = _svc_con(filas=filas)

        assert svc._sync_cancelar_movimiento_pendiente("BNA", "Cabify", 9999) is False
        assert ws._filas[1][6] == "PENDIENTE"

    def test_no_matchea_si_ya_no_esta_pendiente(self):
        # La compra ya se cargó o se ignoró antes de que llegara la reversa
        # -- no se revierte un movimiento ya resuelto de forma automática.
        filas = [
            SheetsService._CABECERA_MOVIMIENTOS_DETECTADOS,
            ["17/08/2026 04:17:00", "BNA", "mid1", "gasto", "Cabify", 4500, "CARGADO", "17/08/2026 05:00:00"],
        ]
        svc, ws = _svc_con(filas=filas)

        assert svc._sync_cancelar_movimiento_pendiente("BNA", "Cabify", 4500) is False

    def test_sin_match_devuelve_false(self):
        svc, ws = _svc_con()
        assert svc._sync_cancelar_movimiento_pendiente("BNA", "Cabify", 4500) is False
