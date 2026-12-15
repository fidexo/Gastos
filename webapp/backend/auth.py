# webapp/backend/auth.py
"""Login con Google para la webapp -- multi-usuario (jul-26): cualquier
email presente en config.USUARIOS_WEBAPP puede entrar, cada uno a SU
PROPIO Google Sheet (ver config.py para el formato del registro). El bot
de Telegram sigue siendo de un solo usuario (ALLOWED_USER_ID, config.py) --
esto es solo para la webapp.

DISEÑO "apagado por default": mientras no estén las 4 env vars completas
(GOOGLE_OAUTH_CLIENT_ID, GOOGLE_OAUTH_CLIENT_SECRET, USUARIOS_WEBAPP (o el
ALLOWED_GOOGLE_EMAIL viejo, que se suma solo ahí), SESSION_SECRET_KEY),
AUTH_ENABLED queda en False y toda la API sigue funcionando exactamente
igual que antes (sin login, sin gate, usando el Sheet de Martin por
default vía SHEET_ID) -- así este archivo se puede mergear y correr HOY
sin romper nada, y se activa solo con cargar el .env y reiniciar uvicorn,
sin tocar código.

Setup en Google Cloud Console (una vez, ver conversación jul-26):
1. APIs y servicios -> Credenciales -> + Crear credenciales -> ID de cliente OAuth
2. Tipo: Aplicación web
3. Orígenes autorizados de JavaScript: http://localhost:5173 (+ el dominio
   real cuando esté hosteada)
4. URI de redireccionamiento autorizado: http://localhost:8000/api/auth/callback
   (+ el equivalente en el dominio real)
5. Copiar Client ID/Secret al .env -- NUNCA pegarlos en el chat/código.

SESSION_SECRET_KEY: cualquier string random largo, ej. generado con
`python -c "import secrets; print(secrets.token_hex(32))"`. Firma la
cookie de sesión -- si se pierde/cambia, todas las sesiones activas se
invalidan (no es grave, solo obliga a loguearse de nuevo).
"""
import asyncio
import hashlib
import hmac
import logging
import os
import time
from typing import Optional

from authlib.integrations.base_client.errors import OAuthError
from authlib.integrations.starlette_client import OAuth
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from webapp.backend.client_ip import ip_cliente

logger = logging.getLogger(__name__)

from config import (
    GOOGLE_OAUTH_CLIENT_ID, GOOGLE_OAUTH_CLIENT_SECRET,
    USUARIOS_WEBAPP, SESSION_SECRET_KEY, WEBAPP_FRONTEND_URL,
    OAUTH_TOKEN_ENCRYPTION_KEY, WEBAPP_TRUSTED_HOSTS,
    DATABASE_AUTH_ENABLED, DATABASE_URL, ACCESS_INVITE_SECRET_HASH,
    actor_email_webapp,
)
from webapp.backend.access_keyword import verify_keyword
from webapp.backend.database import DatabaseIdentityStore, DatabaseUser

AUTH_ENABLED = bool(
    GOOGLE_OAUTH_CLIENT_ID and GOOGLE_OAUTH_CLIENT_SECRET
    and (USUARIOS_WEBAPP or DATABASE_AUTH_ENABLED) and SESSION_SECRET_KEY
)

_identity_store = DatabaseIdentityStore(DATABASE_URL) if DATABASE_AUTH_ENABLED and DATABASE_URL else None
_PENDING_TTL_SECONDS = 15 * 60

# Revocación de sesión (ago-21, hallazgo de seguridad real de una auditoría
# de Codex): antes `status='active'` sólo se chequeaba al CREAR la sesión
# (login) -- un usuario bloqueado/archivado después seguía operando
# mientras su cookie fuera válida, porque ni require_auth/require_user_id
# ni is_group_member() (RLS) volvían a consultar users.status. Ahora se
# revalida en cada request autenticado, con una caché en memoria corta
# para no pegarle a Postgres en cada llamada -- el costo es que una
# revocación puede tardar hasta _STATUS_CACHE_TTL en surtir efecto en vez
# de ser instantánea, tradeoff aceptado (no hay sesiones server-side).
_status_cache: dict[str, tuple[str, float]] = {}
_STATUS_CACHE_TTL_SECONDS = 30.0


