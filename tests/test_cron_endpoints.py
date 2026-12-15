import asyncio
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

import webapp.backend.main as wm
import webapp.backend.cron as wc
from services.scheduler import SchedulerService


RUTAS_SIN_BOT = []

RUTAS_CON_BOT = [
    ("/api/cron/bcra", "sync_bcra_job"),
]

RUTA_MATERIALIZAR = "/api/cron/materializar-recurrencias"
RUTA_GMAIL_SECUNDARIOS = "/api/cron/gmail-secundarios"
RUTA_MP_SECUNDARIOS = "/api/cron/mp-secundarios"


@pytest.mark.parametrize("ruta,metodo", RUTAS_SIN_BOT + RUTAS_CON_BOT)
def test_cron_rechaza_sin_secreto_y_no_ejecuta(monkeypatch, ruta, metodo):
    monkeypatch.setenv("CRON_SECRET", "secreto-test")
    job = AsyncMock()
    monkeypatch.setattr(wc._cron_scheduler, metodo, job)
    obtener_telegram_bot = AsyncMock()
    monkeypatch.setattr(wc, "telegram_bot", obtener_telegram_bot)

    respuesta = TestClient(wm.app).post(ruta)

    assert respuesta.status_code == 401
    job.assert_not_awaited()
    obtener_telegram_bot.assert_not_awaited()


@pytest.mark.parametrize("ruta,metodo", RUTAS_SIN_BOT)
def test_cron_acepta_secreto_y_llama_job_con_none(monkeypatch, ruta, metodo):
    monkeypatch.setenv("CRON_SECRET", "secreto-test")
    job = AsyncMock()
    monkeypatch.setattr(wc._cron_scheduler, metodo, job)

    respuesta = TestClient(wm.app).post(
        ruta, headers={"X-Cron-Secret": "secreto-test"})

    assert respuesta.status_code == 200
    assert respuesta.json() == {"ok": True}
    job.assert_awaited_once_with(None)


@pytest.mark.parametrize("ruta,metodo", RUTAS_CON_BOT)
def test_cron_acepta_secreto_y_llama_job_con_bot(monkeypatch, ruta, metodo):
    monkeypatch.setenv("CRON_SECRET", "secreto-test")
    bot = object()
    obtener_telegram_bot = AsyncMock(return_value=bot)
    job = AsyncMock()
    monkeypatch.setattr(wc, "telegram_bot", obtener_telegram_bot)
    monkeypatch.setattr(wc._cron_scheduler, metodo, job)

    respuesta = TestClient(wm.app).post(
        ruta, headers={"X-Cron-Secret": "secreto-test"})

    assert respuesta.status_code == 200
    assert respuesta.json() == {"ok": True}
    obtener_telegram_bot.assert_awaited_once_with()
    job.assert_awaited_once_with(bot)


def test_cron_gmail_secundarios_rechaza_sin_secreto_y_no_ejecuta(monkeypatch):
    monkeypatch.setenv("CRON_SECRET", "secreto-test")
    detectar = AsyncMock()
    notificar = AsyncMock()
    monkeypatch.setattr(wc._cron_scheduler, "sync_gmail_secundarios_job", detectar)
    monkeypatch.setattr(wc._cron_scheduler.movimientos_notifier, "chequear_nuevos", notificar)
    obtener_telegram_bot = AsyncMock()
    monkeypatch.setattr(wc, "telegram_bot", obtener_telegram_bot)

    respuesta = TestClient(wm.app).post(RUTA_GMAIL_SECUNDARIOS)

    assert respuesta.status_code == 401
    detectar.assert_not_awaited()
    notificar.assert_not_awaited()
    obtener_telegram_bot.assert_not_awaited()


def test_cron_gmail_secundarios_detecta_y_despues_notifica(monkeypatch):
    monkeypatch.setenv("CRON_SECRET", "secreto-test")
    bot = object()
    obtener_telegram_bot = AsyncMock(return_value=bot)
    llamadas = []
    detectar = AsyncMock(side_effect=lambda _bot: llamadas.append("detectar"))
    notificar = AsyncMock(side_effect=lambda _bot: llamadas.append("notificar"))
    monkeypatch.setattr(wc, "telegram_bot", obtener_telegram_bot)
    monkeypatch.setattr(wc._cron_scheduler, "sync_gmail_secundarios_job", detectar)
    monkeypatch.setattr(wc._cron_scheduler.movimientos_notifier, "chequear_nuevos", notificar)

    respuesta = TestClient(wm.app).post(
        RUTA_GMAIL_SECUNDARIOS, headers={"X-Cron-Secret": "secreto-test"})

    assert respuesta.status_code == 200
    assert respuesta.json() == {"ok": True}
    detectar.assert_awaited_once_with(None)
    obtener_telegram_bot.assert_awaited_once_with()
    notificar.assert_awaited_once_with(bot)
    assert llamadas == ["detectar", "notificar"]


