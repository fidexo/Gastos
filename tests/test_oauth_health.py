import asyncio
from unittest.mock import AsyncMock

import httpx

import services.oauth_health as health


class _Respuesta:
    def __init__(self, status_code):
        self.status_code = status_code


class _Cliente:
    respuestas = {}
    autorizaciones = []

    def __init__(self, **_kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        pass

    async def get(self, url, *, headers):
        type(self).autorizaciones.append(headers["Authorization"])
        valor = type(self).respuestas[url]
        if isinstance(valor, Exception):
            raise valor
        return _Respuesta(valor)


def test_verifica_ambos_proveedores_sin_refrescar_ni_exponer_tokens(monkeypatch):
    async def conexion(servicio, _actor):
        return {"access_token": f"secreto-{servicio}", "refresh_token": "no-usar"}

    _Cliente.respuestas = {url: 200 for url in health._ENDPOINTS.values()}
    _Cliente.autorizaciones = []
    monkeypatch.setattr(health, "leer_conexion", conexion)
    monkeypatch.setattr(health.httpx, "AsyncClient", _Cliente)

    resultado = asyncio.run(health.verificar_conexiones_oauth("usuario@example.com"))

    assert resultado == {
        "gmail": {"status": "ok", "detail": "Acceso verificado"},
        "mp": {"status": "ok", "detail": "Acceso verificado"},
    }
    assert all(token.startswith("Bearer secreto-") for token in _Cliente.autorizaciones)
    assert "secreto" not in str(resultado)


def test_distingue_revocada_faltante_y_proveedor_caido(monkeypatch):
    async def conexion(servicio, _actor):
        return None if servicio == "mp" else {"access_token": "secreto"}

    _Cliente.respuestas = {
        health._ENDPOINTS["gmail"]: 401,
        health._ENDPOINTS["mp"]: httpx.ReadTimeout("demora"),
    }
    monkeypatch.setattr(health, "leer_conexion", conexion)
    monkeypatch.setattr(health.httpx, "AsyncClient", _Cliente)

    resultado = asyncio.run(health.verificar_conexiones_oauth("usuario@example.com"))

    assert resultado["gmail"]["status"] == "invalid"
    assert resultado["mp"]["status"] == "missing"
    assert "secreto" not in str(resultado)