async def _status_activo(user_id: str) -> bool:
    if not _identity_store:
        return True  # DATABASE_AUTH_ENABLED en False -- este chequeo no aplica
    ahora = time.monotonic()
    cacheado = _status_cache.get(user_id)
    if cacheado and ahora - cacheado[1] < _STATUS_CACHE_TTL_SECONDS:
        return cacheado[0] == "active"
    status = await _identity_store.status_por_id(user_id)
    _status_cache[user_id] = (status or "", ahora)
    return status == "active"


# Gap de seguridad real (hallazgo de Codex, ago-21, auditando el diseño de
# onboarding): cualquier usuario activo podía reservar el expected_email de
# una víctima TODAVÍA NO registrada vía POST /api/ledger/integrantes -- la
# migración 0020 sólo bloquea el mail de alguien YA registrado. Restringido
# a admin (mismo patrón de caché corta que _status_activo, ver arriba).
_admin_cache: dict[str, tuple[bool, float]] = {}
_ADMIN_CACHE_TTL_SECONDS = 30.0


async def es_admin(user_id: str) -> bool:
    if not _identity_store:
        # Sin auth por base (DATABASE_AUTH_ENABLED apagado) nadie es admin:
        # antes devolvía True (falla abierta), y un apagado accidental habría
        # habilitado "ver como" para cualquiera (auditoría seguridad 15-nov-26).
        return False
    ahora = time.monotonic()
    cacheado = _admin_cache.get(user_id)
    if cacheado and ahora - cacheado[1] < _ADMIN_CACHE_TTL_SECONDS:
        return cacheado[0]
    valor = await _identity_store.is_admin_por_id(user_id)
    _admin_cache[user_id] = (valor, ahora)
    return valor


async def user_id_por_email(admin_user_id: str, email: str) -> Optional[str]:
    """Sólo para el "ver como" de admin (ver shared_ledger_pg.py::
    require_user_id_lectura) -- el caller ya validó es_admin(admin_user_id)."""
    if not _identity_store:
        return None
    return await _identity_store.id_por_email_admin(admin_user_id, email)

_configuradas = [
    GOOGLE_OAUTH_CLIENT_ID, GOOGLE_OAUTH_CLIENT_SECRET,
    bool(USUARIOS_WEBAPP) or DATABASE_AUTH_ENABLED, SESSION_SECRET_KEY,
]
if any(_configuradas) and not AUTH_ENABLED:
    # Alguien cargó ALGUNAS pero no todas -- avisar fuerte en vez de correr
    # a medias con un gate que parece activo pero no lo está.
    raise RuntimeError(
        "OAuth mal configurado: GOOGLE_OAUTH_CLIENT_ID, GOOGLE_OAUTH_CLIENT_SECRET, "
        "USUARIOS_WEBAPP (o DATABASE_AUTH_ENABLED) y SESSION_SECRET_KEY tienen que "
        "estar TODAS presentes en .env, o ninguna. Revisá cuál falta."
    )

if DATABASE_AUTH_ENABLED and (not DATABASE_URL or not ACCESS_INVITE_SECRET_HASH):
    raise RuntimeError(
        "DATABASE_AUTH_ENABLED requiere DATABASE_URL y ACCESS_INVITE_SECRET_HASH."
    )

# En producción nunca se permite la modalidad abierta: fallar al arrancar es
# mucho más seguro que publicar datos financieros por un secret faltante.
if os.environ.get("K_SERVICE"):
    if not AUTH_ENABLED:
        raise RuntimeError("Producción requiere OAuth web completamente configurado.")
    if not OAUTH_TOKEN_ENCRYPTION_KEY:
        raise RuntimeError("Producción requiere OAUTH_TOKEN_ENCRYPTION_KEY para cifrar tokens OAuth.")
    if not WEBAPP_TRUSTED_HOSTS:
        raise RuntimeError("Producción requiere WEBAPP_TRUSTED_HOSTS.")

router = APIRouter(prefix="/api/auth", tags=["auth"])


class ActivationRequest(BaseModel):
    keyword: str = Field(min_length=1, max_length=256)


def _set_authenticated_session(request: Request, user: DatabaseUser) -> None:
    if user.status != "active":
        raise HTTPException(status_code=403, detail="Cuenta deshabilitada")
    request.session.clear()
    request.session["user_id"] = user.id
    request.session["email"] = user.email
    request.session["nombre"] = user.display_name
    from services.shared_ledger_db import cachear_actor_identidad
    cachear_actor_identidad(user.email, user.id, user.display_name)


