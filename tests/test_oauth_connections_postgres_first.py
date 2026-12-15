"""Contrato real del corte OAuth: cifrado e identidad.

El espejo best-effort a Sheets (_sync_guardar_conexion) se retiró el
9-sep-26 (onboarding Fase 1, lote 2, tajada D-mirror) -- confirmado por
grep que nada lo leía en producción. guardar_conexion() ya no recibe un
SheetsService."""
import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from services.oauth_connections_db import OAuthConnectionsStore

import services.oauth_connections as oauth
import services.shared_ledger_db as shared_ledger_db
from services.sheets import _descifrar_token


ACTOR = "martin@example.com"
USER_ID = "41bfbfa0-6f02-5c97-82b9-39c7f5a1de14"
PLAIN_ACCESS = "access-super-secreto"
PLAIN_REFRESH = "refresh-super-secreto"


def test_store_serializa_callbacks_antes_de_revocar_e_insertar():
    class Cursor:
        def __init__(self):
            self.sqls = []

        async def execute(self, sql, params=None):
            self.sqls.append(sql)

    class Context:
        def __init__(self, value): self.value = value
        async def __aenter__(self): return self.value
        async def __aexit__(self, *_args): return False

    class Connection:
        def cursor(self): return Context(cursor)
        def transaction(self): return Context(None)

    class Pool:
        closed = False
        def connection(self): return Context(Connection())

    cursor = Cursor()
    store = OAuthConnectionsStore.__new__(OAuthConnectionsStore)
    store._pool = Pool()
    asyncio.run(store.upsert(
        user_id=USER_ID, provider="gmail", external_account_id="cuenta-1",
        access_token_encrypted="cifrado-a", refresh_token_encrypted="cifrado-r",
        expires_at="2027-01-01T00:00:00+00:00",
    ))

    assert "set_request_context" in cursor.sqls[0]
    assert "pg_advisory_xact_lock" in cursor.sqls[1]
    assert "UPDATE fincheck.oauth_connections" in cursor.sqls[2]
    assert "INSERT INTO fincheck.oauth_connections" in cursor.sqls[3]


@pytest.fixture(autouse=True)
def identidad_actor(monkeypatch):
    shared_ledger_db._identity_cache.clear()
    monkeypatch.setattr(
        shared_ledger_db, "_query_identidad_por_email",
        lambda email: (USER_ID, "Martin") if email == ACTOR else None)


def _store_memoria(eventos):
    registros = {}

    async def upsert(**fila):
        eventos.append(("postgres", fila["external_account_id"]))
        clave = (fila["user_id"], fila["provider"], fila["external_account_id"])
        registros[clave] = dict(fila, status="active")

    async def obtener(user_id, provider):
        filas = [v for (uid, prov, _), v in registros.items()
                 if uid == user_id and prov == provider and v["status"] == "active"]
        if not filas:
            return None
        fila = filas[-1]
        return {
            "provider": provider,
            "external_account_id": fila["external_account_id"],
            "access_token_encrypted": fila["access_token_encrypted"],
            "refresh_token_encrypted": fila["refresh_token_encrypted"],
            "expires_at": datetime.fromisoformat(fila["expires_at"]),
            "status": "active",
        }

    store = SimpleNamespace(
        upsert=AsyncMock(side_effect=upsert),
        obtener_activa=AsyncMock(side_effect=obtener),
        registros=registros,
    )
    return store


def test_conectar_cuenta_nueva_cifra_y_es_postgres_first(monkeypatch):
    eventos = []
    store = _store_memoria(eventos)
    monkeypatch.setattr(oauth, "_store", store)

    asyncio.run(oauth.guardar_conexion(
        "mp", PLAIN_ACCESS, PLAIN_REFRESH,
        "2027-01-01T00:00:00+00:00", "998877", ACTOR))

    assert [e[0] for e in eventos] == ["postgres"]
    fila = store.upsert.await_args.kwargs
    assert fila["user_id"] == USER_ID
    assert fila["provider"] == "mercadopago"
    assert fila["external_account_id"] == "998877"
    assert fila["access_token_encrypted"].startswith("fc1:")
    assert fila["refresh_token_encrypted"].startswith("fc1:")
    assert _descifrar_token(fila["access_token_encrypted"]) == PLAIN_ACCESS
    assert _descifrar_token(fila["refresh_token_encrypted"]) == PLAIN_REFRESH


def test_renovar_hace_upsert_sobre_la_misma_clave(monkeypatch):
    eventos = []
    store = _store_memoria(eventos)
    monkeypatch.setattr(oauth, "_store", store)

    async def escenario():
        await oauth.guardar_conexion(
            "mp", "access-1", "refresh-1",
            "2027-01-01T00:00:00+00:00", "998877", ACTOR)
        await oauth.guardar_conexion(
            "mp", "access-2", "refresh-2",
            "2027-06-01T00:00:00+00:00", "998877", ACTOR)
        return await oauth.leer_conexion("mp", ACTOR)

    conexion = asyncio.run(escenario())
    assert len(store.registros) == 1
    assert store.upsert.await_count == 2
    assert conexion["access_token"] == "access-2"
    assert conexion["refresh_token"] == "refresh-2"
    assert conexion["user_id"] == "998877"


