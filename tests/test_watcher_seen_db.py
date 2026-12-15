"""
tests/test_watcher_seen_db.py — SchedulerService._detectar_con_vistos.

Reemplaza tests/test_vistos_webapp_sheets.py (borrado 8-sep-26, B1 de la
auditoría de arquitectura -- desligar Sheets): el puente entre los
detectores existentes (que reciben un path JSON) y el estado durable de
dedup ahora vive en fincheck.watcher_seen_items (Postgres, ver
services/watcher_seen_db.py) en vez de la hoja "_VISTOS_WEBAPP". El import
de WatcherSeenStore es LOCAL dentro de _detectar_con_vistos -- se
monkeypatchea en services.watcher_seen_db, no en services.scheduler,
mismo criterio que el resto de los imports locales de scheduler.py.

Correr: pytest tests/ -v
"""
import asyncio
import json
from unittest.mock import AsyncMock, MagicMock

import services.watcher_seen_db as watcher_seen_db_module
from services.scheduler import SchedulerService


def _ejecutar_puente(monkeypatch, servicio, user_id, iniciales, nuevos):
    store = MagicMock()
    store.leer = AsyncMock(return_value=set(iniciales))
    store.marcar = AsyncMock()
    store.close = AsyncMock()
    monkeypatch.setattr(watcher_seen_db_module, "WatcherSeenStore", MagicMock(return_value=store))

    async def detector(*args):
        path = args[-1]
        with open(path, encoding="utf-8") as archivo:
            assert set(json.load(archivo)) == set(iniciales)
        with open(path, "w", encoding="utf-8") as archivo:
            json.dump([*iniciales, *nuevos], archivo)
        return len(nuevos)

    svc = SchedulerService(MagicMock())
    resultado = asyncio.run(svc._detectar_con_vistos(
        servicio, user_id, detector, object()))
    return resultado, store


def test_mp_hidrata_y_persiste_vistos_en_postgres(monkeypatch):
    resultado, store = _ejecutar_puente(monkeypatch, "mp", "user-martin", ["ya-visto"], ["nuevo"])
    assert resultado == 1
    store.leer.assert_awaited_once_with("user-martin", "mp")
    store.marcar.assert_awaited_once_with("user-martin", "mp", ["nuevo"])
    store.close.assert_awaited_once()


def test_gmail_hidrata_y_persiste_vistos_en_postgres(monkeypatch):
    resultado, store = _ejecutar_puente(monkeypatch, "gmail", "user-dani", ["mail-visto"], ["mail-nuevo"])
    assert resultado == 1
    store.leer.assert_awaited_once_with("user-dani", "gmail")
    store.marcar.assert_awaited_once_with("user-dani", "gmail", ["mail-nuevo"])


def test_store_cierra_incluso_si_el_detector_falla(monkeypatch):
    store = MagicMock()
    store.leer = AsyncMock(return_value=set())
    store.marcar = AsyncMock()
    store.close = AsyncMock()
    monkeypatch.setattr(watcher_seen_db_module, "WatcherSeenStore", MagicMock(return_value=store))

    async def detector_roto(*args):
        raise RuntimeError("boom")

    svc = SchedulerService(MagicMock())
    try:
        asyncio.run(svc._detectar_con_vistos("mp", "user-martin", detector_roto, object()))
    except RuntimeError:
        pass
    store.close.assert_awaited_once()
    store.marcar.assert_not_called()