def _pending_identity(request: Request) -> dict | None:
    pending = request.session.get("pending_identity")
    if not isinstance(pending, dict):
        return None
    if time.time() - float(pending.get("issued_at", 0)) > _PENDING_TTL_SECONDS:
        request.session.pop("pending_identity", None)
        return None
    if not pending.get("subject") or not pending.get("email"):
        return None
    return pending


def _ip_hash(request: Request) -> str:
    ip = ip_cliente(request)
    return hmac.new(
        (SESSION_SECRET_KEY or "").encode(), ip.encode(), hashlib.sha256
    ).hexdigest()


def _frontend_url(request: Request) -> str:
    """A dónde mandar al browser después del login -- WEBAPP_FRONTEND_URL
    (fija) sirve en local, donde back (:8000) y front (:5173) son puertos
    distintos, pero en producción (Cloud Run) sirven los dos DEL MISMO
    origen (ver skill fincheck-arquitectura, "un solo servicio"). Bug real
    (jul-29): con WEBAPP_FRONTEND_URL fija apuntando siempre a la URL de
    Cloud Run, entrar por mi-sitio-firebase.web.app (Firebase Hosting)
    terminaba el login ahí bien, pero el redirect final te mandaba a OTRO
    dominio (*.run.app) -- la cookie de sesión, atada al dominio donde se
    logueó, no viaja a un origen distinto, así que aparecía como
    "no logueado" hasta refrescar (si por casualidad ya había una sesión
    vieja válida en ese otro dominio). En Cloud Run (K_SERVICE seteado
    siempre por la plataforma) hay que volver al MISMO host por el que
    entró este request (X-Forwarded-Host, mismo mecanismo que /login)."""
    if os.environ.get("K_SERVICE"):
        forwarded_host = _forwarded_host_permitido(request)
        if forwarded_host:
            return f"https://{forwarded_host}"
    return WEBAPP_FRONTEND_URL


def _forwarded_host_permitido(request: Request) -> str | None:
    """Devuelve sólo un host explícitamente autorizado, nunca el header crudo."""
    host = (request.headers.get("x-forwarded-host") or "").split(",")[0].strip().lower()
    return host if host in WEBAPP_TRUSTED_HOSTS else None

oauth = OAuth()
if AUTH_ENABLED:
    oauth.register(
        name="google",
        client_id=GOOGLE_OAUTH_CLIENT_ID,
        client_secret=GOOGLE_OAUTH_CLIENT_SECRET,
        server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
        client_kwargs={"scope": "openid email profile"},
    )


@router.get("/status")
async def status():
    """Público (sin gate) -- el front lo consulta al arrancar para decidir
    si mostrar la pantalla de login o no. Mientras AUTH_ENABLED sea False,
    el front no gatea nada (mismo comportamiento que hoy)."""
    return {"enabled": AUTH_ENABLED}


@router.get("/login")
async def login(request: Request):
    if not AUTH_ENABLED:
        raise HTTPException(status_code=503, detail="OAuth no configurado todavía.")
    redirect_uri = request.url_for("auth_callback")
    # Detrás de un proxy delante de Cloud Run (ej. Firebase Hosting), Cloud Run
    # sigue viendo su propio hostname interno (*.run.app) como Host real --
    # request.url_for() arma el redirect_uri con ESE hostname, no con el
    # dominio público que el usuario visitó. uvicorn --proxy-headers ya
    # corrige el scheme (X-Forwarded-Proto) pero NO reescribe el host, así
    # que hay que hacerlo a mano con X-Forwarded-Host (header estándar,
    # confirmado que Firebase Hosting sí lo manda). Bug real (jul-29): sin
    # esto, Google redirigía al hostname de *.run.app, que nunca coincide
    # con el redirect URI registrado para el dominio de Firebase Hosting.
    forwarded_host = _forwarded_host_permitido(request)
    if forwarded_host:
        redirect_uri = redirect_uri.replace(netloc=forwarded_host)
    return await oauth.google.authorize_redirect(request, redirect_uri)


