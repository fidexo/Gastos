# webapp/backend/conexiones.py
"""Rutas de conexión OAuth con Mercado Pago y Gmail (cuarta tajada de H4,
auditoría 7-sep-26): /api/mp/*, /api/gmail/*, /api/conexiones/estado.
Dominio autocontenido -- ningún otro archivo llama a los 4 helpers privados
de acá (`_oauth_redirect_uri`/`_oauth_state_iniciar`/`_oauth_state_valido`/
`_conexion_estado`), confirmado por grep antes de mover."""
import logging
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional
from urllib.parse import urlsplit, urlunsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse

from config import (
    MP_OAUTH_CLIENT_ID, MP_OAUTH_CLIENT_SECRET,
    GOOGLE_OAUTH_CLIENT_ID, GOOGLE_OAUTH_CLIENT_SECRET,
)
from services.gmail_oauth import GmailOAuthService, SCOPE_GMAIL_READONLY
from services.mercadopago import MercadoPagoService
from services.oauth_connections import (
    guardar_conexion, leer_conexion, estado_conexiones as _estado_conexiones_pg,
)
from webapp.backend.auth import _forwarded_host_permitido, _frontend_url, require_auth
from webapp.backend.servicios import actor_email_personal

logger = logging.getLogger("uvicorn.error").getChild("fincheck")

router = APIRouter()

# Mercado Pago Connect (OAuth, jul-30, Fase A): UNA aplicación registrada en
# el panel de MP Developers (cuenta de Martin) sirve para que CUALQUIER
# usuario secundario (ej. Dani) conecte su propia cuenta con un click, sin
# que Martin tenga que generarle un access_token a mano -- ver config.py.
MP_OAUTH_ENABLED = bool(MP_OAUTH_CLIENT_ID and MP_OAUTH_CLIENT_SECRET)

# Gmail Connect (OAuth, jul-31): mismo patrón que MP Connect de arriba,
# pero reusa el MISMO client de Google ya usado para el login de la webapp
# (GOOGLE_OAUTH_CLIENT_ID/SECRET) -- no hace falta ninguna env var nueva,
# solo que ese client tenga registrado el scope gmail.readonly (Pantalla de
# consentimiento de OAuth) y el redirect URI /api/gmail/callback (Google
# Cloud Console), pasos manuales que hace Martin, ver skill bna-gmail-watcher.
GMAIL_OAUTH_ENABLED = bool(GOOGLE_OAUTH_CLIENT_ID and GOOGLE_OAUTH_CLIENT_SECRET)


def _oauth_redirect_uri(request: Request, route_name: str) -> str:
    """URL de ESTE backend para que el proveedor OAuth (MP o Gmail) redirija
    ahí después de que el usuario acepte -- mismo problema que el login de
    Google (auth.py::login): detrás de un proxy (Firebase Hosting) delante
    de Cloud Run, request.url_for() arma la URL con el hostname INTERNO de
    Cloud Run (*.run.app), no el dominio público real. Mismo fix: reescribir
    el host con X-Forwarded-Host cuando estamos en Cloud Run (K_SERVICE).
    Antes era _mp_redirect_uri/_gmail_redirect_uri, dos funciones idénticas
    salvo el nombre de ruta -- ver auditoría de Mis Finanzas #7."""
    base = str(request.url_for(route_name))
    if os.environ.get("K_SERVICE"):
        forwarded_host = _forwarded_host_permitido(request)
        if forwarded_host:
            partes = urlsplit(base)
            base = urlunsplit(partes._replace(netloc=forwarded_host))
    return base


def _oauth_state_iniciar(request: Request, session_key: str) -> str:
    """Genera y guarda en la sesión firmada el state anti-CSRF de un flujo
    OAuth -- mismo mecanismo para MP y Gmail Connect, se valida en el
    callback correspondiente vía _oauth_state_valido."""
    state = secrets.token_urlsafe(24)
    request.session[session_key] = state
    return state


def _oauth_state_valido(request: Request, session_key: str, code: Optional[str],
                         state: Optional[str], error: Optional[str]) -> bool:
    """Valida el callback de un flujo OAuth (código presente, state coincide
    con el guardado en la sesión) y limpia el state si es válido -- mismo
    chequeo para MP y Gmail Connect, antes duplicado función por función,
    con riesgo de que uno quedara con una validación más débil que el otro
    por un copy-paste desactualizado (ver auditoría de Mis Finanzas #7)."""
    if error or not code or not state or state != request.session.get(session_key):
        return False
    request.session.pop(session_key, None)
    return True


