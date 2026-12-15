import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import webapp.backend.auth as auth
from webapp.backend.access_keyword import hash_keyword, verify_keyword
from webapp.backend.database import DatabaseUser


def test_access_keyword_hash_roundtrip_and_wrong_value():
    encoded = hash_keyword("familia-fincheck", iterations=100_000)
    assert "familia-fincheck" not in encoded
    assert verify_keyword("familia-fincheck", encoded)
    assert not verify_keyword("otra", encoded)
    assert not verify_keyword("familia-fincheck", "formato-invalido")


def test_pending_identity_expires(monkeypatch):
    monkeypatch.setattr(auth, "_PENDING_TTL_SECONDS", 10)
    request = SimpleNamespace(session={"pending_identity": {
        "subject": "sub", "email": "a@example.com", "issued_at": time.time() - 11,
    }})
    assert auth._pending_identity(request) is None
    assert "pending_identity" not in request.session


def test_require_auth_database_uses_durable_session_not_static_registry(monkeypatch):
    monkeypatch.setattr(auth, "AUTH_ENABLED", True)
    monkeypatch.setattr(auth, "DATABASE_AUTH_ENABLED", True)
    monkeypatch.setattr(auth, "USUARIOS_WEBAPP", {})
    request = SimpleNamespace(session={"user_id": "uuid", "email": "new@example.com"})
    assert asyncio.run(auth.require_auth(request)) == "new@example.com"


def test_require_auth_devuelve_titular_para_acceso_delegado(monkeypatch):
    monkeypatch.setattr(auth, "AUTH_ENABLED", True)
    monkeypatch.setattr(auth, "DATABASE_AUTH_ENABLED", True)
    monkeypatch.setattr(auth, "_status_activo", AsyncMock(return_value=True))
    monkeypatch.setattr(auth, "actor_email_webapp", lambda email: "dani@example.com")
    request = SimpleNamespace(session={"user_id": "uuid-alias", "email": "martin.test@example.com"})

    assert asyncio.run(auth.require_auth(request)) == "dani@example.com"


class _StatusStoreFake:
    def __init__(self, status):
        self.status = status
        self.calls = 0

    async def status_por_id(self, user_id):
        self.calls += 1
        return self.status


class TestRevocacionDeSesion:
    """Hallazgo real de seguridad (auditoría de Codex, 20-ago-26): antes
    sólo se chequeaba users.status='active' al crear la sesión, nunca
    después -- un usuario bloqueado seguía operando con su cookie vieja."""

    def setup_method(self):
        auth._status_cache.clear()

    def test_sin_identity_store_no_aplica(self, monkeypatch):
        # DATABASE_AUTH_ENABLED en False -- este chequeo no corresponde.
        monkeypatch.setattr(auth, "_identity_store", None)
        assert asyncio.run(auth._status_activo("uuid")) is True

    def test_usuario_activo_pasa(self, monkeypatch):
        monkeypatch.setattr(auth, "_identity_store", _StatusStoreFake("active"))
        assert asyncio.run(auth._status_activo("uuid")) is True

    def test_usuario_bloqueado_no_pasa(self, monkeypatch):
        monkeypatch.setattr(auth, "_identity_store", _StatusStoreFake("blocked"))
        assert asyncio.run(auth._status_activo("uuid")) is False

    def test_usuario_borrado_no_pasa(self, monkeypatch):
        # status_por_id devuelve None si el id ya no existe.
        monkeypatch.setattr(auth, "_identity_store", _StatusStoreFake(None))
        assert asyncio.run(auth._status_activo("uuid")) is False

    def test_cachea_dentro_del_ttl_no_pega_dos_veces_a_postgres(self, monkeypatch):
        store = _StatusStoreFake("active")
        monkeypatch.setattr(auth, "_identity_store", store)
        asyncio.run(auth._status_activo("uuid"))
        asyncio.run(auth._status_activo("uuid"))
        assert store.calls == 1

    def test_revalida_despues_del_ttl(self, monkeypatch):
        store = _StatusStoreFake("active")
        monkeypatch.setattr(auth, "_identity_store", store)
        monkeypatch.setattr(auth, "_STATUS_CACHE_TTL_SECONDS", 0.0)
        asyncio.run(auth._status_activo("uuid"))
        asyncio.run(auth._status_activo("uuid"))
        assert store.calls == 2

    def test_require_auth_rechaza_sesion_de_usuario_revocado(self, monkeypatch):
        monkeypatch.setattr(auth, "AUTH_ENABLED", True)
        monkeypatch.setattr(auth, "DATABASE_AUTH_ENABLED", True)
        monkeypatch.setattr(auth, "_identity_store", _StatusStoreFake("blocked"))
        request = SimpleNamespace(session={"user_id": "uuid", "email": "blocked@example.com"})
        with pytest.raises(Exception) as exc:
            asyncio.run(auth.require_auth(request))
        assert getattr(exc.value, "status_code", None) == 401

    def test_me_rechaza_sesion_de_usuario_revocado(self, monkeypatch):
        monkeypatch.setattr(auth, "DATABASE_AUTH_ENABLED", True)
        monkeypatch.setattr(auth, "_identity_store", _StatusStoreFake("disabled"))
        request = SimpleNamespace(session={"user_id": "uuid", "email": "x@example.com"})
        with pytest.raises(Exception) as exc:
            asyncio.run(auth.me(request))
        assert getattr(exc.value, "status_code", None) == 401

    def test_require_user_id_del_ledger_rechaza_sesion_revocada(self, monkeypatch):
        # webapp/backend/shared_ledger_pg.py importa AUTH_ENABLED por
        # VALOR (from ... import AUTH_ENABLED) -- parchear auth.AUTH_ENABLED
        # no alcanza, hay que parchear la copia de wlp también.
        import webapp.backend.shared_ledger_pg as wlp
        monkeypatch.setattr(wlp, "AUTH_ENABLED", True)
        monkeypatch.setattr(auth, "_identity_store", _StatusStoreFake("blocked"))
        request = SimpleNamespace(session={"user_id": "uuid"})
        with pytest.raises(Exception) as exc:
            asyncio.run(wlp.require_user_id(request))
        assert getattr(exc.value, "status_code", None) == 401

    def test_ledger_valida_alias_pero_devuelve_uuid_del_titular(self, monkeypatch):
        import webapp.backend.shared_ledger_pg as wlp
        monkeypatch.setattr(wlp, "AUTH_ENABLED", True)
        monkeypatch.setattr(wlp, "_status_activo", AsyncMock(return_value=True))
        monkeypatch.setattr(wlp, "actor_email_webapp", lambda email: "dani@example.com")
        monkeypatch.setattr(wlp, "resolver_actor_user_id", lambda email: "uuid-mavi")
        request = SimpleNamespace(session={
            "user_id": "uuid-alias", "email": "martin.test@example.com",
        })

        assert asyncio.run(wlp.require_user_id(request)) == "uuid-mavi"
        wlp._status_activo.assert_awaited_once_with("uuid-alias")


