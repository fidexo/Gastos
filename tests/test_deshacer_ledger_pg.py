"""
tests/test_deshacer_ledger_pg.py — services/undo.py::_revertir_cambio,
rama "ledger_mov_pg" (25-ago-26, migración de "compartir al aceptar" en
Registros del ledger de Sheets a Postgres, ver
webapp/backend/shared_ledger_pg.py::compartir_movimiento_pendiente).

Correr: pytest tests/ -v
"""
import asyncio
from unittest.mock import AsyncMock

from services.undo import _revertir_cambio


class _FakeContext:
    def __init__(self):
        # _revertir_cambio siempre lee bot_data["sheets_service"] al
        # arrancar, aunque la rama que importa acá (ledger_mov_pg) no lo
        # use -- ver services/undo.py.
        self.bot_data = {"sheets_service": AsyncMock()}


def test_gasto_simple_archiva_solo_esa_fila(monkeypatch):
    import webapp.backend.shared_ledger_pg as ledger_pg_module
    store = AsyncMock()
    store.marcar_papelera_gasto = AsyncMock()
    store.marcar_papelera_gastos_futuros = AsyncMock()
    monkeypatch.setattr(ledger_pg_module, "_svc", lambda: store)

    ultimo = {
        "tipo": "ledger_mov_pg", "id": "exp-1", "user_id": "user-1",
        "recurrente": False, "primera_expense_id": None,
        "descripcion": "Kiosco", "monto": 2500,
    }
    ok, msg = asyncio.run(_revertir_cambio(_FakeContext(), ultimo))

    assert ok is True
    store.marcar_papelera_gasto.assert_awaited_once_with("exp-1", "user-1")
    store.marcar_papelera_gastos_futuros.assert_not_awaited()
    assert "Kiosco" in msg


def test_recurrente_archiva_desde_la_primera_ocurrencia(monkeypatch):
    """Una recurrencia recién creada se deshace archivando la PRIMERA
    ocurrencia y todas las posteriores de la serie -- marcar_papelera_
    gastos_futuros ya hace exactamente eso (mismo mecanismo que usa
    DELETE /api/ledger/gastos/{id}?alcance=futuras)."""
    import webapp.backend.shared_ledger_pg as ledger_pg_module
    store = AsyncMock()
    store.marcar_papelera_gasto = AsyncMock()
    store.marcar_papelera_gastos_futuros = AsyncMock()
    monkeypatch.setattr(ledger_pg_module, "_svc", lambda: store)

    ultimo = {
        "tipo": "ledger_mov_pg", "id": "rec-1", "user_id": "user-1",
        "recurrente": True, "primera_expense_id": "exp-1",
        "descripcion": "Alquiler cochera", "monto": 6000,
    }
    ok, msg = asyncio.run(_revertir_cambio(_FakeContext(), ultimo))

    assert ok is True
    store.marcar_papelera_gastos_futuros.assert_awaited_once_with("exp-1", "user-1")
    store.marcar_papelera_gasto.assert_not_awaited()


def test_falla_de_postgres_no_rompe_devuelve_error(monkeypatch):
    import webapp.backend.shared_ledger_pg as ledger_pg_module
    store = AsyncMock()
    store.marcar_papelera_gasto = AsyncMock(side_effect=RuntimeError("Postgres caído"))
    monkeypatch.setattr(ledger_pg_module, "_svc", lambda: store)

    ultimo = {
        "tipo": "ledger_mov_pg", "id": "exp-1", "user_id": "user-1",
        "recurrente": False, "primera_expense_id": None,
        "descripcion": "Kiosco", "monto": 2500,
    }
    ok, msg = asyncio.run(_revertir_cambio(_FakeContext(), ultimo))

    assert ok is False
    assert "Postgres caído" in msg