async def _conexion_estado(servicio: str, actor_email: str) -> dict:
    """GET /api/{mp,gmail}/estado -- mismo patrón para los dos proveedores:
    solo mira si hay una conexión activa en Postgres, no valida en vivo si
    el token sigue siendo válido.

    Onboarding Fase 1, lote 2, tajada D2/D3 (9-sep-26): llama
    services.oauth_connections directo -- leer_conexion() ya era una
    fachada 100% Postgres, no necesitaba un SheetsService."""
    conexion = await leer_conexion(servicio, actor_email)
    return {"conectado": conexion is not None}


@router.get("/api/mp/conectar")
async def mp_conectar(request: Request, _auth: Optional[str] = Depends(require_auth)):
    """Arma la URL de autorización de Mercado Pago Connect -- el front hace
    window.location = esa URL (no un fetch normal, es una navegación real:
    MP tiene que ver al USUARIO en el browser, no a la webapp). `state`
    (anti-CSRF) se guarda en la sesión firmada, mismo mecanismo que ya usa
    el login de Google -- se valida en /api/mp/callback."""
    if not MP_OAUTH_ENABLED:
        raise HTTPException(status_code=503, detail="Mercado Pago Connect no está configurado en el servidor.")
    if not _auth:
        raise HTTPException(status_code=401, detail="No autenticado.")
    state = _oauth_state_iniciar(request, "mp_oauth_state")
    redirect_uri = _oauth_redirect_uri(request, "mp_callback")
    url = (
        "https://auth.mercadopago.com/authorization"
        f"?client_id={MP_OAUTH_CLIENT_ID}&response_type=code&platform_id=mp"
        f"&redirect_uri={redirect_uri}&state={state}"
    )
    return {"url": url}


@router.get("/api/mp/callback", name="mp_callback")
async def mp_callback(
    request: Request,
    code: Optional[str] = None,
    state: Optional[str] = None,
    error: Optional[str] = None,
    _auth: Optional[str] = Depends(require_auth),
):
    """MP redirige acá después de que el usuario acepta (o cancela).
    Guarda directo en Postgres (onboarding Fase 1, lote 2, tajada D-mirror,
    9-sep-26: el espejo best-effort a _CONEXIONES se retiró, sin caller
    productivo que lo leyera -- ya no hace falta un SheetsService acá)."""
    frontend = _frontend_url(request)
    if not MP_OAUTH_ENABLED:
        raise HTTPException(status_code=503, detail="Mercado Pago Connect no está configurado en el servidor.")
    if not _auth:
        raise HTTPException(status_code=401, detail="No autenticado.")
    if not _oauth_state_valido(request, "mp_oauth_state", code, state, error):
        return RedirectResponse(f"{frontend}/ajustes?mp_error=1")

    # try/except (14-sep-26, auditoría cruzada): antes, un fallo acá (code
    # vencido, timeout de red hacia MP, error al guardar en Postgres) subía
    # sin capturar hasta el handler genérico -- el usuario volvía de MP y
    # veía un JSON crudo en la pestaña en vez de la webapp. Mismo patrón que
    # ya usa auth.py::login (try/except + redirect con error), nunca
    # aplicado acá cuando se armó este endpoint.
    redirect_uri = _oauth_redirect_uri(request, "mp_callback")
    try:
        datos = await MercadoPagoService.intercambiar_code(code, redirect_uri)
        expira = (
            datetime.now(timezone.utc)
            + timedelta(seconds=datos.get("expires_in", 15552000))
        ).isoformat()
        await guardar_conexion(
            "mp", datos["access_token"], datos.get("refresh_token", ""), expira,
            datos.get("user_id", ""), _auth)
    except Exception:
        logger.exception("mp_callback: no pude completar la conexión de Mercado Pago")
        return RedirectResponse(f"{frontend}/ajustes?mp_error=1")

    return RedirectResponse(f"{frontend}/ajustes?mp_conectado=1")


@router.get("/api/mp/estado")
async def mp_estado(_auth: Optional[str] = Depends(require_auth)):
    """Para que el front sepa si ya hay una cuenta de MP conectada (mostrar
    'Conectar Mercado Pago' o 'Ya conectado')."""
    return await _conexion_estado("mp", actor_email_personal(_auth))


