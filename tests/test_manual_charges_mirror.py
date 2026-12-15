"""Tests del corte Postgres-first de cargas manuales."""
import asyncio
from unittest.mock import AsyncMock

import pytest

import services.manual_charges_mirror as mcm
import services.shared_ledger_db as shared_ledger_db

MARTIN_UID = "41bfbfa0-6f02-5c97-82b9-39c7f5a1de14"
ACTOR = "martin@example.com"


@pytest.fixture(autouse=True)
def identidad_actor(monkeypatch):
    shared_ledger_db._identity_cache.clear()
    monkeypatch.setattr(
        shared_ledger_db, "_query_identidad_por_email",
        lambda email: (MARTIN_UID, "Martin") if email == ACTOR else None)


class StoreIdempotente:
    def __init__(self):
        self.filas = {}

    async def guardar_con_anterior(self, *, sumar=False, **kwargs):
        clave = (kwargs["user_id"], kwargs["concept"], kwargs["period"])
        anterior = self.filas[clave]["amount"] if clave in self.filas else 0.0
        if sumar:
            kwargs["amount"] += anterior
        self.filas[clave] = kwargs
        return anterior, kwargs["amount"]


def test_alta_nueva_devuelve_cero_como_monto_anterior(monkeypatch):
    store = StoreIdempotente()
    monkeypatch.setattr(mcm, "_store", store)

    anterior = asyncio.run(mcm.guardar_carga_manual("  Expensas ", "ago-26", 350000, ACTOR))

    assert anterior == 0.0
    assert list(store.filas.values()) == [{
        "user_id": MARTIN_UID, "concept": "expensas", "period": "ago-26",
        "amount": 350000.0, "confirmed": True,
    }]


def test_recarga_misma_clave_hace_upsert_sin_duplicar_y_devuelve_el_monto_previo(monkeypatch):
    store = StoreIdempotente()
    monkeypatch.setattr(mcm, "_store", store)

    asyncio.run(mcm.guardar_carga_manual("expensas", "ago-26", 100, ACTOR))
    anterior = asyncio.run(mcm.guardar_carga_manual("expensas", "ago-26", 250, ACTOR))

    assert anterior == 100.0
    assert len(store.filas) == 1
    assert next(iter(store.filas.values()))["amount"] == 250.0


def test_sumar_suma_en_el_store_y_devuelve_el_anterior(monkeypatch):
    store = StoreIdempotente()
    monkeypatch.setattr(mcm, "_store", store)

    asyncio.run(mcm.guardar_carga_manual("expensas", "ago-26", 100, ACTOR))
    anterior = asyncio.run(mcm.guardar_carga_manual("expensas", "ago-26", 250, ACTOR, sumar=True))

    assert anterior == 100.0
    assert next(iter(store.filas.values()))["amount"] == 350.0


@pytest.mark.parametrize("actor", [None, "", "   "])
def test_actor_es_obligatorio(monkeypatch, actor):
    monkeypatch.setattr(mcm, "_store", StoreIdempotente())
    with pytest.raises(ValueError, match="actor_email"):
        asyncio.run(mcm.guardar_carga_manual("expensas", "ago-26", 100, actor))


def test_sin_postgres_falla(monkeypatch):
    monkeypatch.setattr(mcm, "_store", None)
    with pytest.raises(RuntimeError, match="Postgres"):
        asyncio.run(mcm.guardar_carga_manual("expensas", "ago-26", 100, ACTOR))


def test_error_postgres_se_propaga(monkeypatch):
    store = AsyncMock()
    store.guardar_con_anterior.side_effect = RuntimeError("boom")
    monkeypatch.setattr(mcm, "_store", store)

    with pytest.raises(RuntimeError, match="boom"):
        asyncio.run(mcm.guardar_carga_manual("expensas", "ago-26", 100, ACTOR))