def test_cron_mp_secundarios_detecta_y_despues_notifica(monkeypatch):
    monkeypatch.setenv("CRON_SECRET", "secreto-test")
    bot = object()
    obtener_telegram_bot = AsyncMock(return_value=bot)
    llamadas = []
    detectar = AsyncMock(side_effect=lambda _bot: llamadas.append("detectar"))
    notificar = AsyncMock(side_effect=lambda _bot: llamadas.append("notificar"))
    monkeypatch.setattr(wc, "telegram_bot", obtener_telegram_bot)
    monkeypatch.setattr(wc._cron_scheduler, "sync_mp_secundarios_job", detectar)
    monkeypatch.setattr(wc._cron_scheduler.movimientos_notifier, "chequear_nuevos", notificar)

    respuesta = TestClient(wm.app).post(
        RUTA_MP_SECUNDARIOS, headers={"X-Cron-Secret": "secreto-test"})

    assert respuesta.status_code == 200
    detectar.assert_awaited_once_with(None)
    obtener_telegram_bot.assert_awaited_once_with()
    notificar.assert_awaited_once_with(bot)
    assert llamadas == ["detectar", "notificar"]


def test_cron_mp_secundarios_rechaza_sin_secreto_y_no_notifica(monkeypatch):
    monkeypatch.setenv("CRON_SECRET", "secreto-test")
    detectar = AsyncMock()
    notificar = AsyncMock()
    obtener_telegram_bot = AsyncMock()
    monkeypatch.setattr(wc._cron_scheduler, "sync_mp_secundarios_job", detectar)
    monkeypatch.setattr(wc._cron_scheduler.movimientos_notifier, "chequear_nuevos", notificar)
    monkeypatch.setattr(wc, "telegram_bot", obtener_telegram_bot)

    respuesta = TestClient(wm.app).post(RUTA_MP_SECUNDARIOS)

    assert respuesta.status_code == 401
    detectar.assert_not_awaited()
    notificar.assert_not_awaited()
    obtener_telegram_bot.assert_not_awaited()


def test_cron_notificador_bna_viejo_ya_no_existe(monkeypatch):
    monkeypatch.setenv("CRON_SECRET", "secreto-test")

    respuesta = TestClient(wm.app).post(
        "/api/cron/notificador-bna",
        headers={"X-Cron-Secret": "secreto-test"},
    )

    # 405 y no 404: el catch-all de la SPA (GET /{full_path:path}) matchea
    # la ruta pero no acepta POST -- de cualquier forma, el endpoint viejo
    # ya no procesa nada acá.
    assert respuesta.status_code in (404, 405)


def test_cron_materializar_rechaza_sin_secreto_y_no_ejecuta(monkeypatch):
    monkeypatch.setenv("CRON_SECRET", "secreto-test")
    job = AsyncMock()
    monkeypatch.setattr(wc._cron_scheduler, "materializar_recurrencias_job", job)

    respuesta = TestClient(wm.app).post(RUTA_MATERIALIZAR)

    assert respuesta.status_code == 401
    job.assert_not_awaited()


def test_cron_materializar_acepta_secreto_y_llama_job_sin_argumentos(monkeypatch):
    monkeypatch.setenv("CRON_SECRET", "secreto-test")
    job = AsyncMock()
    monkeypatch.setattr(wc._cron_scheduler, "materializar_recurrencias_job", job)

    respuesta = TestClient(wm.app).post(
        RUTA_MATERIALIZAR, headers={"X-Cron-Secret": "secreto-test"})

    assert respuesta.status_code == 200
    assert respuesta.json() == {"ok": True}
    job.assert_awaited_once_with()


def test_cron_materializar_propaga_fallo_como_error_http(monkeypatch):
    monkeypatch.setenv("CRON_SECRET", "secreto-test")
    # OJO: no usar RuntimeError acá -- hay un exception_handler global
    # (webapp/backend/main.py) que lo traduce a 409, pensado para las
    # guardas de _verificar_* (conflictos esperados), no para fallos
    # genéricos inesperados como este.
    monkeypatch.setattr(
        wc._cron_scheduler,
        "materializar_recurrencias_job",
        AsyncMock(side_effect=Exception("falló materialización")),
    )

    respuesta = TestClient(wm.app, raise_server_exceptions=False).post(
        RUTA_MATERIALIZAR,
        headers={"X-Cron-Secret": "secreto-test"},
    )

    assert respuesta.status_code == 500


def test_materializar_job_no_oculta_fallo_del_store():
    store = AsyncMock()
    store.materializar_proximas_recurrencias.side_effect = RuntimeError("postgres caído")
    servicio = SchedulerService(sheets=object(), shared_ledger_store=store)

    with pytest.raises(RuntimeError, match="postgres caído"):
        asyncio.run(servicio.materializar_recurrencias_job())
