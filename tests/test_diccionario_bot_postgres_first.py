"""Contrato Postgres-first del Diccionario Bot, sin I/O remoto.

El espejo de escritura a la hoja "DICCIONARIO BOT" se retiró el 8-sep-26
(desligar Sheets) -- estas funciones ya no reciben ni tocan `sheets`, solo
Postgres."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from services.undo import _revertir_cambio
import services.personal_data_mirror as pdm
import services.shared_ledger_db as shared_ledger_db


ACTOR = "martin@example.com"
USER_ID = "41bfbfa0-6f02-5c97-82b9-39c7f5a1de14"


@pytest.fixture(autouse=True)
def identidad_actor(monkeypatch):
    shared_ledger_db._identity_cache.clear()
    monkeypatch.setattr(
        shared_ledger_db, "_query_identidad_por_email",
        lambda email: (USER_ID, "Martin") if email == ACTOR else None)


def _store():
    store = AsyncMock()
    store.resolver_categoria.return_value = "cat-1"
    return store


def test_alta_agrega_regla_en_postgres(monkeypatch):
    store = _store()
    monkeypatch.setattr(pdm, "_store", store)

    asyncio.run(pdm.agregar_palabra_diccionario("  Farmacia Sur ", "Salud", ACTOR))

    store.agregar_regla_categoria.assert_awaited_once_with(
        user_id=USER_ID, pattern="farmacia sur", category_id="cat-1")


def test_editar_borrar_y_restaurar_tocan_postgres(monkeypatch):
    store = _store()
    store.actualizar_categoria_regla.return_value = True
    store.marcar_papelera_regla.return_value = True
    store.restaurar_regla.return_value = True
    monkeypatch.setattr(pdm, "_store", store)

    assert asyncio.run(pdm.actualizar_categoria_diccionario(
        "Farmacia Sur", "Hogar", ACTOR)) is True
    assert asyncio.run(pdm.borrar_palabra_diccionario("Farmacia Sur", ACTOR)) is True
    assert asyncio.run(pdm.restaurar_palabra_diccionario("Farmacia Sur", ACTOR)) is True


@pytest.mark.parametrize("operacion", ["alta", "editar", "borrar", "restaurar"])
def test_fallo_postgres_se_propaga(monkeypatch, operacion):
    store = _store()
    monkeypatch.setattr(pdm, "_store", store)
    if operacion == "alta":
        store.agregar_regla_categoria.side_effect = RuntimeError("pg caído")
        coro = pdm.agregar_palabra_diccionario("x", "Salud", ACTOR)
    elif operacion == "editar":
        store.actualizar_categoria_regla.side_effect = RuntimeError("pg caído")
        coro = pdm.actualizar_categoria_diccionario("x", "Salud", ACTOR)
    elif operacion == "borrar":
        store.marcar_papelera_regla.side_effect = RuntimeError("pg caído")
        coro = pdm.borrar_palabra_diccionario("x", ACTOR)
    else:
        store.restaurar_regla.side_effect = RuntimeError("pg caído")
        coro = pdm.restaurar_palabra_diccionario("x", ACTOR)

    with pytest.raises(RuntimeError, match="pg caído"):
        asyncio.run(coro)


def test_categoria_no_resuelta_falla_explicito_sin_escribir(monkeypatch):
    store = _store()
    store.resolver_categoria.return_value = None
    monkeypatch.setattr(pdm, "_store", store)

    with pytest.raises(ValueError, match="no existe en Postgres"):
        asyncio.run(pdm.agregar_palabra_diccionario("farmacia", "Categoría fantasma", ACTOR))
    store.agregar_regla_categoria.assert_not_awaited()


@pytest.mark.parametrize("actor", [None, "", "   "])
def test_actor_email_es_obligatorio(monkeypatch, actor):
    store = _store()
    monkeypatch.setattr(pdm, "_store", store)

    with pytest.raises(ValueError, match="actor_email"):
        asyncio.run(pdm.agregar_palabra_diccionario("farmacia", "Salud", actor))
    store.resolver_categoria.assert_not_awaited()


def test_contador_incrementa_en_postgres(monkeypatch):
    store = _store()
    monkeypatch.setattr(pdm, "_store", store)

    asyncio.run(pdm.sync_contadores_diccionario({" Farmacia ": 2}, ACTOR))

    store.incrementar_contadores_reglas.assert_awaited_once_with(
        USER_ID, {"farmacia": 2})


def test_undo_diccionario_usa_actor_real_y_rechaza_none():
    sheets = SimpleNamespace(
        actualizar_categoria_diccionario_bot=AsyncMock(return_value=True),
        borrar_palabra_diccionario_bot=AsyncMock(return_value=True),
    )
    ctx = SimpleNamespace(bot_data={
        "sheets_service": sheets, "diccionario_bot": {"rappi": "Hogar"},
        "diccionario_bot_contadores": {},
    })
    cambio = {
        "tipo": "diccionario_actualizar", "palabra": "rappi",
        "categoria_anterior": "Comida", "actor_email": ACTOR,
    }

    assert asyncio.run(_revertir_cambio(ctx, cambio))[0] is True
    sheets.actualizar_categoria_diccionario_bot.assert_awaited_once_with(
        "rappi", "Comida", ACTOR)

    cambio_sin_actor = {"tipo": "diccionario", "palabra": "rappi"}
    assert asyncio.run(_revertir_cambio(ctx, cambio_sin_actor))[0] is False
    sheets.borrar_palabra_diccionario_bot.assert_not_awaited()
