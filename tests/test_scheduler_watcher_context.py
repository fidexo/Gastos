"""
tests/test_scheduler_watcher_context.py — services.scheduler.WatcherPostgresContext.

Bug real (auditoría cruzada 19-sep-26): el adaptador Postgres-only usado por
los watchers secundarios (Dani) tenía `cancelar_movimiento_pendiente` con una
firma vieja, sin `tarjeta`/`ultimos4` -- el caller real
(services/gmail_watcher_webapp.py, reversas BNA) SÍ los pasaba, así que cada
reversa tiraba TypeError, se capturaba en el `except Exception` del watcher y
el mail se marcaba visto igual: la compra revertida por el banco quedaba
disponible para cargarse como gasto real. Nunca se detectó porque
tests/test_scheduler_gmail_secundarios.py reemplaza este adaptador por
`SheetsService` (que sí tenía la firma correcta) vía el fixture
`_contexto_para_secundario` -- el código real (`WatcherPostgresContext`)
nunca se ejercitaba. Este archivo prueba el adaptador real, sin fakearlo.

Correr: pytest tests/ -v
"""
import asyncio
from unittest.mock import AsyncMock

import services.detected_movements_db as detected_movements_db_module
from services.scheduler import WatcherPostgresContext


def _ctx():
    return WatcherPostgresContext("postgres://fake", "uid-dani", "dani@x.com")


def test_cancelar_movimiento_pendiente_propaga_tarjeta_y_ultimos4(monkeypatch):
    cancelar_mock = AsyncMock(return_value=True)

    class _FakeStore:
        def __init__(self, database_url):
            self.database_url = database_url
        cancelar_pendiente = cancelar_mock
        close = AsyncMock()

    monkeypatch.setattr(detected_movements_db_module, "DetectedMovementsStore", _FakeStore)

    resultado = asyncio.run(_ctx().cancelar_movimiento_pendiente(
        "BNA", "CABIFY", "4.500,00", tarjeta="MASTER", ultimos4="1234"))

    assert resultado is True
    cancelar_mock.assert_awaited_once_with("uid-dani", "BNA", "CABIFY", 4500.0, "MASTER", "1234")


def test_cancelar_movimiento_pendiente_sin_tarjeta_usa_default_vacio(monkeypatch):
    cancelar_mock = AsyncMock(return_value=False)

    class _FakeStore:
        def __init__(self, database_url):
            self.database_url = database_url
        cancelar_pendiente = cancelar_mock
        close = AsyncMock()

    monkeypatch.setattr(detected_movements_db_module, "DetectedMovementsStore", _FakeStore)

    resultado = asyncio.run(_ctx().cancelar_movimiento_pendiente("BNA", "KIOSCO", "1.000,00"))

    assert resultado is False
    cancelar_mock.assert_awaited_once_with("uid-dani", "BNA", "KIOSCO", 1000.0, "", "")
