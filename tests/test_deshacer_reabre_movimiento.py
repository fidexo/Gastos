"""
tests/test_deshacer_reabre_movimiento.py —
services/cambios.py::revertir_estado_movimiento_asociado, y su uso desde
services/undo.py::_revertir_cambio y handlers/callbacks.py::
gasto_deshacer_boton.

Bug real (ago-14): aceptar un movimiento detectado (MP/BNA/webapp) crea
un cambio "gasto_bot" (o "mail_bna" para consumos BNA) y escribe
MOVIMIENTOS DETECTADOS.estado=CARGADO -- pero deshacer ese cambio (por
/deshacer, el botón inline, o el equivalente en la webapp) solo borraba
la fila de GASTOS BOT/MAILS_BNA, dejando el movimiento original CARGADO
para siempre. Efecto real: el movimiento desaparecía de Registros/
Movimientos pendientes sin ningún rastro editable, aunque el "deshacer"
dijera éxito. Ahora, si el cambio revertido tiene id_mov (gasto_bot) o
id_mail (mail_bna), se lo devuelve a PENDIENTE -- mismo criterio,
best-effort, en los dos caminos de undo (antes solo lo hacía el botón
inline, y solo para mail_bna).

Correr: pytest tests/ -v
"""
import asyncio
from unittest.mock import AsyncMock, patch

from services.cambios import revertir_estado_movimiento_asociado
from services.undo import _revertir_cambio


class _FakeSheets:
    def __init__(self, fila_encontrada=5, falla_actualizar=False):
        self.fila_encontrada = fila_encontrada
        self.eliminadas = []
        self.papelera = []
        self.estados_actualizados = []
        self.encontrar_fila_gasto = AsyncMock(side_effect=self._encontrar)
        self.encontrar_fila_mail_bna = AsyncMock(side_effect=self._encontrar)
        self.eliminar_fila = AsyncMock(side_effect=self._eliminar)
        self.marcar_papelera = AsyncMock(side_effect=self._marcar_papelera)
        if falla_actualizar:
            self.actualizar_estado_movimiento = AsyncMock(side_effect=RuntimeError("Sheets caído"))
        else:
            self.actualizar_estado_movimiento = AsyncMock(side_effect=self._actualizar_estado)

    async def _encontrar(self, *_args, **_kwargs):
        return self.fila_encontrada

    async def _eliminar(self, hoja, fila_idx):
        self.eliminadas.append((hoja, fila_idx))

    async def _marcar_papelera(self, hoja, fila_idx, columna_inicio):
        self.papelera.append((hoja, fila_idx, columna_inicio))

    async def _actualizar_estado(self, id_mov, estado, **_kwargs):
        self.estados_actualizados.append((id_mov, estado))


def _fake_undo_store_cls(encontrado=True):
    class _FakeUndoStore:
        def __init__(self, _database_url): pass
        async def marcar_papelera_por_id(self, _user_id, _transaction_id): return encontrado
        async def marcar_papelera_por_external_ref(self, _user_id, _source, _external_ref): return encontrado
        async def close(self): pass
    return _FakeUndoStore


def _revertir_pg(ctx, cambio, *, encontrado=True):
    with patch("services.personal_data_db.PersonalDataStore", _fake_undo_store_cls(encontrado)), \
            patch("services.shared_ledger_db.resolver_actor_user_id", return_value="user-id"):
        return asyncio.run(_revertir_cambio(ctx, cambio))


