"""
tests/test_adicionales.py — services/adicionales.py.

Ago-26 (rediseño): la lista de adicionales y sus montos ya no salen de
RESUMEN ni de una lista hardcodeada (FAMILIA_DEFAULT, borrada) -- salen de
fincheck.card_signatures (SharedLedgerStore.listar_adicionales, fake acá).
100% Postgres desde el 8-sep-26 (desligar Sheets) -- montos_por_adicional
(Sheets, leía GASTOS TC) y mes_mas_reciente_en_resumen (Sheets, leía
RESUMEN) se borraron por quedar sin caller productivo.

Correr: pytest tests/ -v
"""
import asyncio
from datetime import date
from unittest.mock import AsyncMock, MagicMock


TITULAR = "titular-uid"


def test_helper_postgres_administra_ambos_stores(monkeypatch):
    import services.adicionales as modulo
    import services.personal_data_db as personal_module
    import services.shared_ledger_db as ledger_module

    from services.adicionales import obtener_montos_adicionales_postgres

    ledger = MagicMock()
    ledger.listar_adicionales = AsyncMock(return_value=[
        {"nombre": "Persona", "persona_user_id": "persona-id"},
    ])
    ledger.close = AsyncMock()
    personal = MagicMock()
    personal.montos_adicionales = AsyncMock(return_value={"Persona": {"VISA": 10}})
    personal.close = AsyncMock()
    monkeypatch.setattr(ledger_module, "SharedLedgerStore", MagicMock(return_value=ledger))
    monkeypatch.setattr(personal_module, "PersonalDataStore", MagicMock(return_value=personal))

    resultado = asyncio.run(obtener_montos_adicionales_postgres(
        "postgresql://fake", TITULAR, date(2026, 8, 1)))

    assert resultado == {"Persona": {"VISA": 10}}
    ledger.close.assert_awaited_once()
    personal.close.assert_awaited_once()