class _IdentityStoreFake:
    def __init__(self, *, allowed=True):
        self.allowed = allowed
        self.attempts = []

    async def activation_allowed(self, subject, ip_hash):
        return self.allowed

    async def record_attempt(self, subject, email, ip_hash, succeeded):
        self.attempts.append(succeeded)

    async def activate(self, subject, email, name):
        return DatabaseUser("user-id", email, name, "active", False)


def _activation_request():
    return SimpleNamespace(
        session={"pending_identity": {
            "subject": "google-sub", "email": "new@example.com",
            "name": "New User", "issued_at": time.time(),
        }},
        client=SimpleNamespace(host="127.0.0.1"),
    )


def test_activation_wrong_keyword_is_audited(monkeypatch):
    store = _IdentityStoreFake()
    encoded = hash_keyword("correcta", iterations=100_000)
    monkeypatch.setattr(auth, "DATABASE_AUTH_ENABLED", True)
    monkeypatch.setattr(auth, "ACCESS_INVITE_SECRET_HASH", encoded)
    monkeypatch.setattr(auth, "_identity_store", store)
    with pytest.raises(Exception) as exc:
        asyncio.run(auth.activate(_activation_request(), auth.ActivationRequest(keyword="mala")))
    assert getattr(exc.value, "status_code", None) == 403
    assert store.attempts == [False]


def test_activation_success_creates_durable_session(monkeypatch):
    store = _IdentityStoreFake()
    encoded = hash_keyword("correcta", iterations=100_000)
    monkeypatch.setattr(auth, "DATABASE_AUTH_ENABLED", True)
    monkeypatch.setattr(auth, "ACCESS_INVITE_SECRET_HASH", encoded)
    monkeypatch.setattr(auth, "_identity_store", store)
    monkeypatch.setattr(auth, "USUARIOS_WEBAPP", {})
    request = _activation_request()
    result = asyncio.run(auth.activate(request, auth.ActivationRequest(keyword="correcta")))
    # Onboarding Fase 2 (9-sep-26): storage_ready=True acá es EL fix -- antes
    # miraba USUARIOS_WEBAPP (vacío en este test a propósito) y daba False
    # aunque activate() ya haya creado una cuenta Postgres real y activa,
    # dejando a cualquier usuario nuevo trabado en la pantalla de onboarding
    # para siempre. Con DATABASE_AUTH_ENABLED, tener user_id ya es suficiente.
    assert result == {"ok": True, "storage_ready": True}
    assert request.session["user_id"] == "user-id"
    assert request.session["email"] == "new@example.com"
    assert "pending_identity" not in request.session
    assert store.attempts == [True]


def test_blocked_user_cannot_receive_authenticated_session():
    request = SimpleNamespace(session={"pending_identity": {"subject": "x"}})
    blocked = DatabaseUser("user-id", "blocked@example.com", "Blocked", "blocked", False)
    with pytest.raises(Exception) as exc:
        auth._set_authenticated_session(request, blocked)
    assert getattr(exc.value, "status_code", None) == 403
    assert "user_id" not in request.session


def test_activation_rate_limit_stops_before_hash_check(monkeypatch):
    store = _IdentityStoreFake(allowed=False)
    monkeypatch.setattr(auth, "DATABASE_AUTH_ENABLED", True)
    monkeypatch.setattr(auth, "ACCESS_INVITE_SECRET_HASH", "configured")
    monkeypatch.setattr(auth, "_identity_store", store)
    with pytest.raises(Exception) as exc:
        asyncio.run(auth.activate(_activation_request(), auth.ActivationRequest(keyword="x")))
    assert getattr(exc.value, "status_code", None) == 429
    assert store.attempts == []