class TestRevertirEstadoMovimientoAsociado:
    def test_gasto_bot_con_id_mov_vuelve_a_pendiente(self):
        sheets = _FakeSheets()
        bot_data = {"sheets_service": sheets}

        asyncio.run(revertir_estado_movimiento_asociado(bot_data, {"tipo": "gasto_bot", "id_mov": "mp-123"}))

        assert sheets.estados_actualizados == [("mp-123", "PENDIENTE")]

    def test_mail_bna_con_id_mail_vuelve_a_pendiente(self):
        sheets = _FakeSheets()
        bot_data = {"sheets_service": sheets}

        asyncio.run(revertir_estado_movimiento_asociado(bot_data, {"tipo": "mail_bna", "id_mail": "bna-999"}))

        assert sheets.estados_actualizados == [("bna-999", "PENDIENTE")]

    def test_sin_id_no_hace_nada(self):
        sheets = _FakeSheets()
        bot_data = {"sheets_service": sheets}

        asyncio.run(revertir_estado_movimiento_asociado(bot_data, {"tipo": "gasto_bot"}))  # sin id_mov

        sheets.actualizar_estado_movimiento.assert_not_called()

    def test_cambio_manual_de_api_gastos_no_tiene_id_no_rompe(self):
        # POST /api/gastos (carga manual, sin movimiento detectado detrás)
        # nunca tuvo id_mov -- confirmar que sigue sin intentar nada.
        sheets = _FakeSheets()
        bot_data = {"sheets_service": sheets}

        asyncio.run(revertir_estado_movimiento_asociado(
            bot_data, {"tipo": "gasto_bot", "hoja": "GASTOS BOT", "descripcion": "Kiosco", "monto": 500}))

        sheets.actualizar_estado_movimiento.assert_not_called()

    def test_falla_al_actualizar_no_rompe_best_effort(self):
        sheets = _FakeSheets(falla_actualizar=True)
        bot_data = {"sheets_service": sheets}

        # No debe lanzar -- best-effort a propósito, ver docstring del helper.
        asyncio.run(revertir_estado_movimiento_asociado(bot_data, {"tipo": "gasto_bot", "id_mov": "mp-1"}))


class TestRevertirCambioReabreElMovimiento:
    """Integración con _revertir_cambio (services/undo.py) -- /deshacer,
    tanto del bot como de la webapp (POST /api/deshacer, misma función)."""

    def test_gasto_bot_reabre_el_movimiento(self):
        sheets = _FakeSheets()
        ctx = type("Ctx", (), {"bot_data": {"sheets_service": sheets}})()
        cambio = {"tipo": "gasto_bot", "hoja": "GASTOS BOT", "descripcion": "Kiosco",
                  "monto": 5000, "id_mov": "mp-1", "transaction_id": "tx-1",
                  "actor_email": "martin@example.com"}

        ok, _msg = _revertir_pg(ctx, cambio)

        assert ok is True
        assert sheets.estados_actualizados == [("mp-1", "PENDIENTE")]

    def test_gasto_bot_sin_id_mov_no_intenta_actualizar(self):
        # Carga manual (POST /api/gastos, o carga por texto libre en el
        # bot) -- nunca hubo un movimiento detectado, no debe fallar ni
        # intentar nada.
        sheets = _FakeSheets()
        ctx = type("Ctx", (), {"bot_data": {"sheets_service": sheets}})()
        cambio = {"tipo": "gasto_bot", "hoja": "GASTOS BOT", "descripcion": "Verduleria",
                  "monto": 8000, "transaction_id": "tx-2", "actor_email": "martin@example.com"}

        ok, _msg = _revertir_pg(ctx, cambio)

        assert ok is True
        sheets.actualizar_estado_movimiento.assert_not_called()

    def test_mail_bna_reabre_el_movimiento(self):
        sheets = _FakeSheets()
        ctx = type("Ctx", (), {"bot_data": {"sheets_service": sheets}})()
        cambio = {"tipo": "mail_bna", "descripcion": "Rappi Pro", "monto": 9990,
                  "id_mail": "bna-1", "transaction_id": "tx-3",
                  "actor_email": "martin@example.com"}

        ok, _msg = _revertir_pg(ctx, cambio)

        assert ok is True
        assert sheets.estados_actualizados == [("bna-1", "PENDIENTE")]

    def test_no_encontrado_en_postgres_no_reabre_nada(self):
        # Si no se pudo marcar papelera en Postgres, tampoco tiene sentido
        # reabrir el movimiento -- el undo entero falló, nada cambió.
        sheets = _FakeSheets()
        ctx = type("Ctx", (), {"bot_data": {"sheets_service": sheets}})()
        cambio = {"tipo": "gasto_bot", "hoja": "GASTOS BOT", "descripcion": "Kiosco",
                  "monto": 5000, "id_mov": "mp-1", "actor_email": "martin@example.com"}

        ok, _msg = _revertir_pg(ctx, cambio, encontrado=False)

        assert ok is False
        sheets.actualizar_estado_movimiento.assert_not_called()