@router.get("/api/gmail/conectar")
async def gmail_conectar(request: Request, _auth: Optional[str] = Depends(require_auth)):
    """Arma la URL de autorización de Google para leer Gmail -- mismo
    mecanismo que /api/mp/conectar (navegación real del browser, no fetch).
    access_type=offline pide refresh_token; prompt=consent lo FUERZA incluso
    si este usuario ya había aceptado antes (si no, Google solo manda
    refresh_token la primera vez que se otorga un scope, y acá puede hacer
    falta pedirlo de nuevo cada ~7 días mientras la app esté en modo Testing
    -- ver services/gmail_oauth.py)."""
    if not GMAIL_OAUTH_ENABLED:
        raise HTTPException(status_code=503, detail="Gmail Connect no está configurado en el servidor.")
    if not _auth:
        raise HTTPException(status_code=401, detail="No autenticado.")
    state = _oauth_state_iniciar(request, "gmail_oauth_state")
    redirect_uri = _oauth_redirect_uri(request, "gmail_callback")
    url = (
        "https://accounts.google.com/o/oauth2/v2/auth"
        f"?client_id={GOOGLE_OAUTH_CLIENT_ID}&response_type=code"
        f"&scope={SCOPE_GMAIL_READONLY}&access_type=offline&prompt=consent"
        f"&redirect_uri={redirect_uri}&state={state}"
    )
    return {"url": url}


@router.get("/api/gmail/callback", name="gmail_callback")
async def gmail_callback(
    request: Request,
    code: Optional[str] = None,
    state: Optional[str] = None,
    error: Optional[str] = None,
    _auth: Optional[str] = Depends(require_auth),
):
    """Google redirige acá después de que el usuario acepta (o cancela).
    Mismo patrón Postgres-first que /api/mp/callback."""
    frontend = _frontend_url(request)
    if not GMAIL_OAUTH_ENABLED:
        raise HTTPException(status_code=503, detail="Gmail Connect no está configurado en el servidor.")
    if not _auth:
        raise HTTPException(status_code=401, detail="No autenticado.")
    if not _oauth_state_valido(request, "gmail_oauth_state", code, state, error):
        return RedirectResponse(f"{frontend}/ajustes?gmail_error=1")

    # try/except: mismo motivo que mp_callback -- un fallo de red/Postgres
    # acá no debe escapar como JSON crudo.
    redirect_uri = _oauth_redirect_uri(request, "gmail_callback")
    try:
        datos = await GmailOAuthService.intercambiar_code(code, redirect_uri)
        expira = (
            datetime.now(timezone.utc)
            + timedelta(seconds=datos.get("expires_in", 3600))
        ).isoformat()
        refresh_token = datos.get("refresh_token", "")
        if not refresh_token:
            # Pasa si el usuario ya había aceptado antes SIN prompt=consent
            # -- acá siempre se pide, así que en teoría no debería faltar;
            # si llegara a faltar, no hay forma de renovar el acceso sin
            # volver a mandarlo por todo el flujo.
            return RedirectResponse(f"{frontend}/ajustes?gmail_error=1")
        await guardar_conexion("gmail", datos["access_token"], refresh_token, expira, "", _auth)
    except Exception:
        logger.exception("gmail_callback: no pude completar la conexión de Gmail")
        return RedirectResponse(f"{frontend}/ajustes?gmail_error=1")

    return RedirectResponse(f"{frontend}/ajustes?gmail_conectado=1")


@router.get("/api/gmail/estado")
async def gmail_estado(_auth: Optional[str] = Depends(require_auth)):
    """Para que el front sepa si ya hay Gmail conectado (mostrar 'Conectar
    Gmail' o 'Ya conectado'). Mismo criterio simple que /api/mp/estado --
    NO valida en vivo si el refresh_token sigue vivo, este endpoint solo
    refleja lo que sync_gmail_secundarios_job ya detectó y persistió.

    Corregido (1-sep-26): antes esto podía decir 'conectado' para siempre
    aunque el token de Testing hubiera vencido -- el job detectaba la falla
    pero nunca la guardaba en ningún lado. Ahora sí la persiste
    (reauth_required, ver services/oauth_connections.py::
    marcar_conexion_invalida), así que la ventana de "dice conectado sin
    estarlo" quedó acotada al intervalo del job (~2 min en Cloud Run), no
    indefinida."""
    return await _conexion_estado("gmail", actor_email_personal(_auth))


@router.get("/api/conexiones/estado")
async def conexiones_estado(_auth: Optional[str] = Depends(require_auth)):
    """MP y Gmail en una sola lectura para la carga inicial de Registros."""
    estado = await _estado_conexiones_pg(actor_email_personal(_auth))
    return {"mp": bool(estado.get("mp")), "gmail": bool(estado.get("gmail"))}
