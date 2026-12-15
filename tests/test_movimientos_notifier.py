import asyncio
from unittest.mock import AsyncMock, MagicMock

from services.movimientos_notifier import MovimientosNotifier


def test_envia_texto_sin_botones_y_marca_despues(monkeypatch):
    monkeypatch.setattr("services.movimientos_notifier.ALLOWED_USER_ID", 123)
    monkeypatch.setattr("services.movimientos_notifier.WEBAPP_FRONTEND_URL", "https://app.example")
    sheets = MagicMock()
    sheets.leer_avisos_telegram_pendientes = AsyncMock(return_value=[{
        "id": "m1", "fuente": "MP", "tipo": "gasto", "detalle": "Cabify", "monto": "4500",
        "fecha_real": "15/07/2026", "tarjeta": "MASTER", "ultimos4": "1234", "cuotas": "3",
    }])
    sheets.marcar_aviso_telegram = AsyncMock(return_value=True)
    bot = MagicMock()
    bot.send_message = AsyncMock()

    asyncio.run(MovimientosNotifier(sheets).chequear_nuevos(bot))

    kwargs = bot.send_message.await_args.kwargs
    assert kwargs["chat_id"] == 123
    assert "Revisalo en la web: https://app.example/" in kwargs["text"]
    assert "consumo MP" in kwargs["text"]
    assert "reply_markup" not in kwargs
    sheets.marcar_aviso_telegram.assert_awaited_once_with("m1")


def test_si_falla_el_envio_no_marca(monkeypatch):
    monkeypatch.setattr("services.movimientos_notifier.ALLOWED_USER_ID", 123)
    sheets = MagicMock()
    sheets.leer_avisos_telegram_pendientes = AsyncMock(return_value=[{
        "id": "m1", "tipo": "recibida", "detalle": "Tomas", "monto": "250000",
    }])
    sheets.marcar_aviso_telegram = AsyncMock()
    bot = MagicMock()
    bot.send_message = AsyncMock(side_effect=RuntimeError("Telegram caído"))

    asyncio.run(MovimientosNotifier(sheets).chequear_nuevos(bot))

    sheets.marcar_aviso_telegram.assert_not_awaited()