def test_fallo_postgres_sanitiza_excepcion(monkeypatch):
    store = AsyncMock()
    store.upsert.side_effect = RuntimeError(
        f"driver params {PLAIN_ACCESS} fc1:ciphertext-sensible")
    monkeypatch.setattr(oauth, "_store", store)

    with pytest.raises(RuntimeError) as exc:
        asyncio.run(oauth.guardar_conexion(
            "mp", PLAIN_ACCESS, PLAIN_REFRESH,
            "2027-01-01T00:00:00+00:00", "998877", ACTOR))

    mensaje = str(exc.value)
    assert PLAIN_ACCESS not in mensaje
    assert PLAIN_REFRESH not in mensaje
    assert "fc1:" not in mensaje
    assert exc.value.__cause__ is None


@pytest.mark.parametrize("actor", [None, "", "   "])
def test_actor_email_es_obligatorio(monkeypatch, actor):
    store = AsyncMock()
    monkeypatch.setattr(oauth, "_store", store)
    with pytest.raises(ValueError, match="actor_email"):
        asyncio.run(oauth.guardar_conexion(
            "gmail", "a", "r",
            datetime.now(timezone.utc).isoformat(), "", actor))
    store.upsert.assert_not_awaited()


def test_marcar_conexion_invalida_resuelve_identidad_y_proveedor(monkeypatch):
    store = AsyncMock()
    store.marcar_reauth_requerido.return_value = True
    monkeypatch.setattr(oauth, "_store", store)

    resultado = asyncio.run(oauth.marcar_conexion_invalida("gmail", ACTOR))

    store.marcar_reauth_requerido.assert_awaited_once_with(USER_ID, "gmail")
    assert resultado is True


def test_marcar_conexion_invalida_propaga_false_si_ya_estaba_rota(monkeypatch):
    store = AsyncMock()
    store.marcar_reauth_requerido.return_value = False
    monkeypatch.setattr(oauth, "_store", store)

    assert asyncio.run(oauth.marcar_conexion_invalida("gmail", ACTOR)) is False


def test_necesita_reconexion_true_cuando_esta_reauth_required(monkeypatch):
    store = AsyncMock()
    store.obtener_estado.return_value = "reauth_required"
    monkeypatch.setattr(oauth, "_store", store)

    assert asyncio.run(oauth.necesita_reconexion("gmail", ACTOR)) is True
    store.obtener_estado.assert_awaited_once_with(USER_ID, "gmail")


@pytest.mark.parametrize("estado", ["active", "revoked", None])
def test_necesita_reconexion_false_en_otros_estados(monkeypatch, estado):
    store = AsyncMock()
    store.obtener_estado.return_value = estado
    monkeypatch.setattr(oauth, "_store", store)

    assert asyncio.run(oauth.necesita_reconexion("gmail", ACTOR)) is False


def test_conexiones_rotas_solo_lista_reauth_required(monkeypatch):
    store = AsyncMock()
    store.obtener_estado.side_effect = lambda user_id, provider: {
        "mercadopago": "active", "gmail": "reauth_required",
    }[provider]
    monkeypatch.setattr(oauth, "_store", store)

    assert asyncio.run(oauth.conexiones_rotas(ACTOR)) == ["gmail"]


def test_conexiones_rotas_vacio_si_nunca_conectado_o_todo_ok(monkeypatch):
    store = AsyncMock()
    store.obtener_estado.return_value = None  # nunca conectado
    monkeypatch.setattr(oauth, "_store", store)

    assert asyncio.run(oauth.conexiones_rotas(ACTOR)) == []


def test_token_postgres_sin_fc1_fuerza_reconexion(monkeypatch):
    store = AsyncMock()
    store.obtener_activa.return_value = {
        "external_account_id": f"fincheck-user:{USER_ID}",
        "access_token_encrypted": "legacy-en-plano",
        "refresh_token_encrypted": "legacy-en-plano",
        "expires_at": "2027-01-01T00:00:00+00:00",
    }
    monkeypatch.setattr(oauth, "_store", store)
    assert asyncio.run(oauth.leer_conexion("gmail", ACTOR)) is None


def test_rotacion_de_clave_descifra_lo_viejo_y_cifra_con_la_nueva(monkeypatch):
    """Rotación 4-dic-26: con "nueva,vieja" se leen tokens cifrados con la
    vieja y todo lo que se guarda queda cifrado con la nueva."""
    import config
    from cryptography.fernet import Fernet
    from services.sheets import _cifrar_token

    vieja, nueva = config.OAUTH_TOKEN_ENCRYPTION_KEY, Fernet.generate_key().decode()
    cifrado_viejo = _cifrar_token(PLAIN_ACCESS)

    monkeypatch.setattr(config, "OAUTH_TOKEN_ENCRYPTION_KEY", f"{nueva}, {vieja}")
    assert _descifrar_token(cifrado_viejo) == PLAIN_ACCESS
    cifrado_nuevo = _cifrar_token(PLAIN_ACCESS)

    monkeypatch.setattr(config, "OAUTH_TOKEN_ENCRYPTION_KEY", nueva)
    assert _descifrar_token(cifrado_nuevo) == PLAIN_ACCESS
    with pytest.raises(RuntimeError):
        _descifrar_token(cifrado_viejo)
