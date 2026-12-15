"""
tests/test_alertas_conexion.py — avisar_estado_conexion (services/alertas_conexion.py).

Contrato: avisa por Telegram UNA sola vez cuando una conexión se rompe (no en
cada chequeo periódico, que sería spam) y de nuevo cuando se recupera. El
caso real que motivó esto: el token de Gmail expiró y GmailBNAWatcher falló
en silencio ~60 veces por hora sin que Martin se enterara (ver services/
gmail_watcher.py, jul-26).

Correr: pytest tests/ -v
"""
import asyncio
from unittest.mock import AsyncMock, MagicMock

import config
import services.alertas_conexion as alertas_conexion_module
from services.alertas_conexion import avisar_estado_conexion, avisar_standalone


def test_avisa_la_primera_vez_que_se_rompe():
    bot = AsyncMock()
    estado = {}

    asyncio.run(avisar_estado_conexion(bot, estado, "Gmail", ok=False, detalle="renovar token"))

    bot.send_message.assert_called_once()
    assert "Gmail" in estado["conexiones_rotas"]


def test_no_repite_el_aviso_si_sigue_rota():
    bot = AsyncMock()
    estado = {}

    asyncio.run(avisar_estado_conexion(bot, estado, "Gmail", ok=False))
    asyncio.run(avisar_estado_conexion(bot, estado, "Gmail", ok=False))
    asyncio.run(avisar_estado_conexion(bot, estado, "Gmail", ok=False))

    bot.send_message.assert_called_once()  # no spam en cada chequeo


def test_avisa_la_recuperacion_una_sola_vez():
    bot = AsyncMock()
    estado = {}

    asyncio.run(avisar_estado_conexion(bot, estado, "Gmail", ok=False))
    asyncio.run(avisar_estado_conexion(bot, estado, "Gmail", ok=True))
    asyncio.run(avisar_estado_conexion(bot, estado, "Gmail", ok=True))  # sigue ok, no re-avisa

    assert bot.send_message.call_count == 2  # 1 corte + 1 recuperación
    assert "Gmail" not in estado["conexiones_rotas"]


def test_nunca_avisa_si_siempre_estuvo_ok():
    bot = AsyncMock()
    estado = {}

    asyncio.run(avisar_estado_conexion(bot, estado, "Gmail", ok=True))
    asyncio.run(avisar_estado_conexion(bot, estado, "Gmail", ok=True))

    bot.send_message.assert_not_called()


def test_conexiones_distintas_no_se_pisan():
    bot = AsyncMock()
    estado = {}

    asyncio.run(avisar_estado_conexion(bot, estado, "Gmail", ok=False))
    asyncio.run(avisar_estado_conexion(bot, estado, "Mercado Pago", ok=False))

    assert estado["conexiones_rotas"] == {"Gmail", "Mercado Pago"}
    assert bot.send_message.call_count == 2


class TestAvisarStandalone:
    """avisar_standalone: para procesos sin un `bot` en memoria (los jobs
    de Cloud Run en services/scheduler.py) -- mismo patrón ya probado en
    producción por services/pdf_estado_cuenta.py::enviar_pdf_para_revision
    (Bot standalone con el mismo TELEGRAM_TOKEN, sin Application/polling)."""

    def test_envia_con_bot_standalone(self, monkeypatch):
        monkeypatch.setattr(config, "TELEGRAM_TOKEN", "fake-token")
        monkeypatch.setattr(alertas_conexion_module, "ALLOWED_USER_ID", 123)
        bot_instance = AsyncMock()
        bot_class = MagicMock(return_value=bot_instance)
        monkeypatch.setattr("telegram.Bot", bot_class)

        ok = asyncio.run(avisar_standalone("hola"))

        assert ok is True
        bot_class.assert_called_once_with(token="fake-token")
        bot_instance.send_message.assert_awaited_once_with(chat_id=123, text="hola", parse_mode="Markdown")

    def test_sin_token_no_intenta_enviar(self, monkeypatch):
        monkeypatch.setattr(config, "TELEGRAM_TOKEN", None)
        monkeypatch.setattr(alertas_conexion_module, "ALLOWED_USER_ID", 123)

        ok = asyncio.run(avisar_standalone("hola"))

        assert ok is False

    def test_fallo_de_telegram_no_rompe(self, monkeypatch):
        monkeypatch.setattr(config, "TELEGRAM_TOKEN", "fake-token")
        monkeypatch.setattr(alertas_conexion_module, "ALLOWED_USER_ID", 123)
        bot_instance = AsyncMock()
        bot_instance.send_message.side_effect = RuntimeError("Telegram caído")
        monkeypatch.setattr("telegram.Bot", MagicMock(return_value=bot_instance))

        ok = asyncio.run(avisar_standalone("hola"))

        assert ok is False
