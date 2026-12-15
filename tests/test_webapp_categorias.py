from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

import webapp.backend.categorias as wc
import webapp.backend.main as wm
from services.personal_data_db import CategoriaBaseError, CategoriaDuplicadaError
from webapp.backend.auth import require_auth

USER_ID = "41bfbfa0-6f02-5c97-82b9-39c7f5a1de14"
client = TestClient(wm.app)


@pytest.fixture(autouse=True)
def _auth_override():
    anterior = wm.app.dependency_overrides.get(require_auth)
    wm.app.dependency_overrides[require_auth] = lambda: "martin@example.com"
    yield
    if anterior is None:
        wm.app.dependency_overrides.pop(require_auth, None)
    else:
        wm.app.dependency_overrides[require_auth] = anterior


def _identidad(monkeypatch):
    monkeypatch.setattr(wc, "DATABASE_URL", "postgresql://test")
    monkeypatch.setattr(wc, "resolver_actor_user_id", lambda _email: USER_ID)


def test_post_crea_sin_servicio_sheets(monkeypatch):
    _identidad(monkeypatch)
    crear = AsyncMock()
    monkeypatch.setattr(wc, "crear_categoria_propia", crear)
    respuesta = client.post("/api/categorias", json={"categoria": "Mascotas"})
    assert respuesta.status_code == 200
    crear.assert_awaited_once_with("Mascotas", "martin@example.com")


def test_patch_traduce_duplicado_a_409(monkeypatch):
    _identidad(monkeypatch)
    monkeypatch.setattr(wc, "renombrar_categoria_propia", AsyncMock(
        side_effect=CategoriaDuplicadaError("Ya existe.")))
    respuesta = client.patch("/api/categorias/Mascotas", json={"categoria": "Comida"})
    assert respuesta.status_code == 409


def test_delete_rechaza_categoria_base_con_403(monkeypatch):
    _identidad(monkeypatch)
    monkeypatch.setattr(wc, "archivar_categoria_propia", AsyncMock(
        side_effect=CategoriaBaseError("Las categorías base no se pueden archivar.")))
    respuesta = client.delete("/api/categorias/Comida")
    assert respuesta.status_code == 403


def test_delete_inexistente_devuelve_404(monkeypatch):
    _identidad(monkeypatch)
    monkeypatch.setattr(wc, "archivar_categoria_propia", AsyncMock(return_value=False))
    respuesta = client.delete("/api/categorias/Fantasma")
    assert respuesta.status_code == 404
