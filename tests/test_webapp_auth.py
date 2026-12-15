"""
tests/test_webapp_auth.py — webapp/backend/auth.py.

Desde que Martin cargó credenciales de OAuth reales en su .env (jul-26),
AUTH_ENABLED es True en esta máquina -- estos tests NO pueden asumir que
el ambiente real esté deshabilitado. Los que necesitan simular el estado
"deshabilitado" lo hacen con monkeypatch sobre wa.AUTH_ENABLED (login/
require_auth leen esa variable de módulo en el momento de llamarse, así
que parchearla alcanza sin reimportar nada). Los que necesitan simular
"habilitado con esta config puntual" o "config parcial inválida" corren
en un subproceso con un entorno controlado, porque config.py lee las env
vars una sola vez al importarse -- ver _env_base(), que además STRIPEA
cualquier OAUTH_*/ALLOWED_GOOGLE_EMAIL/SESSION_SECRET_KEY/USUARIOS_WEBAPP
heredado del proceso real (python-dotenv ya los volcó a os.environ al
importar config en este mismo proceso de test), para que el subproceso
arranque realmente limpio y no herede sin querer las credenciales reales
de Martin ni el USUARIOS_WEBAPP real (agregado jul-26 para el 2do usuario,
Dani -- sin stripearlo también, "sin configuración" quedaba con 3 de las 4
vars vacías y 1 real, disparando el RuntimeError de config parcial).

Correr: pytest tests/ -v
"""
import asyncio
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

import webapp.backend.auth as wa
import webapp.backend.main as wm

client = TestClient(wm.app)


def test_callback_usa_local_part_del_email_si_google_no_manda_nombre(monkeypatch):
    user = SimpleNamespace(status="active")
    identity_store = SimpleNamespace(
        lookup=AsyncMock(return_value=None),
        activate=AsyncMock(return_value=user),
    )
    monkeypatch.setattr(wa, "AUTH_ENABLED", True)
    monkeypatch.setattr(wa, "DATABASE_AUTH_ENABLED", True)
    monkeypatch.setattr(wa, "USUARIOS_WEBAPP", {"persona.nueva@example.com": {}})
    monkeypatch.setattr(wa, "_identity_store", identity_store)
    # Cliente falso: el real solo se registra con GOOGLE_OAUTH_CLIENT_ID en el .env.
    monkeypatch.setattr(wa, "oauth", SimpleNamespace(google=SimpleNamespace(
        authorize_access_token=AsyncMock(return_value={
            "userinfo": {
                "email": "persona.nueva@example.com", "sub": "google-subject",
                "email_verified": True, "name": "   ",
            },
        }))))
    monkeypatch.setattr(wa, "_set_authenticated_session", lambda request, activated: None)
    request = SimpleNamespace(headers={}, session={})

    asyncio.run(wa.callback(request))

    identity_store.activate.assert_awaited_once_with(
        "google-subject", "persona.nueva@example.com", "persona.nueva")


def test_login_503_cuando_deshabilitado(monkeypatch):
    monkeypatch.setattr(wa, "AUTH_ENABLED", False)
    r = client.get("/api/auth/login")
    assert r.status_code == 503


def test_me_401_sin_sesion():
    r = client.get("/api/auth/me")
    assert r.status_code == 401


def test_require_auth_noop_cuando_deshabilitado(monkeypatch):
    monkeypatch.setattr(wa, "AUTH_ENABLED", False)
    request = SimpleNamespace(session={})
    resultado = asyncio.run(wa.require_auth(request))
    assert resultado is None


def test_require_auth_exige_sesion_cuando_habilitado(monkeypatch):
    monkeypatch.setattr(wa, "AUTH_ENABLED", True)
    request = SimpleNamespace(session={})
    try:
        asyncio.run(wa.require_auth(request))
        assert False, "debería haber tirado 401"
    except Exception as e:
        assert getattr(e, "status_code", None) == 401


def test_require_auth_rechaza_email_no_registrado(monkeypatch):
    # Multi-usuario (jul-26): require_auth ya no compara contra un solo
    # ALLOWED_GOOGLE_EMAIL fijo -- chequea membresía en USUARIOS_WEBAPP.
    monkeypatch.setattr(wa, "AUTH_ENABLED", True)
    monkeypatch.setattr(wa, "USUARIOS_WEBAPP", {"martin@example.com": {"spreadsheet_id": "x"}})
    request = SimpleNamespace(session={"email": "otro@example.com"})
    try:
        asyncio.run(wa.require_auth(request))
        assert False, "debería haber tirado 401"
    except Exception as e:
        assert getattr(e, "status_code", None) == 401


def test_require_auth_acepta_email_registrado(monkeypatch):
    monkeypatch.setattr(wa, "AUTH_ENABLED", True)
    monkeypatch.setattr(wa, "USUARIOS_WEBAPP", {"martin@example.com": {"spreadsheet_id": "x"}})
    request = SimpleNamespace(session={"email": "martin@example.com"})
    resultado = asyncio.run(wa.require_auth(request))
    assert resultado == "martin@example.com"