@router.get("/callback", name="auth_callback")
async def callback(request: Request):
    if not AUTH_ENABLED:
        raise HTTPException(status_code=503, detail="OAuth no configurado todavía.")
    frontend_url = _frontend_url(request)
    try:
        token = await oauth.google.authorize_access_token(request)
    except OAuthError:
        # Google puede rechazar el intercambio de código (doble intento,
        # código reusado/vencido, etc.) -- fallar prolijo con un redirect en
        # vez de un 500 crudo, mismo criterio que el resto de este archivo.
        logger.warning("OAuth callback rechazado por Google (invalid_grant o similar)")
        return RedirectResponse(f"{frontend_url}?auth_error=oauth_rechazado")
    userinfo = token.get("userinfo") or {}
    email = (userinfo.get("email") or "").lower()
    google_subject = str(userinfo.get("sub") or "").strip()
    display_name = str(userinfo.get("name") or "").strip() or email.partition("@")[0]

    if DATABASE_AUTH_ENABLED:
        if (
            not email or not google_subject or not _identity_store
            or userinfo.get("email_verified") is not True
        ):
            return RedirectResponse(f"{frontend_url}?auth_error=identidad_invalida")
        user = await _identity_store.lookup(google_subject, email)
        if user and user.status == "active":
            _set_authenticated_session(request, user)
            return RedirectResponse(frontend_url)
        if email in USUARIOS_WEBAPP:
            user = await _identity_store.activate(
                google_subject, email, display_name
            )
            _set_authenticated_session(request, user)
            return RedirectResponse(frontend_url)
        request.session.pop("email", None)
        request.session.pop("user_id", None)
        request.session["pending_identity"] = {
            "subject": google_subject,
            "email": email,
            "name": display_name,
            "issued_at": time.time(),
        }
        return RedirectResponse(f"{frontend_url}?auth_pending=1")

    if not email or email not in USUARIOS_WEBAPP:
        # No limpiamos nada de la sesión previa a propósito -- rechazar sin
        # tocar el estado de una sesión válida existente en otra pestaña.
        return RedirectResponse(f"{frontend_url}?auth_error=cuenta_no_autorizada")

    request.session["email"] = email
    request.session["nombre"] = display_name
    return RedirectResponse(frontend_url)


@router.post("/activate")
async def activate(request: Request, body: ActivationRequest):
    if not DATABASE_AUTH_ENABLED or not _identity_store or not ACCESS_INVITE_SECRET_HASH:
        raise HTTPException(status_code=404, detail="Activación no habilitada")
    pending = _pending_identity(request)
    if not pending:
        raise HTTPException(status_code=401, detail="Volvé a iniciar sesión con Google")
    ip_hash = _ip_hash(request)
    if not await _identity_store.activation_allowed(pending["subject"], ip_hash):
        raise HTTPException(status_code=429, detail="Demasiados intentos. Esperá 15 minutos.")
    # PBKDF2 de 600k iteraciones es CPU-bound -- sin to_thread, bloquea el
    # event loop de FastAPI para todos los requests concurrentes, no solo auth.
    valid = await asyncio.to_thread(verify_keyword, body.keyword, ACCESS_INVITE_SECRET_HASH)
    await _identity_store.record_attempt(
        pending["subject"], pending["email"], ip_hash, valid
    )
    if not valid:
        raise HTTPException(status_code=403, detail="Palabra de acceso incorrecta")
    user = await _identity_store.activate(
        pending["subject"], pending["email"], pending.get("name", "")
    )
    _set_authenticated_session(request, user)
    return {"ok": True, "storage_ready": _storage_ready(user.email, user.id)}


@router.post("/logout")
async def logout(request: Request):
    request.session.clear()
    return {"ok": True}


def _storage_ready(email: str, user_id: Optional[str]) -> bool:
    """Onboarding Fase 2 (9-sep-26): antes esto miraba SOLO USUARIOS_WEBAPP,
    aunque DATABASE_AUTH_ENABLED (activo en producción desde 18-ago-26) ya
    deja que cualquiera se autoactive vía palabra de invitación --
    resultado real: un usuario nuevo terminaba el activate() con una cuenta
    Postgres activa de verdad, pero storage_ready seguía en False para
    siempre (nadie le agregaba el email a mano a USUARIOS_WEBAPP), y quedaba
    trabado en la pantalla "estamos preparando tu espacio financiero". Con
    DATABASE_AUTH_ENABLED, tener una sesión Postgres activa (user_id) YA ES
    tener el espacio listo -- activate_user() lo crea en el mismo paso.
    Sin DATABASE_AUTH_ENABLED, se mantiene el criterio legacy."""
    if DATABASE_AUTH_ENABLED:
        return bool(user_id)
    return email in USUARIOS_WEBAPP


