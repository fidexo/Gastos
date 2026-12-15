"""
tests/conftest.py — fixtures compartidas.
"""
import os

import pytest

import config

# Los tokens OAuth guardados en fincheck.oauth_connections se cifran con Fernet (jul-31,
# hardening de seguridad) -- _token_cipher() explota si falta la clave.
# Nunca la real de Secret Manager/producción, una fija y determinística
# solo para que los tests que ejercitan guardar/leer_conexion no la necesiten
# configurar una por una.
config.OAUTH_TOKEN_ENCRYPTION_KEY = "s6ZVuYzJa0zbcQfKekqwxS7vy5CgxsDkVQ5sLIhBHzc="
config.BOT_OWNER_USER_ID = "41bfbfa0-6f02-5c97-82b9-39c7f5a1de14"
# Dueño ficticio para el fallback de auth apagado: los tests no dependen del .env.
config.ALLOWED_GOOGLE_EMAIL = "martin@example.com"
# URL ficticia: nunca la de producción del .env (las conexiones igual están
# bloqueadas en _sin_base_real). El test de integración opt-in lee
# os.environ directo, no config.
config.DATABASE_URL = "postgresql://tests"


@pytest.fixture(autouse=True)
def _resetear_rate_limit_webapp():
    """El middleware _sin_cache (webapp/backend/main.py, hardening jul-31)
    limita requests por IP en una ventana deslizante de 60s -- el
    TestClient de FastAPI usa siempre la misma IP falsa ("testclient"), así
    que sin resetear esto entre tests, los primeros archivos/clases de un
    run completo van "gastando" la cuota y los de más adelante en el mismo
    minuto real empiezan a recibir 429 (bug real: TestMovimientosPendientes
    pasaba solo, fallaba corrido después de TestLedger en el mismo archivo).
    Se limpia ANTES de cada test para no depender de cuántos requests
    hicieron los tests anteriores."""
    try:
        import webapp.backend.main as _wm
        _wm._rate_limit_ventanas.clear()
    except ImportError:
        pass
    yield


@pytest.fixture(autouse=True)
def _sin_base_real(monkeypatch, request):
    """Ningún test debe conectarse a la base de producción.

    `shared_ledger_db._query_identidad_por_email` abre un psycopg.connect
    sync real cuando el email no está en el cache de identidades: según el
    orden de los tests algunos lo golpeaban y, con el pooler de Supabase
    saturado (EMAXCONNSESSION, límite 15), fallaban con 500 (9-oct-26). Un
    test que de verdad necesite la identidad debe stubear
    `_query_identidad_por_email` o `cachear_actor_identidad`."""
    if (
        request.node.path.name in (
            "test_personal_data_db_integration.py", "test_deshacer_carga_integration.py",
            "test_unificacion_mail_pdf_integration.py")
        and os.getenv("DATABASE_URL")
        and os.getenv("FINCHECK_ALLOW_PROD_DB_TEST") == "I_UNDERSTAND"
    ):
        yield
        return

    import psycopg

    def _bloqueada(*args, **kwargs):
        raise AssertionError(
            "Un test intentó conectarse a la base real (psycopg.connect); "
            "stubeá _query_identidad_por_email o el store.")

    monkeypatch.setattr(psycopg.Connection, "connect", classmethod(lambda cls, *a, **k: _bloqueada()))
    monkeypatch.setattr(psycopg.AsyncConnection, "connect", classmethod(lambda cls, *a, **k: _bloqueada()))
    # psycopg.connect es un método ligado capturado al importar psycopg: el
    # parche de la clase no lo alcanza (hasta el 4-nov-26 la identidad del
    # dueño se resolvía contra la base real por acá).
    monkeypatch.setattr(psycopg, "connect", lambda *a, **k: _bloqueada())
    # Identidad por defecto: solo el dueño ficticio (fallback de auth
    # apagado) existe. Los tests que necesiten otra la stubean encima.
    import services.shared_ledger_db as shared_ledger_db
    monkeypatch.setattr(
        shared_ledger_db, "_query_identidad_por_email",
        lambda email: (config.BOT_OWNER_USER_ID, "Martin")
        if email == config.ALLOWED_GOOGLE_EMAIL else None)
    # El bloque de arriba agregó un `yield` condicional -- eso vuelve
    # generador a TODA la función (cualquier yield en el cuerpo lo hace),
    # así que este camino normal también necesita el suyo o pytest-asyncio
    # revienta con "_sin_base_real did not yield a value" en cada test.
    yield