class TestStorageReady:
    """Onboarding Fase 2 (9-sep-26): antes storage_ready SOLO miraba
    USUARIOS_WEBAPP, aunque DATABASE_AUTH_ENABLED (activo en producción
    desde 18-ago-26) ya deja autoactivarse por invitación -- un usuario
    nuevo activado de verdad en Postgres quedaba trabado igual en la
    pantalla "estamos preparando tu espacio financiero" para siempre."""

    def test_con_database_auth_alcanza_con_tener_user_id(self, monkeypatch):
        monkeypatch.setattr(wa, "DATABASE_AUTH_ENABLED", True)
        monkeypatch.setattr(wa, "USUARIOS_WEBAPP", {})
        assert wa._storage_ready("nueva@example.com", "uid-nueva") is True

    def test_con_database_auth_sin_user_id_no_esta_listo(self, monkeypatch):
        monkeypatch.setattr(wa, "DATABASE_AUTH_ENABLED", True)
        assert wa._storage_ready("nueva@example.com", None) is False

    def test_sin_database_auth_usa_el_criterio_legacy(self, monkeypatch):
        monkeypatch.setattr(wa, "DATABASE_AUTH_ENABLED", False)
        monkeypatch.setattr(wa, "USUARIOS_WEBAPP", {"martin@example.com": {"spreadsheet_id": "x"}})
        assert wa._storage_ready("martin@example.com", None) is True
        assert wa._storage_ready("otro@example.com", None) is False


class TestPerfilDe:
    """tiene_familia (onboarding Fase 2, 9-sep-26): antes era un flag fijo
    en USUARIOS_WEBAPP (default True) -- ahora se calcula en vivo desde los
    grupos bilaterales reales del ledger, para que una cuenta nueva arranque
    en False (todavía no comparte nada) sin tocar config."""

    def test_sin_user_id_cae_al_flag_legacy(self, monkeypatch):
        monkeypatch.setattr(wa, "USUARIOS_WEBAPP", {"dani@example.com": {"tiene_familia": False}})
        perfil = asyncio.run(wa._perfil_de(None, "dani@example.com"))
        assert perfil == {"tiene_familia": False}

    def test_con_grupos_activos_da_true(self, monkeypatch):
        import webapp.backend.shared_ledger_pg as ledger_pg_module
        store = SimpleNamespace(listar_relaciones=AsyncMock(return_value=[
            {"group_id": "g1", "id": "otro-uid", "email": "bea@example.com", "display_name": "Bea"},
        ]))
        monkeypatch.setattr(ledger_pg_module, "_svc", lambda: store)
        perfil = asyncio.run(wa._perfil_de("uid-nueva", "nueva@example.com"))
        assert perfil == {"tiene_familia": True}

    def test_sin_grupos_da_false_aunque_este_en_usuarios_webapp(self, monkeypatch):
        # Una cuenta nueva activada por invitación no figura en
        # USUARIOS_WEBAPP -- pero aunque figurara, sin grupos reales no
        # tiene familia todavía.
        import webapp.backend.shared_ledger_pg as ledger_pg_module
        store = SimpleNamespace(listar_relaciones=AsyncMock(return_value=[]))
        monkeypatch.setattr(ledger_pg_module, "_svc", lambda: store)
        perfil = asyncio.run(wa._perfil_de("uid-nueva", "nueva@example.com"))
        assert perfil == {"tiene_familia": False}


class TestFrontendUrl:
    """_frontend_url() -- bug real (jul-29): con WEBAPP_FRONTEND_URL fija
    (apuntando a la URL de Cloud Run), loguearse desde mi-sitio-firebase.web.app
    (Firebase Hosting) terminaba redirigiendo a OTRO dominio -- la cookie de
    sesión no viaja entre orígenes distintos, así que quedaba "no logueado"
    hasta refrescar. Ver detalle completo en la skill fincheck-arquitectura."""

    def test_sin_k_service_usa_la_fija_de_siempre(self, monkeypatch):
        # Local (py -m uvicorn): back y front son puertos distintos, no hay
        # forma de "volver al mismo origen" -- hay que usar la fija.
        monkeypatch.delenv("K_SERVICE", raising=False)
        request = SimpleNamespace(headers={"x-forwarded-host": "mi-sitio-firebase.web.app"})
        assert wa._frontend_url(request) == wa.WEBAPP_FRONTEND_URL

    def test_en_cloud_run_vuelve_al_mismo_host_que_entro(self, monkeypatch):
        # X-Forwarded-Host solo se respeta si está en la allowlist (jul-31,
        # hardening -- evita construir un redirect a un host arbitrario que
        # el cliente inventó en el header).
        monkeypatch.setenv("K_SERVICE", "fincheck")
        monkeypatch.setattr(wa, "WEBAPP_TRUSTED_HOSTS", {"mi-sitio-firebase.web.app"})
        request = SimpleNamespace(headers={"x-forwarded-host": "mi-sitio-firebase.web.app"})
        assert wa._frontend_url(request) == "https://mi-sitio-firebase.web.app"

    def test_en_cloud_run_con_host_no_autorizado_cae_a_la_fija(self, monkeypatch):
        monkeypatch.setenv("K_SERVICE", "fincheck")
        monkeypatch.setattr(wa, "WEBAPP_TRUSTED_HOSTS", {"mi-sitio-firebase.web.app"})
        request = SimpleNamespace(headers={"x-forwarded-host": "evil.example.com"})
        assert wa._frontend_url(request) == wa.WEBAPP_FRONTEND_URL

    def test_en_cloud_run_sin_forwarded_host_cae_a_la_fija(self, monkeypatch):
        monkeypatch.setenv("K_SERVICE", "fincheck")
        request = SimpleNamespace(headers={})
        assert wa._frontend_url(request) == wa.WEBAPP_FRONTEND_URL


