"""Undo Postgres-first de cargas manuales."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from services.undo import _revertir_cambio


def test_undo_carga_usa_actor_email_del_cambio_original():
    sheets = AsyncMock()
    sheets.limpiar_numero = MagicMock(return_value=12000)
    ctx = SimpleNamespace(bot_data={"sheets_service": sheets})
    cambio = {
        "tipo": "carga", "valor_anterior": "12000", "concepto": "expensas",
        "mes": "ago-26", "actor_email": "dani@example.com",
    }

    with patch(
        "services.manual_charges_mirror.guardar_carga_manual",
        new_callable=AsyncMock, return_value=5000.0,
    ) as guardar:
        ok, _ = asyncio.run(_revertir_cambio(ctx, cambio))

    assert ok is True
    guardar.assert_awaited_once_with(
        "expensas", "ago-26", 12000,
        "dani@example.com", confirmed=True)


def test_undo_carga_sin_actor_falla_sin_escribir():
    sheets = AsyncMock()
    sheets.limpiar_numero.return_value = 0
    ctx = SimpleNamespace(bot_data={"sheets_service": sheets})
    cambio = {
        "tipo": "carga", "valor_anterior": "", "concepto": "expensas",
        "mes": "ago-26",
    }

    with patch(
        "services.manual_charges_mirror.guardar_carga_manual",
        new_callable=AsyncMock,
    ) as guardar:
        ok, mensaje = asyncio.run(_revertir_cambio(ctx, cambio))

    assert ok is False
    assert "actor_email" in mensaje
    guardar.assert_not_awaited()
