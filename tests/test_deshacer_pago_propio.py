"""
tests/test_deshacer_pago_propio.py — services/undo.py::_revertir_cambio,
rama "pago_propio" (ago-26, ver services/mis_pagos.py). 100% Postgres desde
el 8-sep-26 (desligar Sheets) -- ya no intenta un espejo de borrado en la
hoja PAGOS.

Correr: pytest tests/ -v
"""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from services.undo import _revertir_cambio


def _contexto():
    sheets_service = SimpleNamespace()
    return SimpleNamespace(bot_data={"sheets_service": sheets_service}), sheets_service


def _mockear_store(monkeypatch, *, encontrado):
    store = MagicMock()
    store.marcar_papelera_por_id = AsyncMock(return_value=encontrado)
    store.close = AsyncMock()
    monkeypatch.setattr("services.family_payments_db.FamilyPaymentsStore", MagicMock(return_value=store))
    monkeypatch.setattr("services.shared_ledger_db.resolver_actor_user_id", lambda email: "user-1")
    return store


def test_marca_papelera_en_postgres(monkeypatch):
    ctx, _sheets_service = _contexto()
    store = _mockear_store(monkeypatch, encontrado=True)
    ultimo = {
        "tipo": "pago_propio", "mes": "ago-26", "concepto": "Visa", "monto": 120000,
        "actor_email": "martin@example.com", "payment_id": "payment-1",
    }

    ok, mensaje = asyncio.run(_revertir_cambio(ctx, ultimo))

    assert ok is True
    assert "Visa" in mensaje and "ago-26" in mensaje
    store.marcar_papelera_por_id.assert_awaited_once_with("user-1", "payment-1")
    store.close.assert_awaited_once()


def test_no_encontrado_no_avisa_ok(monkeypatch):
    ctx, _sheets_service = _contexto()
    store = _mockear_store(monkeypatch, encontrado=False)
    ultimo = {
        "tipo": "pago_propio", "mes": "ago-26", "concepto": "Expensas", "monto": 107000,
        "actor_email": "martin@example.com", "payment_id": "payment-2",
    }

    ok, mensaje = asyncio.run(_revertir_cambio(ctx, ultimo))

    assert ok is False
    assert "No encontré" in mensaje
    store.close.assert_awaited_once()