def test_sin_configuracion_da_disabled():
    """Sin ninguna de las 4 env vars, AUTH_ENABLED tiene que dar False --
    verificado en un subproceso limpio, no en este mismo proceso (donde ya
    están las credenciales reales de Martin cargadas)."""
    resultado = subprocess.run(
        [sys.executable, "-c", "import webapp.backend.auth; assert webapp.backend.auth.AUTH_ENABLED is False"],
        cwd=".", capture_output=True, text=True, env=_env_base(),
    )
    assert resultado.returncode == 0, resultado.stderr


def test_configuracion_parcial_falla_fuerte():
    """Cargar SOLO 2 de las 4 env vars tiene que tirar RuntimeError al
    importar auth.py, no dejar el gate a medias en silencio."""
    env_parcial = {
        "GOOGLE_OAUTH_CLIENT_ID": "algo",
        "GOOGLE_OAUTH_CLIENT_SECRET": "algo",
        # falta ALLOWED_GOOGLE_EMAIL y SESSION_SECRET_KEY
    }
    resultado = subprocess.run(
        [sys.executable, "-c", "import webapp.backend.auth"],
        cwd=".", capture_output=True, text=True, env={**_env_base(), **env_parcial},
    )
    assert resultado.returncode != 0
    assert "OAuth mal configurado" in resultado.stderr


def test_configuracion_completa_no_falla():
    env_completo = {
        "GOOGLE_OAUTH_CLIENT_ID": "algo",
        "GOOGLE_OAUTH_CLIENT_SECRET": "algo",
        "ALLOWED_GOOGLE_EMAIL": "martin@example.com",
        "SESSION_SECRET_KEY": "clave-de-test",
    }
    resultado = subprocess.run(
        [sys.executable, "-c", "import webapp.backend.auth; assert webapp.backend.auth.AUTH_ENABLED"],
        cwd=".", capture_output=True, text=True, env={**_env_base(), **env_completo},
    )
    assert resultado.returncode == 0, resultado.stderr


def _env_base():
    import os
    # Ojo acá -- NO alcanza con sacar las 4 OAuth del dict de env que se le
    # pasa al subproceso: config.py llama load_dotenv(), que por default
    # solo hace SETDEFAULT (no pisa una key que ya esté en os.environ, pero
    # SÍ la rellena leyendo el archivo .env real del disco si la key está
    # ausente). Como el subproceso corre con cwd="." (la raíz real del
    # proyecto, con el .env real de Martin), simplemente omitir las 4 keys
    # hace que dotenv las vuelva a leer del archivo real -- bug real que
    # rompió esta prueba la primera vez. La forma correcta de simular "no
    # configurado" es dejarlas seteadas a "" explícitamente: como la key ya
    # existe (aunque vacía), dotenv no la toca, y "" es falsy en Python
    # (AUTH_ENABLED = bool(...) las evalúa igual que si no existieran).
    base = {k: v for k, v in os.environ.items() if k not in (
        "GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET",
        "ALLOWED_GOOGLE_EMAIL", "SESSION_SECRET_KEY", "USUARIOS_WEBAPP",
        "DATABASE_AUTH_ENABLED", "DATABASE_URL", "ACCESS_INVITE_SECRET_HASH",
    )}
    return {
        **base,
        "GOOGLE_OAUTH_CLIENT_ID": "",
        "GOOGLE_OAUTH_CLIENT_SECRET": "",
        "ALLOWED_GOOGLE_EMAIL": "",
        "SESSION_SECRET_KEY": "",
        "USUARIOS_WEBAPP": "",
        "DATABASE_AUTH_ENABLED": "",
        "DATABASE_URL": "",
        "ACCESS_INVITE_SECRET_HASH": "",
        "TELEGRAM_TOKEN": os.environ.get("TELEGRAM_TOKEN", "x"),
        "GOOGLE_CREDENTIALS": os.environ.get("GOOGLE_CREDENTIALS", "credentials.json"),
        "SHEET_ID": os.environ.get("SHEET_ID", "x"),
        "ANTHROPIC_API_KEY": os.environ.get("ANTHROPIC_API_KEY", "x"),
    }


def test_es_admin_sin_auth_por_base_no_es_admin(monkeypatch):
    # Auditoría seguridad 15-nov-26: antes devolvía True (falla abierta).
    monkeypatch.setattr(wa, "_identity_store", None)
    assert asyncio.run(wa.es_admin("cualquiera")) is False