async def _perfil_de(user_id: Optional[str], email: str) -> dict:
    """tiene_familia (jul-26, 2do usuario real, Dani) -- el front lo usa
    para ocultar lo que no le aplica (Total familia) y para mostrar su
    lado Splitwise en vez del de tarjeta en Pagos.

    Onboarding Fase 2 (9-sep-26): antes era un flag fijo en USUARIOS_WEBAPP
    (default True, el caso de Martin) -- un usuario nuevo activado vía
    invitación heredaba ese default aunque no tuviera ningún grupo
    compartido todavía. Ahora se calcula en vivo: tiene_familia = tiene
    algún grupo bilateral activo en el ledger (mismo store que Compartido).
    Se prende solo, sin tocar config, el día que alguien lo agrega a un
    grupo -- y arranca en False para cualquier cuenta nueva, que es lo
    correcto (todavía no comparte nada)."""
    if not user_id:
        cfg = USUARIOS_WEBAPP.get(email, {})
        return {"tiene_familia": cfg.get("tiene_familia", True)}
    from webapp.backend.shared_ledger_pg import _svc as _ledger_svc
    relaciones = await _ledger_svc().listar_relaciones(user_id)
    return {"tiene_familia": bool(relaciones)}


@router.get("/me")
async def me(request: Request):
    email = request.session.get("email")
    if not email:
        if DATABASE_AUTH_ENABLED and _pending_identity(request):
            raise HTTPException(status_code=403, detail="Activación requerida")
        raise HTTPException(status_code=401, detail="No autenticado")
    is_admin = False
    user_id = request.session.get("user_id")
    nombre_sesion = request.session.get("nombre", "")
    if DATABASE_AUTH_ENABLED:
        if not user_id:
            raise HTTPException(status_code=401, detail="Sesión anterior inválida")
        if not await _status_activo(user_id):
            raise HTTPException(status_code=401, detail="Sesión revocada")
        is_admin = await es_admin(user_id)
        # display_name fresco de Postgres, no el que quedó cacheado en la
        # sesión al loguearse -- evita mostrar un nombre viejo si alguien
        # lo cambió después (ver services/shared_ledger_db.py::nombre_persona).
        from webapp.backend.shared_ledger_pg import _svc as _ledger_svc
        nombre_fresco = await _ledger_svc().nombre_persona(user_id, user_id)
        if nombre_fresco:
            nombre_sesion = nombre_fresco
    from services.identidad import presentar_identidad
    identidad = presentar_identidad(user_id, nombre_sesion) if user_id else {}
    return {
        "email": email,
        **identidad,
        "nombre": identidad.get("full_name", nombre_sesion),
        "storage_ready": _storage_ready(email, user_id),
        "is_admin": is_admin,
        **(await _perfil_de(user_id, email)),
    }


async def require_auth(request: Request) -> Optional[str]:
    """Dependency para gatear endpoints. No-op (deja pasar todo) mientras
    AUTH_ENABLED sea False -- ver diseño "apagado por default" arriba.
    Devuelve el email (ya en minúscula) del usuario autenticado, que los
    endpoints traducen a su user_id de Postgres; None con auth apagado."""
    if not AUTH_ENABLED:
        return None
    email = request.session.get("email")
    if DATABASE_AUTH_ENABLED:
        user_id = request.session.get("user_id")
        if not email or not user_id:
            raise HTTPException(status_code=401, detail="No autenticado")
        if not await _status_activo(user_id):
            raise HTTPException(status_code=401, detail="Sesión revocada")
        from services.shared_ledger_db import cachear_actor_identidad
        cachear_actor_identidad(email, user_id, request.session.get("nombre", ""))
        return actor_email_webapp(email)
    if not email or email not in USUARIOS_WEBAPP:
        raise HTTPException(status_code=401, detail="No autenticado")
    return actor_email_webapp(email)
