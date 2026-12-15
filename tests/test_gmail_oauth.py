"""
tests/test_gmail_oauth.py — GmailOAuthService.intercambiar_code/refrescar_token
(jul-31, Gmail Connect para usuarios secundarios de la webapp).

Mismo esqueleto que TestIntercambiarCode/TestRefrescarToken en
tests/test_mercadopago.py -- acá contra los endpoints de Google en vez de
los de MP.

Correr: pytest tests/ -v
"""
import asyncio
from unittest.mock import patch

import services.gmail_oauth as gmail_oauth_module
from services.gmail_oauth import GmailOAuthService, API_TOKEN


class _FakeResponse:
    def __init__(self, json_data, status_code=200):
        self._json = json_data
        self.status_code = status_code

    def json(self):
        return self._json

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _FakeAsyncClient:
    ultima_instancia = None

    def __init__(self, response):
        self._response = response
        self.post_calls = []
        _FakeAsyncClient.ultima_instancia = self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, data=None):
        self.post_calls.append((url, data))
        return self._response


class TestIntercambiarCode:
    def test_arma_el_payload_correcto_y_devuelve_los_tokens(self):
        respuesta = _FakeResponse({
            "access_token": "tok-gmail", "refresh_token": "ref-gmail",
            "expires_in": 3599, "scope": "https://www.googleapis.com/auth/gmail.readonly",
        })
        fake_client = _FakeAsyncClient(respuesta)
        with patch.object(gmail_oauth_module.httpx, "AsyncClient", lambda **kwargs: fake_client):
            resultado = asyncio.run(GmailOAuthService.intercambiar_code("el-code", "https://x/callback"))

        assert resultado["access_token"] == "tok-gmail"
        assert resultado["refresh_token"] == "ref-gmail"
        url, data = fake_client.post_calls[0]
        assert url == API_TOKEN
        assert data["grant_type"] == "authorization_code"
        assert data["code"] == "el-code"
        assert data["redirect_uri"] == "https://x/callback"

    def test_error_de_google_tira_excepcion(self):
        respuesta = _FakeResponse({"error": "invalid_grant"}, status_code=400)
        fake_client = _FakeAsyncClient(respuesta)
        with patch.object(gmail_oauth_module.httpx, "AsyncClient", lambda **kwargs: fake_client):
            try:
                asyncio.run(GmailOAuthService.intercambiar_code("code-vencido", "https://x/callback"))
                assert False, "debería haber tirado"
            except RuntimeError:
                pass


class TestRefrescarToken:
    def test_arma_el_payload_correcto_y_devuelve_los_tokens(self):
        respuesta = _FakeResponse({"access_token": "tok-refrescado", "expires_in": 3599})
        fake_client = _FakeAsyncClient(respuesta)
        with patch.object(gmail_oauth_module.httpx, "AsyncClient", lambda **kwargs: fake_client):
            resultado = asyncio.run(GmailOAuthService.refrescar_token("ref-viejo"))

        assert resultado["access_token"] == "tok-refrescado"
        url, data = fake_client.post_calls[0]
        assert data["grant_type"] == "refresh_token"
        assert data["refresh_token"] == "ref-viejo"

    def test_refresh_token_vencido_tira_excepcion(self):
        # Modo Testing: a los ~7 días el refresh_token deja de servir --
        # esto es lo que ve el caller para decidir "hace falta reconectar".
        respuesta = _FakeResponse({"error": "invalid_grant"}, status_code=400)
        fake_client = _FakeAsyncClient(respuesta)
        with patch.object(gmail_oauth_module.httpx, "AsyncClient", lambda **kwargs: fake_client):
            try:
                asyncio.run(GmailOAuthService.refrescar_token("ref-vencido"))
                assert False, "debería haber tirado"
            except RuntimeError:
                pass
