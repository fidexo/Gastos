# webapp/backend/main.py
"""API de la webapp de Fincheck -- capa HTTP fina sobre los servicios que
comparte con el bot de Telegram (ver skill fincheck-arquitectura: "nunca
duplicar lógica de negocio"). Postgres/Supabase es la fuente de verdad; las
integraciones con Google Sheets que quedan son espejos residuales durante el
corte y no definen el estado financiero canónico.

Auth: login con Google, ver webapp/backend/auth.py. Se activa SOLO cuando
las 4 env vars de OAuth están completas en .env -- mientras no lo estén,
AUTH_ENABLED es False y la API corre exactamente igual que sin login
(NO exponer este proceso a internet mientras esté en ese estado).

Correr local: py -m uvicorn webapp.backend.main:app --reload --port 8000
(desde la raíz del proyecto, para que encuentre .env y las credenciales).
"""
import asyncio
import logging
import os
import re
import secrets
import sys
import time
from collections import defaultdict, deque
from contextvars import ContextVar
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from gspread.exceptions import APIError

# Permite correr "py -m uvicorn webapp.backend.main:app" desde la raíz del
# repo sin instalar el proyecto como paquete.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from config import (
    # SHEET_ID no se usa acá adentro, pero queda importado a propósito:
    # tests/test_webapp_backend.py lo referencia como wm.SHEET_ID (dot-access,
    # invisible a un grep de "SHEET_ID(" -- mismo patrón que _servicios_de).
    SHEET_ID, SESSION_SECRET_KEY, CORS_EXTRA_ORIGINS, WEBAPP_RATE_LIMIT_PER_MINUTE,
    DATABASE_URL, WEBAPP_TRUSTED_HOSTS,
)
from finance.constants import CATEGORIAS_BASE
from services import mis_pagos
from finance.utils import (
    mes_actual, norm as _norm, MESES as _MESES,
    mes_a_serial as _mes_a_serial, limpiar_numero as _limpiar_numero,
    parse_fecha as _parse_fecha_real,
)
from services.personal_data_db import PersonalDataStore, ResultadoUpsertTransaccion
from services.detected_movements_db import DetectedMovementsStore
from services.gmail_watcher import mes_imputado_bna, redes_de_tarjeta
from services.cambios import push_cambio
from services.personal_data_mirror import (
    agregar_palabra_diccionario, actualizar_categoria_diccionario,
    crear_categoria_propia, sync_contadores_diccionario,
)
from services.oauth_connections import estado_conexiones, conexiones_rotas
from services.resumen_db import ResumenStore
from services.resumen_semanal import obtener_resumen_semanal
from services.shared_ledger_db import resolver_actor_user_id
from finance.utils import agregar_anual

from webapp.backend.schemas import (
    GastoFila, MovimientoAceptar, MovimientoVincular,
)
from webapp.backend.auth import router as auth_router, require_auth
from webapp.backend.cargas import (
    router as cargas_router,
    _validar_mes_carga_manual, _user_id_cargas_manuales,
    _conceptos_carga_manual_activos, _estados_cargas_manuales_postgres, sugerir_vinculo_fijo,
    _pagado_por_concepto,
)
from webapp.backend.categorias import router as categorias_router
from webapp.backend.client_ip import ip_cliente
from webapp.backend.conexiones import router as conexiones_router
from webapp.backend.cron import router as cron_router
from webapp.backend.diccionario import router as diccionario_router
from webapp.backend.gastos import router as gastos_router
from webapp.backend.paneles import router as paneles_router
from webapp.backend.pdf_import import router as pdf_import_router
from webapp.backend.tarjetas import router as tarjetas_router
from webapp.backend.servicios import (
    _cache_servicios,
    # _servicios_de no se usa acá adentro, pero queda importado a propósito:
    # tests/test_webapp_backend.py lo llama como wm._servicios_de(...).
    _servicios_de,
    _bot_data_fresco,
    # H4 (auditoría 7-sep-26/8-sep-26): estas vivían acá, se movieron a
    # servicios.py para que routers extraídos (webapp/backend/diccionario.py,
    # webapp/backend/tarjetas.py, webapp/backend/cron.py,
    # webapp/backend/pdf_import.py, webapp/backend/paneles.py,
    # webapp/backend/gastos.py) las usen sin import circular -- se
    # reimportan con el nombre viejo donde aplica para no tocar los call
    # sites que ya las usan así en este archivo.
    actor_email_personal as _actor_email_personal,
    user_id_postgres as _user_id_postgres,
    listar_categorias_detalle_postgres as _listar_categorias_detalle_postgres,
    periodo_etiqueta as _periodo_etiqueta,
    mes_mas_reciente_postgres as _mes_mas_reciente_postgres,
    monto_con_signo as _monto_con_signo,
    fecha_fila as _fecha_fila,
    compartido_final as _compartido_final,
    HOJA_GASTOS_APP, HOJA_GASTOS_TC, HOJA_STAGING_POR_BANCO,
    # /api/estado-operativo sigue en este archivo pero necesita el mismo
    # singleton de jobs de PDF que webapp/backend/pdf_import.py.
    _pdf_jobs_store,
)
from webapp.backend.shared_ledger_pg import router as ledger_router
from webapp.backend.shared_ledger_pg import require_user_id as require_ledger_user_id, _svc as _ledger_svc

logger = logging.getLogger("uvicorn.error").getChild("fincheck")
logger.setLevel(logging.INFO)

app = FastAPI(title="Fincheck API")
_rate_limit_ventanas: dict[str, deque[float]] = defaultdict(deque)
_request_id_ctx: ContextVar[str] = ContextVar("fincheck_request_id", default="-")
_REQUEST_ID_RE = re.compile(r"^[a-fA-F0-9]{16,32}$")

# SessionMiddleware siempre presente (auth.py accede a request.session en
# /api/auth/me y /logout sin chequear AUTH_ENABLED) -- pero con AUTH_ENABLED
# en False nadie llega a tener una sesión real (login devuelve 503), así que
# la clave "no configurada" es inofensiva en ese estado.
#
# https_only=True solo en Cloud Run (detectado vía K_SERVICE, que la
# plataforma siempre setea en el contenedor) -- en local (py -m uvicorn sin
# HTTPS) exigirlo rompería el login de siempre, porque el browser nunca
# manda una cookie "Secure" por http://localhost.
#
# session_cookie="__session" (jul-29): Firebase Hosting (mi-sitio-firebase.web.app
# -> Cloud Run) descarta TODAS las cookies del request excepto una llamada
# EXACTAMENTE "__session" -- es una limitación de diseño documentada (así
# puede seguir cacheando contenido estático en su CDN sin arriesgar servir
# la cookie de un usuario a otro). Con el nombre default "session", Cloud
# Run nunca veía la cookie -- confirmado con un endpoint de diagnóstico
# temporal (request.headers "cookie" ausente pasando por Firebase Hosting,
# presente pegando directo a Cloud Run) -- y el login fallaba siempre con
# MismatchingStateError en /api/auth/callback. Entrando directo por la URL
# de Cloud Run esto no importa (cualquier nombre de cookie funciona igual).
app.add_middleware(
    SessionMiddleware,
    secret_key=SESSION_SECRET_KEY or "clave-temporal-sin-auth-configurada",
    https_only=bool(os.environ.get("K_SERVICE")),
    session_cookie="__session",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://localhost:3000", *CORS_EXTRA_ORIGINS],
    allow_credentials=True,  # necesario para que la cookie de sesión viaje cross-origin
    allow_methods=["*"],
    allow_headers=["*"],
)

# Host real: Firebase llega con Host de Cloud Run y conserva el público en
# X-Forwarded-Host. Los redirects OAuth validan este último contra la lista
# exacta en auth.py; acá además se rechazan hosts arbitrarios antes de servir
# cualquier dato. Los hosts directos de Cloud Run se configuran por nombre
# exacto en WEBAPP_TRUSTED_HOSTS: no se acepta *.run.app porque otro servicio
# bajo ese dominio no es un origen confiable de Fincheck.
app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=sorted({
        *WEBAPP_TRUSTED_HOSTS,
        "localhost", "127.0.0.1", "testserver",
    }),
)

_METODOS_ESCRITURA = {"POST", "PUT", "PATCH", "DELETE"}
_ORIGENES_DESARROLLO = {"http://localhost:5173", "http://localhost:3000"}
_CSP = "; ".join((
    "default-src 'self'",
    "base-uri 'self'",
    "object-src 'none'",
    "frame-ancestors 'none'",
    "form-action 'self'",
    "script-src 'self'",
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob:",
    "font-src 'self' data:",
    "connect-src 'self'",
    "manifest-src 'self'",
))


def _request_id_actual() -> str:
    return _request_id_ctx.get()


def _respuesta_error(status_code: int, detail, request: Optional[Request] = None) -> JSONResponse:
    request_id = getattr(getattr(request, "state", None), "request_id", None)
    return JSONResponse(
        status_code=status_code,
        content={"detail": detail, "error_id": request_id or _request_id_actual()},
    )


def _origen_web_permitido(valor: str) -> bool:
    """Allowlist para Origin/Referer de escrituras iniciadas por navegador."""
    try:
        parsed = urlsplit(valor)
    except ValueError:
        return False
    if parsed.username or parsed.password or not parsed.hostname:
        return False
    origen = f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"
    if origen in _ORIGENES_DESARROLLO or origen in CORS_EXTRA_ORIGINS:
        return True
    host = parsed.hostname.lower()
    return (
        parsed.scheme.lower() == "https"
        and parsed.port is None
        and host in WEBAPP_TRUSTED_HOSTS
    )


def _es_escritura_cross_site(request: Request) -> bool:
    if request.method.upper() not in _METODOS_ESCRITURA:
        return False
    origin = request.headers.get("origin")
    if origin:
        return not _origen_web_permitido(origin)
    referer = request.headers.get("referer")
    if referer:
        return not _origen_web_permitido(referer)
    # Cloud Scheduler/Tasks y clientes de servidor no envían Fetch Metadata.
    # Un navegador moderno sí: cross-site sin Origin se rechaza igualmente.
    return request.headers.get("sec-fetch-site", "").lower() == "cross-site"

@app.middleware("http")
async def _sin_cache(request: Request, call_next):
    # Datos financieros personales -- que ningún cache (CDN de Firebase
    # Hosting, browser) los guarde, sea cual sea la ruta.
    recibido = (request.headers.get("x-request-id") or "").strip()
    request_id = recibido.lower() if _REQUEST_ID_RE.fullmatch(recibido) else secrets.token_hex(8)
    request.state.request_id = request_id
    token_request_id = _request_id_ctx.set(request_id)
    inicio = time.monotonic()
    if request.url.path.startswith("/api/") and _es_escritura_cross_site(request):
        response = _respuesta_error(
            403, "Origen no autorizado para modificar datos.", request,
        )
    else:
        response = None
    if response is None and request.url.path.startswith("/api/"):
        ip = ip_cliente(request)
        ahora = time.monotonic()
        ventana = _rate_limit_ventanas[ip]
        while ventana and ventana[0] <= ahora - 60:
            ventana.popleft()
        if len(ventana) >= WEBAPP_RATE_LIMIT_PER_MINUTE:
            response = _respuesta_error(
                429, "Demasiadas solicitudes; intentá de nuevo en un minuto.", request,
            )
            response.headers["Retry-After"] = "60"
        else:
            ventana.append(ahora)
    if response is None:
        try:
            response = await call_next(request)
        except Exception:
            logger.exception(
                "request_failed request_id=%s method=%s path=%s",
                request_id, request.method, request.url.path,
            )
            response = _respuesta_error(
                500,
                "Ocurrió un error inesperado. Reintentá; si continúa, informá el código.",
                request,
            )
    es_escritura = request.method in {"POST", "PUT", "PATCH", "DELETE"}
    es_callback_oauth = request.url.path in {"/api/mp/callback", "/api/gmail/callback"}
    if response.status_code < 400 and (es_escritura or es_callback_oauth):
        for svc in _cache_servicios.values():
            svc.sheets.invalidar_cache_lecturas()
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Content-Security-Policy"] = _CSP
    response.headers["X-Request-ID"] = request_id
    if os.environ.get("K_SERVICE"):
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    if request.url.path.startswith("/api/"):
        logger.info(
            "request_complete request_id=%s method=%s path=%s status=%s duration_ms=%s",
            request_id, request.method, request.url.path, response.status_code,
            round((time.monotonic() - inicio) * 1000),
        )
    _request_id_ctx.reset(token_request_id)
    return response


app.include_router(auth_router)
app.include_router(ledger_router)
app.include_router(diccionario_router)
app.include_router(tarjetas_router)
app.include_router(cron_router)
app.include_router(conexiones_router)
app.include_router(cargas_router)
app.include_router(categorias_router)
app.include_router(pdf_import_router)
app.include_router(paneles_router)
app.include_router(gastos_router)


@app.exception_handler(ValueError)
async def value_error_handler(request: Request, exc: ValueError):
    # mes_a_serial/limpiar_numero (services/sheets.py) tiran ValueError con
    # mensaje ya legible ante un mes o monto con formato inválido -- sin este
    # handler, FastAPI lo deja subir como 500 genérico en vez de un 422 claro.
    return _respuesta_error(422, str(exc), request)


@app.exception_handler(RuntimeError)
async def runtime_error_handler(request: Request, exc: RuntimeError):
    # Las guardas _verificar_* (services/sheets.py) tiran RuntimeError con
    # mensaje legible cuando una hoja no tiene la estructura fija esperada
    # (ej. CARGAS MANUALES/CUOTAS/PROYECCIÓN) -- en la mayoría de los
    # endpoints de LECTURA ya se captura puntualmente y se degrada con
    # gracia (ver /api/para-hoy, /api/cuotas, ago-13), pero un write path
    # nuevo que dispare esta guarda sin capturarla (ej. POST /api/cargas/
    # sueldo si RESUMEN cambia de estructura) no debe llegar como 500 pelado
    # sin detalle -- mismo criterio que el handler de ValueError de arriba.
    return _respuesta_error(409, str(exc), request)


@app.exception_handler(APIError)
async def sheets_api_error_handler(request: Request, exc: APIError):
    """Convierte la cuota de Sheets en un error recuperable y reconocible.

    El frontend puede conservar su última copia en memoria en vez de quedar
    girando o mostrar un 500 genérico.
    """
    if "429" in str(exc):
        respuesta = _respuesta_error(
            429, "Google Sheets está temporalmente ocupado. Reintentá en unos segundos.", request,
        )
        respuesta.headers["Retry-After"] = "10"
        return respuesta
    return _respuesta_error(502, "No pude leer Google Sheets.", request)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    """Falla cerrada: detalle sólo en logs, código correlacionable al usuario."""
    logger.exception(
        "request_failed request_id=%s method=%s path=%s",
        getattr(request.state, "request_id", _request_id_actual()),
        request.method, request.url.path,
    )
    return _respuesta_error(
        500, "Ocurrió un error inesperado. Reintentá; si continúa, informá el código.", request,
    )


# HOJA_GASTOS_APP/HOJA_GASTOS_TC/HOJA_STAGING_POR_BANCO viven en servicios.py
# desde H4 (8-sep-26, octava tajada) -- este archivo las sigue necesitando
# (buscar_movimientos, _resolver_destino_movimiento) igual que
# webapp/backend/gastos.py, importadas arriba.

# Fase 1 (23-ago-26) de automatizar el cierre del resumen de tarjeta desde
# el import de PDF (services/pdf_estado_cuenta.py) -- antes, aceptar un
# consumo detectado por PDF cae al else genérico de aceptar_movimiento y
# terminaba en GASTOS BOT junto con gastos sueltos del día a día, sin
# alimentar CATEGORÍAS ni la deuda real de pagos.py (esas dependen de
# GASTOS TC/CARGAS MANUALES, que solo la skill manual cargar-resumen-
# mati-sheets escribía). `fuente` (columna B de MOVIMIENTOS DETECTADOS)
# para estos 4 importadores es el prefijo que arma cada procesar_pdf_*,
# no el "BNA"/"SANTANDER" plano de los watchers de mail -- no colisiona
# con HOJA_STAGING_POR_BANCO de arriba.
FUENTES_PDF_TARJETA = {
    "BNA_VISA": "VISA", "BNA_MASTERCARD": "MC", "MP_PDF": "MP",
    "SANTANDER_VISA": "VISA", "SANTANDER_AMEX": "AMEX",
}

@app.get("/api/health")
async def health():
    return {"ok": True, "revision": os.getenv("K_REVISION")}


@app.get("/api/estado-operativo")
async def estado_operativo(
    _auth: Optional[str] = Depends(require_auth),
    user_id: str = Depends(require_ledger_user_id),
):
    """Diagnóstico autenticado, agregado y de solo lectura."""
    from services.operational_status import construir_estado_operativo
    from services.oauth_health import verificar_conexiones_oauth

    resultado = await construir_estado_operativo(
        database_url=DATABASE_URL,
        user_id=user_id,
        leer_conexiones=lambda: verificar_conexiones_oauth(
            _actor_email_personal(_auth)),
        listar_tarjetas_pendientes=lambda: _ledger_svc().listar_card_pendientes(user_id),
        pdf_jobs=_pdf_jobs_store(),
    )
    if resultado["status"] == "degraded":
        logger.warning("operational_status_degraded request_id=%s", _request_id_ctx.get())
    return resultado


@app.get("/api/categorias")
async def categorias(_auth: Optional[str] = Depends(require_auth)):
    # `categorias` preserva el contrato consumido por toda la webapp;
    # `detalle` agrega ownership para que Ajustes proteja las categorías base.
    detalle = await _listar_categorias_detalle_postgres(_auth)
    return {"categorias": [fila["name"] for fila in detalle], "detalle": detalle}


async def _resumen_productivo(user_id: str) -> dict:
    """Los períodos son independientes entre sí -- cada uno arma su propia
    conexión del pool (ver ResumenStore.calcular_resumen). Perfilado 9-sep-26:
    la DB corre cada query en <150ms (pg_stat_statements), pero recorrerlos
    secuencialmente pagaba la latencia cross-region (Cloud Run us-central1 <->
    Supabase sa-east-1) una vez por período -- con asyncio.gather se paga una
    sola vez para todos, era el grueso de los 8-10s reales de /api/resumen y
    /api/resumen-anual (mismo motor)."""
    from services.resumen_db import ResumenStore

    store = ResumenStore(DATABASE_URL)
    try:
        periodos = await store.listar_periodos(user_id)
        etiquetas = [_periodo_etiqueta(periodo) for periodo in periodos]
        resultados = await asyncio.gather(*(
            store.calcular_resumen(user_id, etiqueta, periodo)
            for etiqueta, periodo in zip(etiquetas, periodos)
        ))
        kpis = dict(zip(etiquetas, resultados))
    finally:
        await store.close()
    meses = [_periodo_etiqueta(periodo) for periodo in periodos]
    return {
        "meses": meses, "kpis": kpis,
        "mesnum": {m: (2000 + int(m[-2:])) * 12 + _MESES.index(m[:3]) for m in meses},
        "cuotas": [], "series": {}, "promedios": {}, "vencs": [],
    }


@app.get("/api/resumen")
async def resumen(_auth: Optional[str] = Depends(require_auth)):
    datos = await _resumen_productivo(_user_id_postgres(_auth))
    if not datos["meses"]:
        raise HTTPException(status_code=502, detail="No hay meses financieros en Postgres.")
    return datos


@app.get("/api/resumen-semanal")
async def resumen_semanal(_auth: Optional[str] = Depends(require_auth)):
    if not DATABASE_URL:
        raise HTTPException(status_code=503, detail="DATABASE_URL no configurado.")
    return await obtener_resumen_semanal(DATABASE_URL, _user_id_postgres(_auth))


@app.get("/api/resumen-postgres")
async def resumen_postgres(mes: str, _auth: Optional[str] = Depends(require_auth)):
    """Diagnóstico puntual del mismo motor Postgres productivo de RESUMEN.

    Disponible para cualquier usuario con identidad Postgres.
    """
    from services.resumen_db import ResumenNoDisponible, ResumenStore
    from services.shared_ledger_db import resolver_actor_user_id

    if not DATABASE_URL:
        raise HTTPException(status_code=503, detail="DATABASE_URL no configurado.")
    try:
        user_id = resolver_actor_user_id(_auth)
    except ValueError:
        raise HTTPException(status_code=403, detail="Este usuario no tiene ledger en Postgres todavía.")
    try:
        occurred_on = date(1899, 12, 30) + timedelta(days=_mes_a_serial(mes))
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail=f"Mes inválido: {mes}") from None
    store = ResumenStore(DATABASE_URL)
    try:
        try:
            return await store.calcular_resumen(user_id, mes, occurred_on)
        except ResumenNoDisponible as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    finally:
        await store.close()


@app.get("/api/categorias-postgres")
async def categorias_postgres(mes: str, _auth: Optional[str] = Depends(require_auth)):
    """Diagnóstico puntual del mismo motor Postgres productivo de CATEGORÍAS."""
    from services.categorias_db import CategoriasStore
    from services.shared_ledger_db import resolver_actor_user_id

    if not DATABASE_URL:
        raise HTTPException(status_code=503, detail="DATABASE_URL no configurado.")
    try:
        user_id = resolver_actor_user_id(_auth)
    except ValueError:
        raise HTTPException(status_code=403, detail="Este usuario no tiene ledger en Postgres todavía.")
    occurred_on = date(1899, 12, 30) + timedelta(days=_mes_a_serial(mes))
    store = CategoriasStore(DATABASE_URL)
    try:
        return await store.calcular_categorias(user_id, occurred_on)
    finally:
        await store.close()


@app.get("/api/proyeccion-postgres")
async def proyeccion_postgres(
    mes: str, meses_futuros: int = 6, inflacion: float = 0.02,
    _auth: Optional[str] = Depends(require_auth),
):
    """Diagnóstico puntual del motor Postgres productivo de PROYECCIÓN.
    Disponible para cualquier usuario con un RESUMEN completo.
    `inflacion` es el supuesto manual de PROYECCIÓN!B2 en Sheets -- pasar
    el mismo valor que tiene la hoja real para poder comparar mes a mes."""
    from services.proyeccion_db import ProyeccionNoDisponible, ProyeccionStore
    from services.resumen_db import ResumenNoDisponible
    from services.shared_ledger_db import resolver_actor_user_id

    if not DATABASE_URL:
        raise HTTPException(status_code=503, detail="DATABASE_URL no configurado.")
    try:
        user_id = resolver_actor_user_id(_auth)
    except ValueError:
        raise HTTPException(status_code=403, detail="Este usuario no tiene ledger en Postgres todavía.")
    try:
        occurred_on = date(1899, 12, 30) + timedelta(days=_mes_a_serial(mes))
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail=f"Mes inválido: {mes}") from None
    store = ProyeccionStore(DATABASE_URL)
    try:
        try:
            return await store.calcular_proyeccion(user_id, mes, occurred_on, meses_futuros, inflacion)
        except ResumenNoDisponible as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ProyeccionNoDisponible as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    finally:
        await store.close()


@app.get("/api/resumen-anual")
async def resumen_anual(_auth: Optional[str] = Depends(require_auth)):
    datos = await _resumen_productivo(_user_id_postgres(_auth))
    if datos is None or not datos["meses"]:
        raise HTTPException(status_code=502, detail="No hay meses financieros en Postgres.")
    inflacion = {m: datos["kpis"][m].get("inflacion_mensual") for m in datos["meses"]}
    dolar = {m: datos["kpis"][m].get("dolar_blue") for m in datos["meses"]}
    mes_base = datos["meses"][-1]
    por_anio = {}
    for mes in datos["meses"]:
        por_anio.setdefault(2000 + int(mes[-2:]), []).append(mes)
    anios = []
    for anio, meses in sorted(por_anio.items()):
        def agregar(clave):
            return agregar_anual({m: datos["kpis"][m].get(clave, 0) for m in meses}, inflacion, dolar, mes_base)
        anios.append({"anio": anio, "meses": len(meses), "ingresos": agregar("ingresos"), "saldo": agregar("saldo")})
    return {"mes_base": mes_base, "anios": anios}


@app.get("/api/dashboard/categorias")
async def dashboard_categorias(_auth: Optional[str] = Depends(require_auth)):
    from services.categorias_db import CategoriasStore
    from services.resumen_db import ResumenStore

    user_id = _user_id_postgres(_auth)
    resumen_store = ResumenStore(DATABASE_URL)
    categorias_store = CategoriasStore(DATABASE_URL)
    try:
        periodos = await resumen_store.listar_periodos(user_id)
        por_mes = list(await asyncio.gather(
            *(categorias_store.calcular_categorias(user_id, p) for p in periodos)))
    finally:
        await resumen_store.close()
        await categorias_store.close()
    meses = [_periodo_etiqueta(p) for p in periodos]
    nombres = sorted({nombre for fila in por_mes for nombre in fila})
    series = {nombre: [fila.get(nombre, 0.0) for fila in por_mes] for nombre in nombres}
    series = {nombre: valores for nombre, valores in series.items() if any(valores)}
    promedios = {
        nombre: round(sum(valores) / len(valores)) if valores else 0
        for nombre, valores in series.items()
    }
    return {
        "meses": meses, "series": series, "promedios": promedios,
        "mesnum": {m: (2000 + int(m[-2:])) * 12 + _MESES.index(m[:3]) for m in meses},
        "kpis": {m: {} for m in meses}, "cuotas": [], "vencs": [],
    }


async def _leer_cuotas_postgres(actor_email: Optional[str]) -> dict:
    from services.cuotas_db import CuotasStore

    user_id = _user_id_postgres(actor_email)
    store = CuotasStore(DATABASE_URL)
    try:
        return await store.leer_cuotas(user_id)
    finally:
        await store.close()


@app.get("/api/cuotas")
async def cuotas(_auth: Optional[str] = Depends(require_auth)):
    """Datos de la pantalla Cuotas desde la fuente productiva Postgres."""
    return await _leer_cuotas_postgres(_auth)


@app.get("/api/cuotas-postgres")
async def cuotas_postgres(_auth: Optional[str] = Depends(require_auth)):
    """Alias diagnóstico temporal del mismo camino productivo de /api/cuotas."""
    return await _leer_cuotas_postgres(_auth)


async def _gather_tolerante(*items: tuple[str, "asyncio.Future", object]) -> tuple[list, list[str]]:
    """Cinturón extra para /api/para-hoy (bug real, ago-13, ver skill
    fincheck-arquitectura): agrega varias lecturas independientes SIN dejar
    que una sola excepción tumbe toda la pestaña "Hoy" -- cada `(nombre,
    coro, default)` que falle queda logueado y se sustituye por su default,
    el resto de la bandeja se sigue mostrando igual. Complementa (no
    reemplaza) los try/except puntuales dentro de cada función de servicio,
    que siguen siendo la primera línea de defensa.

    Hallazgo de auditoría (11-oct-26): antes el default silencioso era
    indistinguible de "no hay nada" -- una recurrencia bloqueada (o
    cualquier otra sección tolerante) que no se pudo ni siquiera CHEQUEAR
    desaparecía de Hoy igual que si de verdad no hubiera nada pendiente.
    Ahora también devuelve los nombres que fallaron, para que el caller
    pueda avisarlo en vez de mentir con un default vacío."""
    resultados = await asyncio.gather(*(coro for _, coro, _ in items), return_exceptions=True)
    salida = []
    fallidos = []
    for (nombre, _, default), resultado in zip(items, resultados):
        if isinstance(resultado, Exception):
            logger.error(f"para_hoy: '{nombre}' falló, uso default {default!r}: {resultado}", exc_info=resultado)
            salida.append(default)
            fallidos.append(nombre)
        else:
            salida.append(resultado)
    return salida, fallidos


async def _leer_vencimientos_para_hoy_postgres(user_id: str, hoy: date) -> list[dict]:
    store = ResumenStore(DATABASE_URL)
    try:
        return await store.alertas_tarjetas(user_id, hoy)
    finally:
        await store.close()


async def _leer_movimientos_pendientes_postgres(user_id: str) -> list[dict]:
    """Onboarding Fase 1, lote 2, tajadas A1/A2 (9-sep-26): salta la fachada
    SheetsService -- DetectedMovementsStore ya se instancia solo con
    DATABASE_URL, sin depender de ningún spreadsheet_id. Reusada por
    para_hoy (A1) y /api/movimientos-pendientes (A2)."""
    store = DetectedMovementsStore(DATABASE_URL)
    try:
        pendientes = await store.pendientes(user_id)
    finally:
        await store.close()
    await sugerir_vinculo_fijo(user_id, pendientes)
    return pendientes


async def _leer_movimientos_historial_postgres(user_id: str, limite: int = 100) -> list[dict]:
    """Onboarding Fase 1, lote 2, tajada A2 (9-sep-26) -- ver
    _leer_movimientos_pendientes_postgres."""
    store = DetectedMovementsStore(DATABASE_URL)
    try:
        return await store.historial(user_id, limite=limite)
    finally:
        await store.close()


async def _leer_movimientos_sin_ledger_postgres(user_id: str) -> list[dict]:
    """Onboarding Fase 1, lote 2, tajada A2 (9-sep-26) -- ver
    _leer_movimientos_pendientes_postgres."""
    store = DetectedMovementsStore(DATABASE_URL)
    try:
        return await store.cargado_sin_ledger(user_id)
    finally:
        await store.close()


async def _leer_movimiento_postgres(user_id: str, id_mov: str) -> Optional[dict]:
    store = DetectedMovementsStore(DATABASE_URL)
    try:
        return await store.leer(user_id, str(id_mov))
    finally:
        await store.close()


async def _actualizar_estado_movimiento_postgres(
    user_id: str, id_mov: str, nuevo_estado: str,
    ledger_pendiente: Optional[dict] = None,
) -> bool:
    store = DetectedMovementsStore(DATABASE_URL)
    try:
        return await store.actualizar_estado(
            user_id, str(id_mov), nuevo_estado, ledger_pendiente)
    finally:
        await store.close()


def _source_movimiento(hoja_staging, tarjeta_pdf) -> str:
    return (
        "mails_bna" if hoja_staging == "MAILS_BNA" else
        "mails_santander" if hoja_staging == "MAILS_SANTANDER" else
        "gastos_tc" if tarjeta_pdf else "gastos_bot"
    )


async def _preparar_reconciliacion_mail_pdf(
    user_id: str, id_mov: str, mov: dict, source: str = "",
) -> Optional[dict]:
    """Valida y migra el ledger del mail antes de aceptar su fallback PDF.

    La FK vive en detected_movements.reconciliation_transaction_id
    (migracion 0065, aplicada en produccion el 15-oct-26). Si no hay correlacion, el movimiento sigue
    el flujo normal. La migracion de ledger es idempotente y debe confirmarse
    antes de crear/reutilizar la transaccion personal del PDF.
    """
    transaction_id = mov.get("reconciliation_transaction_id")
    if not transaction_id:
        return None

    from services.personal_data_db import PersonalDataStore
    from services.shared_ledger_db import (
        SharedLedgerStore, source_ref_ledger_para_transaccion,
    )

    personal_store = PersonalDataStore(DATABASE_URL)
    ledger_store = SharedLedgerStore(DATABASE_URL)
    try:
        origen = await personal_store.obtener_transaccion(user_id, transaction_id)
        if not origen:
            raise HTTPException(
                status_code=409,
                detail="La transaccion de mail vinculada ya no existe; avisale a Martin.",
            )
        if origen.get("deleted_at"):
            # Reintento tras una falla DESPUÉS de archivar el mail (ej.
            # push_cambio, auditoría 15-nov-26): si la transacción de ESTE
            # movimiento ya está activa, la conciliación fue nuestra y se
            # sigue (todo lo demás es idempotente). Si no, el mail se archivó
            # por otro lado y no se puede asumir nada.
            ya_es_nuestra = bool(source) and id_mov in await personal_store.external_refs_transacciones_existentes(
                user_id, source, [id_mov])
            if not ya_es_nuestra:
                raise HTTPException(
                    status_code=409,
                    detail="La transaccion de mail vinculada ya fue conciliada; recarga la pantalla.",
                )
            origen = {**origen, "_ya_archivada": True}
        if origen.get("shared_with_user_id"):
            # shared_with_user_id llega como uuid.UUID (columna uuid de
            # Postgres via psycopg), no str -- group_y_personas hace
            # .strip() asumiendo str (bug real en produccion, 26-oct-26:
            # AttributeError al aceptar un PDF con reconciliacion mail->PDF
            # de un gasto compartido).
            group_id, _, _ = await ledger_store.group_y_personas(
                user_id, str(origen["shared_with_user_id"]))
            if not group_id:
                raise HTTPException(
                    status_code=409,
                    detail="No pude resolver el grupo del gasto compartido vinculado.",
                )
            destino_aceptado = source_ref_ledger_para_transaccion(
                f"detected:{id_mov}")
            migrada = await ledger_store.migrar_source_ref(
                group_id,
                source_ref_ledger_para_transaccion(origen["source_ref"]),
                destino_aceptado,
                user_id,
            )
            if not migrada:
                # La Fase 5 migra mail -> pdf ANTES del write personal. Si
                # ese write fue lo que fallo, el ledger ya quedo en esta
                # identidad intermedia y el fallback debe continuar desde ahi.
                migrada = await ledger_store.migrar_source_ref(
                    group_id,
                    source_ref_ledger_para_transaccion(f"pdf:{id_mov}"),
                    destino_aceptado,
                    user_id,
                )
            if not migrada:
                raise HTTPException(
                    status_code=409,
                    detail="No pude confirmar la migracion de la deuda vinculada; proba de nuevo.",
                )
        return origen
    finally:
        await personal_store.close()
        await ledger_store.close()


async def _archivar_transaccion_mail_reconciliada(
    user_id: str, transaction_id: str, reemplazada_por: Optional[str] = None,
) -> None:
    from services.personal_data_db import PersonalDataStore

    store = PersonalDataStore(DATABASE_URL)
    try:
        if not await store.marcar_papelera_transaccion_por_id(
                user_id, transaction_id, reemplazada_por=reemplazada_por):
            raise RuntimeError(
                "La transaccion PDF se guardo, pero no pude archivar la transaccion de mail vinculada.")
    finally:
        await store.close()


async def _solicitudes_conexion_pendientes(user_id: str) -> list[dict]:
    """Solicitudes de conexión/fusión recibidas y todavía sin responder: quien
    las recibe solo las veía entrando a Ajustes (auditoría UX 29-sep-26)."""
    conexiones = await _ledger_svc().listar_conexiones(user_id)
    return [
        {"id": c["id"], "actor_name": c["actor_name"], "placeholder_name": c["placeholder_name"]}
        for c in conexiones if c["rol"] == "recibido" and c["status"] == "pending"
    ]


async def _recurrencias_bloqueadas(user_id: str) -> list[dict]:
    """Series que el materializador no puede avanzar por un período cerrado."""
    return await _ledger_svc().listar_recurrencias_bloqueadas(user_id)


@app.get("/api/para-hoy")
async def para_hoy(_auth: Optional[str] = Depends(require_auth)):
    """Bandeja operativa. Detalles independientes se leen en paralelo.

    No incluye CUOTAS: su finalización ya se presenta en el resumen de tarjeta
    y no representa una acción urgente (decisión de producto, ago-26).

    Onboarding Fase 1, lote 2, tajada A1 (9-sep-26): ya no depende de
    Depends(servicios) -- ese dependency exige que el usuario figure en
    USUARIOS_WEBAPP (_config_de, 409 si no), justo lo que este endpoint
    tiene que dejar de exigir. Las 3 lecturas que antes pasaban por
    svc.sheets ya eran fachadas 100% Postgres (ver
    services/detected_movements_db.py, services/oauth_connections.py) --
    acá se llaman directo."""
    # Tolerante como el resto de la bandeja (síntesis de auditorías 3-nov-26):
    # si falla, Hoy sigue con el mes calendario y lo declara degradado en vez
    # de responder 500 con la pestaña vacía.
    degradadas_previas = []
    try:
        mes_financiero = await _mes_mas_reciente_postgres(_auth)
    except Exception:
        logger.error("para_hoy: 'mes_activo' falló, uso el mes calendario", exc_info=True)
        mes_financiero = None
        degradadas_previas.append("mes_activo")
    actor_email = _actor_email_personal(_auth)
    # Mismo mes que Mis Pagos (31-oct-26, bug real reportado por Martin):
    # Hoy pedía cargar celular/internet en el mes calendario (oct-26) pero
    # el botón "Cargar" abre Mis Pagos en el mes activo de RESUMEN (nov-26,
    # ya con el PDF de nov subido) -- se cargaban ahí y el aviso no se iba.
    # Calendario solo como fallback de usuario sin ningún resumen.
    mes_hoy = (mes_financiero or mes_actual()).lower()
    user_id = _user_id_cargas_manuales(_auth)

    # Todo concepto self-service activo del usuario cuenta acá (pedido de
    # Martin, 3-sep-26: "estaría bueno sumarlo a Hoy si está pendiente") --
    # si lo agregó desde /api/cargas/conceptos, lo quiere seguir cada mes.
    # A diferencia de antes (lista fija de 4), esto ya no distingue
    # "siempre corresponde" de "ocasional": todo lo que el usuario dio de
    # alta es, por definición, algo que quiere trackear mensualmente.
    async def _cargas_manuales_pendientes() -> list[str]:
        conceptos_a_chequear = [
            fila["concept"] for fila in await _conceptos_carga_manual_activos(user_id)
        ]
        if not conceptos_a_chequear:
            return []
        estados_carga = await _estados_cargas_manuales_postgres(
            user_id, conceptos_a_chequear, mes_hoy)
        return [c for c in conceptos_a_chequear if estados_carga[c]["pendiente"]]

    # Perfilado 9-sep-26: estas 5 lecturas tolerantes y la cadena de cargas
    # manuales no dependen entre sí -- antes se leían en 3 tandas de red
    # secuenciales (dos _gather_tolerante + la cadena de cargas), cada una
    # pagando la latencia cross-region (Cloud Run us-central1 <-> Supabase
    # sa-east-1) por separado. Fusionadas en una sola espera concurrente,
    # era el grueso de los 8-10s reales de este endpoint.
    # Las cargas manuales van dentro de _gather_tolerante (síntesis de
    # auditorías 3-nov-26): antes eran una rama aparte del gather y una
    # excepción ahí tumbaba toda la pestaña Hoy.
    (vencimientos_f, mis_pagos_vencidos, movimientos, conexiones, rotas, solicitudes_conexion,
     recurrencias_bloqueadas, cargas_manuales_pendientes), secciones_degradadas = await _gather_tolerante(
            ("vencimientos", _leer_vencimientos_para_hoy_postgres(
                _user_id_postgres(_auth), datetime.now().date()), []),
            # mes_hoy, no mes_financiero (3-nov-26): un usuario sin ningún
            # resumen tiene mes_financiero=None y Mis Pagos quedaba siempre
            # "degradado" por un ValueError de _periodo_fecha(None).
            ("mis_pagos", mis_pagos.alertas_para_hoy_postgres(
                DATABASE_URL, _user_id_postgres(_auth), mes_hoy,
                datetime.now().date()), []),
            ("movimientos", _leer_movimientos_pendientes_postgres(_user_id_postgres(_auth)), []),
            ("conexiones", estado_conexiones(actor_email), {}),
            ("conexiones_rotas", conexiones_rotas(actor_email), []),
            ("solicitudes_conexion", _solicitudes_conexion_pendientes(
                _user_id_postgres(_auth)), []),
            ("recurrencias_bloqueadas", _recurrencias_bloqueadas(
                _user_id_postgres(_auth)), []),
            ("cargas_manuales", _cargas_manuales_pendientes(), []),
    )
    secciones_degradadas = degradadas_previas + secciones_degradadas
    conexiones_estado = {"mp": bool(conexiones.get("mp")), "gmail": bool(conexiones.get("gmail"))}
    # Cuenta como UN solo ítem del total (no uno por concepto) -- no saber
    # todavía el monto de un concepto no es una urgencia, es la norma (la
    # proyección sigue estimando por inflación mientras tanto).
    #
    # Corregido (1-sep-26, pedido explícito de Martin, revierte la decisión
    # de ago-26 de sacar "conexiones" de acá): una conexión ROTA (no
    # "nunca conectada" -- ver conexiones_rotas, que solo lista
    # reauth_required) SÍ es urgente y SÍ cuenta acá -- significa que dejamos
    # de leer gastos reales de esa fuente sin que el usuario lo sepa, peor
    # que cualquier pendiente financiero del día. "Nunca conectaste Gmail/MP"
    # sigue sin ser urgente (no está en conexiones_rotas), eso se resuelve
    # desde Ajustes cuando el usuario quiera.
    total = (len(vencimientos_f) + len(mis_pagos_vencidos) + len(movimientos)
             + len(cargas_manuales_pendientes) + len(rotas) + len(solicitudes_conexion)
             + len(recurrencias_bloqueadas))
    return {
        "total": total,
        "vencimientos": vencimientos_f,
        "mis_pagos_vencidos": mis_pagos_vencidos,
        "movimientos": movimientos,
        "conexiones": conexiones_estado,
        "conexiones_rotas": rotas,
        "solicitudes_conexion": solicitudes_conexion,
        "recurrencias_bloqueadas": recurrencias_bloqueadas,
        "cargas_manuales_pendientes": cargas_manuales_pendientes,
        "cargas_manuales_mes": mes_hoy,
        "secciones_degradadas": secciones_degradadas,
    }


@app.get("/api/mes-sugerido")
async def mes_sugerido(tarjeta: str, _auth: Optional[str] = Depends(require_auth)):
    """Mes de imputación sugerido según el cierre real de la tarjeta (columna
    fecha_cierre de VENCIMIENTOS) -- mismo cálculo que usa MAILS_BNA, para
    que la carga manual de un gasto con tarjeta no dependa de que el usuario
    adivine el mes a mano."""
    from types import SimpleNamespace
    identidad = SimpleNamespace(
        _database_url=DATABASE_URL, _detected_movements_user_id=_user_id_postgres(_auth))
    mes = await mes_imputado_bna(identidad, tarjeta, date.today())
    return {"mes": mes}


def _clave_mes_movimiento(mes: Optional[str]) -> tuple[int, int]:
    """Orden cronologico para etiquetas mmm-aa, sin depender del locale."""
    if not mes:
        return (0, 0)
    match = re.fullmatch(r"([a-z]{3})-(\d{2})", mes.strip().lower())
    if not match or match.group(1) not in _MESES:
        return (0, 0)
    return (2000 + int(match.group(2)), _MESES.index(match.group(1)) + 1)


@app.get("/api/movimientos/buscar")
async def buscar_movimientos(
    texto: str = "", mes: Optional[str] = None, fuente: str = "todas", categoria: str = "",
    _auth: Optional[str] = Depends(require_auth),
):
    texto = texto.strip()
    categoria = categoria.strip()
    fuente = fuente.strip().lower()
    if not texto and not mes and not categoria:
        raise HTTPException(status_code=422, detail="Indicá un texto, un mes o una categoría para buscar.")
    if texto and len(texto) < 2:
        raise HTTPException(status_code=422, detail="La búsqueda debe tener al menos 2 caracteres.")
    if mes:
        mes = _validar_mes_carga_manual(mes)
    if fuente not in {"todas", "bot", "tc", "bna"}:
        raise HTTPException(status_code=422, detail="Fuente inválida.")
    sources = {
        "bot": ["gastos_bot", "sheets_gastos_bot"],
        "tc": ["gastos_tc", "sheets_gastos_tc"],
        "bna": ["mails_bna"],
        "todas": ["gastos_bot", "sheets_gastos_bot", "gastos_tc", "sheets_gastos_tc",
                  "mails_bna", "mails_santander"],
    }[fuente]
    from services.personal_data_db import PersonalDataStore
    store = PersonalDataStore(DATABASE_URL)
    try:
        user_id = _user_id_postgres(_auth)
        categorias_propias = set(await store.listar_categorias(user_id))
        periodo = (date(1899, 12, 30) + timedelta(days=_mes_a_serial(mes))) if mes else None
        filas = await store.listar_transacciones(
            user_id, sources=sources, occurred_on=periodo)
    finally:
        await store.close()
    meses_con_tc = {
        _periodo_etiqueta(f["occurred_on"]) for f in filas
        if f["source"] in {"gastos_tc", "sheets_gastos_tc"}
        and str(f.get("category") or "") in categorias_propias
    }
    resultados = []
    texto_norm = texto.lower()
    # drill-down de categoría (DashboardCategorias.jsx::irAMovimientos, bug
    # real 26-oct-26): a diferencia de `texto`, que busca por substring
    # también en la descripción, acá se pide EXACTO -- clickear "Hogar" no
    # debe traer "Hogar y Jardín" ni un gasto cuya descripción contenga
    # "hogar" de pura casualidad, solo lo efectivamente categorizado así.
    categoria_norm = categoria.lower()
    for fila in filas:
        source = str(fila["source"])
        mes_fila = _periodo_etiqueta(fila["occurred_on"])
        categoria_fila = str(fila.get("category") or "")
        if fuente == "todas" and source in {"gastos_tc", "sheets_gastos_tc"} and categoria_fila not in categorias_propias:
            continue
        if fuente == "todas" and source in {"mails_bna", "mails_santander"} and mes_fila in meses_con_tc:
            continue
        if categoria_norm and categoria_fila.lower() != categoria_norm:
            continue
        descripcion = str(fila["description"])
        if texto_norm and texto_norm not in descripcion.lower() and texto_norm not in categoria_fila.lower():
            continue
        hoja, banco = (
            ("MAILS_BNA", "BNA") if source == "mails_bna" else
            ("MAILS_SANTANDER", "Santander") if source == "mails_santander" else
            (HOJA_GASTOS_TC, None) if source in {"gastos_tc", "sheets_gastos_tc"} else
            (HOJA_GASTOS_APP, None)
        )
        resultados.append(GastoFila(
            fila=str(fila["id"]), hoja=hoja, mes=mes_fila, banco=banco,
            medio=fila.get("card_etiqueta") or fila.get("network"),
            timestamp=(fila["created_at"].isoformat() if fila.get("created_at") else None),
            descripcion=descripcion, monto=_monto_con_signo(fila), categoria=categoria_fila,
            compartido_tipo={"amount": "$", "percentage": "%"}.get(fila.get("shared_type")),
            compartido_valor=(float(fila["shared_value"]) if fila.get("shared_value") is not None else None),
            compartido_con=(str(fila["shared_with_user_id"]) if fila.get("shared_with_user_id") else None),
            fecha=_fecha_fila(fila), en_cuotas=bool(fila.get("es_compra_cuotas") or fila.get("tiene_plan_cuotas")),
        ).model_dump())
    resultados.sort(key=lambda f: (_clave_mes_movimiento(f.get("mes")), f.get("timestamp") or ""), reverse=True)
    return {
        "resultados": resultados[:200], "cantidad": len(resultados),
        "total": sum(float(f["monto"]) for f in resultados),
        "truncado": len(resultados) > 200,
    }


@app.get("/api/movimientos-pendientes")
async def movimientos_pendientes(_auth: Optional[str] = Depends(require_auth)):
    """Pestaña 'Registros' (jul-30, Fase C) -- equivalente en la webapp de
    los botones Cargar/Ignorar del bot por Telegram: movimientos detectados
    (hoy, MP vía services/mp_watcher_webapp.py) que siguen en PENDIENTE en
    MOVIMIENTOS DETECTADOS.

    Onboarding Fase 1, lote 2, tajada A2 (9-sep-26): ya no depende de
    Depends(servicios)/USUARIOS_WEBAPP -- ver
    _leer_movimientos_pendientes_postgres."""
    return await _leer_movimientos_pendientes_postgres(_user_id_postgres(_auth))


@app.get("/api/movimientos-historial")
async def movimientos_historial(_auth: Optional[str] = Depends(require_auth)):
    """Últimos movimientos detectados con CUALQUIER estado (ago-14, pedido
    de Martin: "habría que crear un lugar en la webapp donde se pueda ver
    y editar cada decisión" -- aceptar o rechazar un movimiento lo hacía
    desaparecer de la app para siempre, sin ningún rastro editable salvo
    abrir el Sheet real). Solo lectura -- POST /api/movimientos-pendientes/
    {id}/reabrir es la acción para revertir una decisión.

    Onboarding Fase 1, lote 2, tajada A2 (9-sep-26): ya no depende de
    Depends(servicios)/USUARIOS_WEBAPP -- ver
    _leer_movimientos_historial_postgres."""
    user_id = _user_id_postgres(_auth)
    historial = await _leer_movimientos_historial_postgres(user_id)
    if any(m.get("vinculo") for m in historial):
        # El label es editable: se resuelve al leer, el slug es la identidad.
        try:
            labels = {c["concept"]: c["label"] for c in await _conceptos_carga_manual_activos(user_id)}
        except Exception:
            logger.exception("No pude leer los conceptos para el historial; muestro el slug")
            labels = {}
        for m in historial:
            if m.get("vinculo"):
                m["vinculo"]["label"] = labels.get(m["vinculo"]["concepto"], m["vinculo"]["concepto"])
    return historial


@app.get("/api/movimientos-pendientes-ledger")
async def movimientos_pendientes_ledger(_auth: Optional[str] = Depends(require_auth)):
    """Altas personales ya confirmadas cuyo paso compartido sigue pendiente.

    Onboarding Fase 1, lote 2, tajada A2 (9-sep-26): ya no depende de
    Depends(servicios)/USUARIOS_WEBAPP -- ver
    _leer_movimientos_sin_ledger_postgres."""
    return await _leer_movimientos_sin_ledger_postgres(_user_id_postgres(_auth))


async def _user_id_opcional(request: Request) -> Optional[str]:
    """A diferencia de require_ledger_user_id (require_user_id en
    shared_ledger_pg.py), NUNCA levanta -- para endpoints donde Postgres es
    UNA PARTE opcional del flujo (ej. aceptar_movimiento solo lo necesita
    si body.compartido_con viene armado), no toda la funcionalidad."""
    return request.session.get("user_id")


def _resolver_destino_movimiento(medio_pago: str, es_transferencia: bool,
                                  descripcion: str) -> tuple[Optional[str], Optional[str], str]:
    """Extraída de aceptar_movimiento (H4, 8-sep-26), segunda etapa: decide
    a qué hoja de Sheets/tipo de transacción va este movimiento (mail de
    banco vs. import de PDF vs. GASTOS BOT genérico) y limpia sufijos de
    `descripcion` para el caso PDF. Devuelve (hoja_staging, tarjeta_pdf,
    descripcion) -- los tres valores que el resto de la función necesita
    para rutear la escritura a Postgres/Sheets y armar el undo.

    Routea por banco, no por un solo booleano BNA/no-BNA (ago-18) -- así
    Santander (o cualquier banco nuevo que sume su propia hoja de staging
    a futuro) sigue el mismo camino que BNA en vez de caer siempre a
    GASTOS BOT y perder tarjeta/últimos4/cuotas (bug real, ver
    Skills/webapp-frontend y services/gmail_watcher_webapp.py).

    Bug real (21-ago-26, reportado por Martin): la condición comparaba
    `mov["tipo"]` contra el string literal "gasto" -- pero un consumo de
    tarjeta detectado por BNA/Santander nunca tiene tipo="gasto", tiene
    tipo="VISA"/"MASTER"/"AMEX" (el nombre de la tarjeta, ver
    gmail_watcher.py::_notificar_consumo y gmail_watcher_webapp.py). Esa
    comparación nunca daba verdadero para NINGÚN consumo real de banco,
    así que TODO consumo aceptado desde Registros (webapp) caía siempre
    a GASTOS BOT en vez de a MAILS_BNA/MAILS_SANTANDER -- invisible para
    RESUMEN_PROYECTADO y sin card_id (confirmado real contra
    MOVIMIENTOS DETECTADOS: filas con fuente="BNA" y tipo="VISA"/"MASTER"
    ya CARGADAS, ninguna en MAILS_BNA). El criterio correcto es "no es
    una transferencia" (`es_transferencia`) -- deja pasar VISA/MASTER/AMEX
    igual que antes dejaba pasar "gasto", y sigue excluyendo
    transferencias tal como ya hacía."""
    # OJO (14-sep-26, auditoría cruzada -- revertido tras romper
    # test_aceptar_consumo_del_pdf_va_a_gastos_tc): "BNA_VISA"/
    # "BNA_MASTERCARD" NO deben matchear acá a propósito -- son fuentes
    # de reconciliación de PDF (Fase 1, 23-ago-26) que tienen que caer al
    # branch de tarjeta_pdf/GASTOS TC más abajo, no a MAILS_BNA. Un
    # fallback por prefijo las capturaría mal. HOJA_STAGING_POR_BANCO solo
    # cubre bancos con hoja de staging propia por detección de MAIL
    # (BNA/SANTANDER); agregar uno nuevo es una entrada más acá, no un
    # cambio de este lookup.
    hoja_staging = (
        HOJA_STAGING_POR_BANCO.get(medio_pago.strip().upper())
        if not es_transferencia else None
    )
    # Fase 1 (23-ago-26, ver FUENTES_PDF_TARJETA): un consumo detectado por
    # el import de PDF (services/pdf_estado_cuenta.py) va a GASTOS TC, no a
    # GASTOS BOT -- así CATEGORÍAS/pagos.py (que leen de GASTOS TC/CARGAS
    # MANUALES, no de GASTOS BOT) reflejan el cierre real de la tarjeta en
    # vez de quedar desactualizados. `descripcion` pierde el sufijo
    # "[Categoría]" que le agrega _detalle_consumo del importador
    # (services/pdf_estado_cuenta.py) -- GASTOS TC ya tiene su propia
    # columna F de categoría, y de paso evita que el diccionario aprenda
    # "edenordigital [servicios casa]" como si fuera una palabra.
    tarjeta_pdf = FUENTES_PDF_TARJETA.get(medio_pago.strip().upper()) if not es_transferencia else None
    if tarjeta_pdf:
        descripcion = re.sub(r"\s*\[[^\]]*\]\s*$", "", descripcion).strip()
        # _detalle_consumo (services/pdf_estado_cuenta.py) le agrega "(N/M)"
        # a un consumo en cuotas para mostrarlo en Registros -- pero la
        # convención histórica de GASTOS TC/CUOTAS es "/M" (total de cuotas
        # nomás, sin la posición actual, ej. "MEGATONE /24") -- CUOTAS!C
        # busca por XLOOKUP contra esta misma columna (ver "cuota nueva",
        # services/pdf_estado_cuenta.py::_agregar_cuotas_nuevas), así que
        # dejarlo en "(N/M)" rompía ese cruce para cualquier plan cargado
        # por acá. Bug real, 24-ago-26.
        descripcion = re.sub(r"\s*\(\d+/(\d+)\)\s*$", r" /\1", descripcion)
    return hoja_staging, tarjeta_pdf, descripcion


def _validar_y_normalizar_aceptar(
    mov: dict, body: MovimientoAceptar,
) -> tuple[float, str, bool, str, str, float, str]:
    """Extraída de aceptar_movimiento (H4, 8-sep-26), primera etapa: valida
    y normaliza el body contra el movimiento ya leído, sin ninguna
    escritura externa (a diferencia del alta de categoría propia, que
    sigue en el llamador -- Codex, revisión previa a este refactor,
    recomendó NO fusionarlas porque esa sí escribe, mientras que esto es
    pura preparación; el alta pasó a ser una única escritura a Postgres el
    8-sep-26, B3, desligar Sheets). Devuelve (monto, descripcion,
    es_transferencia, medio_pago, compartido_tipo, compartido_valor,
    compartido_con_final). Puede levantar HTTPException 422 (categoría/
    descripción vacía, recurrencia inválida) o ValueError vía
    _compartido_final (-> 422 por el handler global). MUTA
    `body.categoria` (le hace `.strip()` y se lo reasigna) -- el llamador
    y las etapas siguientes leen `body.categoria` ya normalizado."""
    # A diferencia de /api/gastos (categoria elegida de un desplegable fijo),
    # Registros.jsx ofrece acá "+ Otra categoría..." (Fase D) para que un
    # usuario arme las suyas propias -- NO validar contra el catálogo
    # existente acá, o una categoría genuinamente nueva nunca llegaría a la
    # línea del llamador que la persiste como propia (bug real, existía
    # desde que se agregó Fase D: la categoría nueva quedaba atrapada en un
    # 422 antes de tener la chance de darse de alta).
    categoria = (body.categoria or "").strip()
    if not categoria:
        raise HTTPException(status_code=422, detail="La categoría no puede estar vacía.")
    body.categoria = categoria

    monto = _limpiar_numero(str(mov["monto"]))
    # Convención del proyecto (heredada del viejo handlers/mp_callbacks.py): una
    # transferencia RECIBIDA resta del gasto (negativo) -- este endpoint
    # nunca aplicaba el signo, así que aceptar una transferencia recibida
    # (tipo "recibida" o "transferencia_recibida", según el watcher que la
    # haya detectado) quedaba cargada como gasto positivo (bug real, ago-10).
    if mov["tipo"].endswith("recibida"):
        monto = -abs(monto)
    descripcion = mov["detalle"]
    # ago-17: mp_watcher/gmail_watcher_webapp guardan tipo "recibida"/"enviada"
    # a secas (sin el prefijo "transferencia_") -- un "transferencia" in tipo
    # nunca matcheaba esos movimientos, así que la descripción editada desde
    # Registros se ignoraba en silencio para toda transferencia detectada por
    # esos dos watchers (mismo criterio endswith que el signo, arriba).
    es_transferencia = mov["tipo"].strip().lower().endswith(("recibida", "enviada"))
    if es_transferencia and body.descripcion is not None:
        descripcion = body.descripcion.strip()
        if not descripcion:
            raise HTTPException(status_code=422, detail="La descripción no puede estar vacía.")
    medio_pago = mov["fuente"]
    compartido_tipo, compartido_valor, compartido_con_final = _compartido_final(
        bool(body.compartido_con), body.compartido_con, body.compartido_tipo,
        (50 if body.compartido_con and "compartido_tipo" not in body.model_fields_set
         and "compartido_valor" not in body.model_fields_set else body.compartido_valor),
        abs(monto))
    if body.recurrencia_tipo not in {"unico", "fija", "mensual"}:
        raise HTTPException(status_code=422, detail="La recurrencia debe ser unico, fija o mensual.")
    if body.recurrencia_tipo != "unico" and not body.compartido_con:
        raise HTTPException(status_code=422, detail="La recurrencia solo se puede usar en gastos compartidos.")
    if body.recurrencia_tipo == "fija" and body.recurrencia_cantidad is None:
        raise HTTPException(status_code=422, detail="Indicá la cantidad de cuotas de la recurrencia fija.")
    return monto, descripcion, es_transferencia, medio_pago, compartido_tipo, compartido_valor, compartido_con_final


async def _upsert_transaccion_movimiento(
    *, id_mov: str, mov: dict, mes: str, categoria: str, medio_pago: str, es_transferencia: bool,
    hoja_staging: Optional[str], tarjeta_pdf: Optional[str], descripcion: str, monto: float,
    compartido_tipo: str, compartido_valor: float, compartido_con_final: str,
    actor_email: Optional[str], es_compra_cuotas: bool,
    cuota_actual: Optional[int], cuotas_total: Optional[int],
    adoptar_transaction_id: Optional[str] = None,
) -> ResultadoUpsertTransaccion:
    """Extraída de aceptar_movimiento (H4, 8-sep-26), tercera etapa: la
    única escritura que de verdad confirma el gasto -- todo lo que sigue
    en aceptar_movimiento (undo, ledger, estado) depende de que esto ya
    haya confirmado. Devuelve transaction_id + si la fila se insertó de
    cero (A2, 8-sep-26, desligar Sheets: reemplaza la señal que antes
    daba el espejo a Sheets -- ver ResultadoUpsertTransaccion).

    Corte Postgres-first: id_mov es la identidad estable del productor.

    es_compra_cuotas/cuota_actual/cuotas_total (9-sep-26, decisión
    explícita de cuotas al aceptar -- ver MovimientoAceptar): la ÚNICA
    autoridad es la decisión confirmada por quien acepta, nunca
    mov["cuotas"]/mov["cuota_actual"] (sugerencia del parser, ya
    validada/normalizada por Pydantic antes de llegar acá). Se usa
    reemplazar_plan_cuotas (no upsert_plan_cuotas) porque un reintento
    puede traer una decisión DISTINTA a la de un intento anterior que
    dejó la transacción confirmada pero el plan sin crear (ver riesgo
    abajo) -- un simple upsert por-cuota no borraría cuotas sobrantes de
    ese intento previo.

    es_compra_cuotas también se persiste en transactions.es_compra_cuotas
    (10-sep-26, migración 0053, pedido de Martin: "el No debería servir
    de algo"): antes la decisión "No" no quedaba en ningún lado más que la
    AUSENCIA de un plan, indistinguible de "nunca se preguntó" -- cuando el
    PDF real llegaba después (Fase 5, _resolver_contra_mails_bna) no tenía
    forma de saber que un humano ya dijo que esto NO es una cuota, y podía
    pisar esa decisión. Ver ese archivo para cómo se respeta ahora.

    Corregido (16-sep-26, auditoría cruzada): el riesgo de que
    reemplazar_plan_cuotas fallara DESPUÉS de que upsert_transaccion ya
    hubiera confirmado -- dejando la transacción en Postgres sin su plan
    de cuotas, sin undo ni movimiento marcado resuelto -- ya no existe:
    reemplazo_plan_cuotas se pasa como parte del mismo
    upsert_transaccion_con_resultado, atómico con el upsert (ver abajo)."""
    from services.personal_data_db import PersonalDataStore
    store_personal = PersonalDataStore(DATABASE_URL)
    try:
        user_id_personal = _user_id_postgres(actor_email)
        card_alias = (
            "MP" if medio_pago.strip().upper() == "MP" and not es_transferencia else
            # tarjeta_pdf antes de mov["tipo"] (13-oct-26, hallazgo de
            # auditoría): un consumo de PDF que no matcheó contra mail nunca
            # trae mov["tarjeta"] (pdf_estado_cuenta.py no lo pasa) y
            # mov["tipo"] es siempre el literal "gasto"/"transferencia ..."
            # (nunca el nombre de tarjeta -- eso era tipo="VISA"/"MASTER" solo
            # en gmail_watcher.py::_notificar_consumo, borrado el 1-sep-26).
            # Con el orden viejo, "gasto" (truthy) tapaba a tarjeta_pdf, que
            # sí tenía el valor correcto -- la fila quedaba sin card_id.
            (mov.get("tarjeta") or tarjeta_pdf or mov.get("tipo") or "").strip()
            if hoja_staging or tarjeta_pdf else ""
        )
        # Sin traducción hardcodeada por red acá (14-sep-26, auditoría
        # cruzada): resolver_card_alias ya resuelve sinónimos comunes
        # (MASTER/MASTERCARD/MC, MERCADO PAGO/MERCADOPAGO/MP) vía
        # fincheck.card_aliases (migración 0055), y cualquier red nueva por
        # match directo de network -- agregar un alias nuevo acá exigía
        # tocar código cada vez que aparecía una grafía distinta.
        # En paralelo (19-nov-26, perfilado real de aceptar_movimiento): son
        # dos lecturas independientes y cada viaje a Supabase cuesta ~0,7 s.
        # El mail de Santander trae un label libre ("Santander Visa Crédito")
        # que ningún alias ni red matchea tal cual: 13 consumos de mail
        # quedaron sin card_id (21-sep a 14-oct-26, auditoría 3-dic-26).
        # Si el texto crudo no resuelve, se prueba con la red canónica que
        # contiene -- mismo criterio que el período (redes_de_tarjeta).
        async def _card_id():
            if not card_alias:
                return None
            for alias in dict.fromkeys([card_alias, *redes_de_tarjeta(card_alias)]):
                card = await store_personal.resolver_card_alias(
                    user_id_personal, alias, medio_pago.strip().upper())
                if card:
                    return card
            return None
        category_id, card_id = await asyncio.gather(
            store_personal.resolver_categoria(user_id_personal, categoria), _card_id())
        source = _source_movimiento(hoja_staging, tarjeta_pdf)
        payment_rail = (
            "credit_card" if hoja_staging or tarjeta_pdf or (
                medio_pago.strip().upper() == "MP" and not es_transferencia
            ) else
            "bank_transfer" if es_transferencia else None
        )
        periodo_cuota = date(1899, 12, 30) + timedelta(days=_mes_a_serial(mes))
        resultado = await store_personal.upsert_transaccion_con_resultado(
            user_id=user_id_personal, source=source, source_ref=f"detected:{id_mov}",
            external_ref=id_mov, revivir_papelera=True,
            # Unificación mail/PDF (11-dic-26): aceptar el consumo del
            # resumen que confirma un mail ya cargado adopta esa fila.
            adoptar_transaction_id=adoptar_transaction_id,
            occurred_on=date(1899, 12, 30) + timedelta(days=_mes_a_serial(mes)),
            description=descripcion, monto_con_signo=monto, category_id=category_id,
            shared_type={"$": "amount", "%": "percentage"}.get(compartido_tipo),
            # _compartido_final devuelve "" (no None) para "no compartido" --
            # mismo criterio que crear_gasto (webapp/backend/gastos.py): ""
            # no es un UUID válido para shared_with_user_id, Postgres lo
            # rechaza con InvalidTextRepresentation (bug real, 7-sep-26).
            shared_value=(compartido_valor if compartido_tipo in {"%", "$"} else None),
            shared_with_user_id=(compartido_con_final if compartido_tipo in {"%", "$"} else None),
            card_id=card_id, payment_rail=payment_rail, es_compra_cuotas=es_compra_cuotas,
            # Atómico con el upsert (16-sep-26, auditoría cruzada, bug real):
            # antes reemplazar_plan_cuotas() se llamaba aparte, DESPUÉS de
            # que este UPSERT ya confirmó -- si el plan fallaba, la
            # transacción quedaba guardada sin cuotas, sin undo, y un
            # reintento no la reparaba (insertado=False la segunda vez).
            reemplazo_plan_cuotas={
                "es_compra_cuotas": es_compra_cuotas, "installment_number": cuota_actual,
                "installment_count": cuotas_total, "amount": monto, "due_period": periodo_cuota,
            },
        )
    finally:
        await store_personal.close()
    return resultado


async def _periodo_compartido_de_movimiento(
    user_id: Optional[str], mov: dict,
) -> Optional[str]:
    """Mes de cierre del resumen para un consumo de tarjeta con fecha real
    (mails BNA/Santander traen la tarjeta); en cuotas/recurrente es el mes de
    la primera cuota (30-nov-26: antes arrancaba en el mes del resumen y
    Martin/Dani corrían la serie a mano). None = el ledger usa el mes de la
    fecha (único) o el mes elegido al aceptar (serie)."""
    if not user_id or not mov.get("tarjeta") or not mov.get("fecha_real"):
        return None
    from services.gmail_watcher import periodo_compartido_tarjeta
    from webapp.backend.shared_ledger_pg import _fecha as _fecha_ledger
    return await periodo_compartido_tarjeta(
        DATABASE_URL, user_id, mov["tarjeta"], _fecha_ledger(mov["fecha_real"]))


async def _compartir_movimiento_en_ledger(
    *, id_mov: str, mov: dict, body: MovimientoAceptar,
    descripcion: str, monto: float, compartido_tipo: str, compartido_valor: float,
    compartido_con_final: str, user_id_ledger: Optional[str], grupo: Optional[str],
) -> tuple[str, Optional[dict], Optional[str]]:
    """Extraída de aceptar_movimiento (H4, 8-sep-26), etapa más grande y de
    mayor riesgo: si `body.compartido_con` viene armado, crea la deuda
    compartida en el ledger (fincheck.shared_expenses) y registra su
    propia entrada de /deshacer. Devuelve (estado_movimiento,
    ledger_pendiente, advertencia_ledger) para que el llamador decida cómo
    persistir el estado del movimiento y combine la advertencia con la
    suya propia (docstring corregida 14-sep-26, revisión de Codex --
    describía 2 valores desde que se agregó el tercero).

    Fase 5 del ledger (jul-31, migrado a Postgres 25-ago-26): compartir
    desde Registros crea un gasto en fincheck.shared_expenses, mismo
    ledger que ya usa Gastos Compartidos -- el pagador es SIEMPRE quien
    acepta (ya no hace falta resolver "splitwise_persona" desde config,
    ver compartir_movimiento_pendiente).

    Consistencia GASTOS BOT / ledger (auditoría ago-26; handlers/
    bna_callbacks.py, el otro caller del sistema viejo, ya no existe como
    archivo -- éste es el único camino real): GASTOS BOT ya quedó escrito
    en el llamador -- si compartir_movimiento_pendiente falla acá, NO
    podemos simplemente marcar CARGADO como si nada (la deuda compartida
    desaparece en silencio) ni dejarlo PENDIENTE (eso repetiría
    innecesariamente toda la aceptación personal aunque hoy sus
    escritores sean idempotentes). estado_movimiento pasa a
    "CARGADO_SIN_LEDGER" -- bloquea un segundo aceptar_movimiento sin
    perder el rastro. No hay retry automático: se conserva el payload
    exacto en detected_movements.ledger_pending y la UI ofrece reintentar
    solamente este paso, con source_ref estable para no duplicar.

    Corregido (14-sep-26, decisión de Martin sobre el hallazgo de auditoría
    cruzada): antes el push_cambio de acá NO estaba envuelto en ningún
    try/except -- si el ledger se creaba bien pero este push_cambio
    fallaba, la excepción subía sin capturar y el llamador nunca llegaba a
    persistir estado_movimiento (el movimiento quedaba en PENDIENTE para
    siempre aunque GASTOS BOT y el ledger ya estuvieran escritos de
    verdad). Ahora un fallo acá se reporta como advertencia -- el
    movimiento igual se marca CARGADO, best-effort, sin reconciliación en
    background (mismo criterio que webapp/backend/gastos.py::crear_gasto).
    test_aceptar_compartido_falla_push_cambio_del_ledger_no_marca_cargado
    se actualizó para reflejar este comportamiento nuevo."""
    if not body.compartido_con:
        return "CARGADO", None, None

    from finance.ledger_periodos import periodo_a_fecha
    from webapp.backend.shared_ledger_pg import compartir_movimiento_pendiente, _fecha as _fecha_ledger
    # "Mes de carga" (body.mes) es el bucket de RESUMEN de tarjeta, no
    # cuándo se generó el gasto -- para gastos compartidos son cosas
    # distintas (ago-4, ver Skills/ledger-recurrencias: un consumo de
    # agosto que resume en septiembre es septiembre para GASTOS BOT,
    # pero agosto para la deuda entre personas). Si tenemos la fecha
    # real del consumo (mov["fecha_real"], guardada por los watchers de
    # Gmail/MP), el ledger usa ESA para un gasto único; si no la
    # tenemos (viejo, o un tipo de movimiento sin fecha propia como una
    # transferencia genérica), cae al primer día de body.mes. Una
    # recurrencia (fija/mensual) arranca en body.mes, nunca en fecha_real
    # -- salvo una serie de tarjeta, que desde el 30-nov-26 arranca en el
    # mes de cierre de su resumen (ver periodo_ledger abajo).
    fecha_ledger = (
        periodo_a_fecha(body.mes) if body.recurrencia_tipo != "unico"
        else _fecha_ledger(mov["fecha_real"]) if mov.get("fecha_real")
        else periodo_a_fecha(body.mes)
    )
    # Consumo de tarjeta (30-nov-26, pedido de Martin): el período es el mes
    # en que CIERRA su resumen -- mismo corte que Mis Finanzas. Lo comprado
    # después del cierre va al mes siguiente; occurred_on queda la fecha real.
    # Una serie en cuotas de tarjeta arranca en ese mismo mes (excepción a lo
    # de arriba: la primera cuota la cobra el resumen que contiene la compra).
    periodo_ledger = await _periodo_compartido_de_movimiento(user_id_ledger, mov)
    fallo_ledger = None
    mov_ledger = None
    ledger_pendiente = None
    try:
        if not user_id_ledger:
            raise RuntimeError("Sin sesión de Postgres (auth deshabilitado o sesión sin user_id).")
        mov_ledger = await compartir_movimiento_pendiente(
            user_id=user_id_ledger, compartido_con=body.compartido_con,
            descripcion=descripcion, categoria=body.categoria,
            monto_total=monto, valor_compartido=compartido_valor, fecha=fecha_ledger,
            recurrencia_tipo=body.recurrencia_tipo,
            cantidad=body.recurrencia_cantidad if body.recurrencia_tipo == "fija" else None,
            source_ref=f"movimiento:{id_mov}", periodo=periodo_ledger,
        )
    except Exception as e:
        fallo_ledger = e
        ledger_pendiente = {
            "compartido_con": compartido_con_final,
            "compartido_tipo": compartido_tipo,
            # Se persiste el importe ya resuelto en pesos. El retry no
            # vuelve a calcular porcentajes ni depende del body original.
            "compartido_valor": compartido_valor,
            "descripcion": descripcion,
            "categoria": body.categoria,
            "monto": monto,
            "fecha_ledger": fecha_ledger.isoformat(),
            "periodo_ledger": periodo_ledger,
            "recurrencia_tipo": body.recurrencia_tipo,
            "cantidad": body.recurrencia_cantidad if body.recurrencia_tipo == "fija" else None,
            "source_ref": f"movimiento:{id_mov}",
        }
        logger.error(f"No pude compartir {id_mov} con {body.compartido_con} en el ledger: {e}")

    estado_movimiento = "CARGADO"
    advertencia_ledger = None
    # mov_ledger["creado_ahora"] (ver shared_ledger_pg.py::
    # compartir_movimiento_pendiente), no solo "mov_ledger truthy": un
    # reintento idempotente (mismo source_ref) devuelve un dict válido
    # sin haber escrito nada nuevo -- sin este chequeo empujaría una
    # segunda entrada de /deshacer para un gasto que en realidad no se
    # volvió a crear.
    if mov_ledger and mov_ledger.get("creado_ahora"):
        try:
            await push_cambio(await _bot_data_fresco(user_id_ledger), {
                "tipo": "ledger_mov_pg", "id": mov_ledger["id"], "user_id": user_id_ledger,
                "recurrente": mov_ledger.get("recurrente", False),
                "primera_expense_id": mov_ledger.get("primera_expense_id"),
                "descripcion": descripcion, "monto": compartido_valor,
            }, grupo=grupo)
        except Exception as e:
            logger.error(
                f"No pude registrar el undo del ledger {mov_ledger['id']} ({id_mov}): {e}")
            # El undo del gasto (push_cambio de más arriba, sin try/except)
            # ya tuvo que haber tenido éxito para llegar hasta acá -- si
            # hubiera fallado, la request entera habría terminado en 500
            # antes de este punto. Solo el undo de la deuda compartida es
            # el que falta (revisión de Codex, 14-sep-26: el texto viejo
            # decía "no quedaron" en plural).
            advertencia_ledger = (
                "El gasto y la deuda compartida se guardaron, pero la deuda no quedó en /deshacer."
            )
    elif fallo_ledger is not None:
        estado_movimiento = "CARGADO_SIN_LEDGER"
    return estado_movimiento, ledger_pendiente, advertencia_ledger


async def _aprender_diccionario_movimiento(descripcion: str, categoria: str,
                                            actor_email: str) -> None:
    """Extraída de aceptar_movimiento (H4, 8-sep-26) -- primera etapa de la
    función, la más aislada: no lee ni muta ningún estado del resto de la
    función, solo depende de sus propios parámetros. Corre EN PARALELO con
    la marca de "resuelto" del movimiento (19-nov-26), después de cargar el
    gasto -- si esto falla, el gasto queda cargado y la request termina en
    error recién cuando la marca también terminó (contrato fijado por
    test_aceptar_falla_aprender_diccionario_ya_quedo_cargado; no cambiar
    sin decisión explícita).

    Fase D (jul-30): categorizar acá es la forma orgánica de armar el
    diccionario/categorías PROPIAS de cada usuario -- si la categoría
    elegida no pertenece al catálogo base universal, queda
    guardada para la próxima vez (agregar_categoria_propia es idempotente,
    no duplica). La palabra (descripción normalizada) se enseña/corrige en
    SU DICCIONARIO BOT para que el próximo movimiento parecido ya venga
    sugerido, con clave por descripción normalizada (los movimientos
    detectados no guardan la palabra_candidata de Claude)."""
    palabra = _norm(descripcion)
    if not palabra:
        return
    user_id = _user_id_postgres(actor_email)
    store = PersonalDataStore(DATABASE_URL)
    try:
        filas = await store.listar_reglas_categoria(user_id)
        diccionario_actual = {
            str(fila["pattern"]).strip().lower(): str(fila["category"]).strip()
            for fila in filas if str(fila.get("pattern") or "").strip()
        }
    finally:
        await store.close()
    # Contador de usos (times_used, el "Nx" de Diccionario): solo lo sumaba el
    # watcher viejo de MP y quedó congelado desde el 7-oct-26. Aceptar en
    # Registros es el paso común a MP, mails y PDF: si una regla del
    # Diccionario Bot matchea esta descripción con la categoría elegida, la
    # regla acertó y cuenta un uso. Best-effort: nunca debe tumbar la carga.
    try:
        from webapp.backend.servicios import claude
        match = claude._intentar_clasificacion_local(descripcion, diccionario_actual) or {}
        clave = match.get("palabra_clave")
        if clave in diccionario_actual and diccionario_actual[clave] == categoria:
            await sync_contadores_diccionario({clave: 1}, actor_email)
    except Exception:
        logger.exception("No pude sumar el uso de la regla del Diccionario para %r", palabra)
    if palabra not in diccionario_actual:
        await agregar_palabra_diccionario(palabra, categoria, actor_email)
    elif diccionario_actual[palabra] != categoria:
        await actualizar_categoria_diccionario(palabra, categoria, actor_email)


@app.post("/api/movimientos-pendientes/{id_mov}/aceptar")
async def aceptar_movimiento(id_mov: str, body: MovimientoAceptar,
                              _auth: Optional[str] = Depends(require_auth),
                              _user_id_sesion: Optional[str] = Depends(_user_id_opcional)):
    """Carga un movimiento detectado a GASTOS BOT -- monto/descripción
    salen del propio MOVIMIENTOS DETECTADOS (nunca del body, ver
    MovimientoAceptar), solo mes/categoría los elige quien acepta."""
    # Instrumentación por etapa (14-sep-26, Lote 4 -- solo medición, sin
    # reordenar ni paralelizar nada todavía): mediana observada ~6.6s en
    # producción, sin visibilidad de qué bloque la explica. `tiempos_ms`
    # se loguea una sola vez al final, no por etapa, para no ensuciar los
    # logs de cada aceptación -- ver logger.info de más abajo.
    tiempos_ms: dict[str, int] = {}
    _t0 = time.monotonic()

    def _marca(etapa: str) -> None:
        nonlocal _t0
        ahora = time.monotonic()
        tiempos_ms[etapa] = round((ahora - _t0) * 1000)
        _t0 = ahora

    user_id_personal = _user_id_postgres(_auth)
    mov = await _leer_movimiento_postgres(user_id_personal, id_mov)
    _marca("leer_movimiento")
    if not mov:
        raise HTTPException(status_code=404, detail=f"No encontré el movimiento '{id_mov}'.")
    if mov["estado"] != "PENDIENTE":
        raise HTTPException(status_code=409, detail=f"Este movimiento ya está '{mov['estado']}'.")
    (monto, descripcion, es_transferencia, medio_pago,
     compartido_tipo, compartido_valor, compartido_con_final) = _validar_y_normalizar_aceptar(mov, body)
    # Categorías propias: Postgres es la única escritura desde el 8-sep-26
    # (B3, desligar Sheets -- ver crear_categoria_propia). Con auth apagado
    # servicios() apunta explícitamente al Sheet de Martin, por eso la
    # identidad también se resuelve acá y nunca mediante un fallback
    # silencioso del mirror.
    if body.categoria not in CATEGORIAS_BASE:
        await crear_categoria_propia(body.categoria, _actor_email_personal(_auth))
    _marca("categoria_propia")
    # (auditoría "Hoy confiable", ago-26, bug real "Emova subte"):
    # mov["estado"] arriba solo bloquea un segundo aceptar SI la escritura
    # del estado anterior funcionó -- si falló (advertencia más abajo), la
    # fila sigue en PENDIENTE y un reintento (mismo click, otro
    # dispositivo, este mismo request reprocesado) pasaría el chequeo
    # igual. Desde A2 (8-sep-26, desligar Sheets) el guard real es el
    # `ON CONFLICT (user_id, source, external_ref)` de upsert_transaccion
    # (services/personal_data_db.py) -- a diferencia del lock por id_mov
    # que usaba Sheets (solo cerraba la ventana DENTRO de un proceso), el
    # upsert de Postgres es la misma garantía para dos requests
    # concurrentes en la MISMA instancia de Cloud Run o en instancias
    # distintas.
    hoja_staging, tarjeta_pdf, descripcion = _resolver_destino_movimiento(
        medio_pago, es_transferencia, descripcion)

    reconciliacion_origen = await _preparar_reconciliacion_mail_pdf(
        user_id_personal, id_mov, mov, _source_movimiento(hoja_staging, tarjeta_pdf))
    if reconciliacion_origen and reconciliacion_origen.get("shared_with_user_id"):
        compartido_tipo = {
            "amount": "$", "percentage": "%",
        }.get(reconciliacion_origen.get("shared_type"), "")
        compartido_valor = reconciliacion_origen.get("shared_value")
        compartido_con_final = str(reconciliacion_origen["shared_with_user_id"])

    # Corte Postgres-first: id_mov es la identidad estable del productor. La
    # única escritura que confirma el gasto es este upsert -- ya no hay
    # espejo a Sheets (A2, 8-sep-26, desligar Sheets).
    # La pila de /deshacer se relee antes del push (~0,7 s) y no depende del
    # gasto: se lee en paralelo con el upsert (19-nov-26, perfilado real).
    bot_data_task = asyncio.create_task(_bot_data_fresco(user_id_personal))
    try:
        resultado = await _upsert_transaccion_movimiento(
            id_mov=id_mov, mov=mov, mes=body.mes, categoria=body.categoria,
            medio_pago=medio_pago, es_transferencia=es_transferencia,
            hoja_staging=hoja_staging, tarjeta_pdf=tarjeta_pdf, descripcion=descripcion, monto=monto,
            compartido_tipo=compartido_tipo, compartido_valor=compartido_valor,
            compartido_con_final=compartido_con_final, actor_email=_auth,
            es_compra_cuotas=body.es_compra_cuotas, cuota_actual=body.cuota_actual,
            cuotas_total=body.cuotas_total,
            adoptar_transaction_id=(
                str(reconciliacion_origen["id"])
                if reconciliacion_origen and not reconciliacion_origen.get("_ya_archivada") else None),
        )
        _marca("upsert_transaccion")
        fila = resultado.transaction_id
        if (reconciliacion_origen and not reconciliacion_origen.get("_ya_archivada")
                and str(fila) != str(reconciliacion_origen["id"])):
            await _archivar_transaccion_mail_reconciliada(
                user_id_personal, str(reconciliacion_origen["id"]), reemplazada_por=str(fila))
            _marca("archivar_mail_reconciliado")
    except BaseException:
        bot_data_task.cancel()
        raise
    # Determinístico, no random (16-sep-26, auditoría cruzada, bug real):
    # un reintento necesita el MISMO grupo para que la entrada del ledger
    # de abajo (_compartir_movimiento_en_ledger) quede agrupada con esta
    # bajo el mismo /deshacer sin número, incluso si el primer intento
    # falló después de este punto.
    grupo = f"movimiento:{id_mov}" if compartido_con_final else None
    cambio = {
        "tipo": "mail_bna" if hoja_staging else "gasto_bot",
        "hoja": hoja_staging or (HOJA_GASTOS_TC if tarjeta_pdf else "GASTOS BOT"),
        "descripcion": descripcion, "monto": monto, "id_mov": id_mov,
        "transaction_id": fila,
        "actor_email": _actor_email_personal(_auth),
    }
    if hoja_staging:
        cambio["id_mail"] = id_mov
    # Migración 0060: ya NO se gatea por resultado.insertado -- ese flag
    # solo dice si la fila de transactions se creó de cero, no si el resto
    # de la aceptación (esta entrada de undo) terminó de verdad. Antes, si
    # push_cambio fallaba acá, un reintento veía insertado=False y nunca
    # volvía a intentarlo -- el gasto quedaba contabilizado pero
    # permanentemente fuera de /deshacer. idempotency_key deja que
    # Postgres decida si ya existe, no el caller.
    await push_cambio(
        await bot_data_task, cambio, grupo=grupo,
        idempotency_key=f"aceptar_movimiento:{id_mov}:gasto",
    )
    _marca("undo_gasto")

    if reconciliacion_origen and reconciliacion_origen.get("shared_with_user_id"):
        # La deuda ya existia y fue migrada arriba; crearla otra vez desde el
        # body duplicaria el mismo gasto compartido.
        estado_movimiento, ledger_pendiente, advertencia_ledger = "CARGADO", None, None
    else:
        estado_movimiento, ledger_pendiente, advertencia_ledger = await _compartir_movimiento_en_ledger(
            id_mov=id_mov, mov=mov, body=body, descripcion=descripcion, monto=monto,
            compartido_tipo=compartido_tipo, compartido_valor=compartido_valor,
            compartido_con_final=compartido_con_final, user_id_ledger=_user_id_sesion, grupo=grupo,
        )
    _marca("ledger")

    # Orden a propósito: el estado del movimiento se escribe PRIMERO -- es
    # lo único que evita reprocesar y duplicar GASTOS BOT si se reintenta.
    #
    # advertencia (auditoría ago-26, bug real "Emova subte"): si esta
    # escritura falla, GASTOS BOT ya quedó cargado arriba -- devolver éxito
    # sin avisar nada dejaba el movimiento en PENDIENTE para siempre y
    # cualquier reintento (el mismo usuario tocando "Cargar" de nuevo
    # porque el cartel seguía ahí) volvía a pasar el chequeo de estado y
    # duplicaba el gasto. services/sheets.py::actualizar_estado_movimiento
    # es 100% Postgres desde el 8-sep-26 (desligar Sheets, A1) -- si llega a
    # fallar acá es algo serio (DB caída, id no encontrado) y hace falta que
    # la persona que acepta lo sepa en vez de creer que ya quedó resuelto.
    #
    # advertencia_ledger (ver _compartir_movimiento_en_ledger) se combina
    # con la de acá -- son fallos independientes (undo del ledger vs.
    # persistencia del estado del movimiento), pueden pasar juntos aunque
    # sea raro.
    async def _actualizar_estado() -> Optional[str]:
        try:
            if ledger_pendiente is None:
                await _actualizar_estado_movimiento_postgres(
                    user_id_personal, id_mov, estado_movimiento)
            else:
                await _actualizar_estado_movimiento_postgres(
                    user_id_personal, id_mov, estado_movimiento,
                    ledger_pendiente=ledger_pendiente)
            return None
        except Exception as e:
            logger.error(
                f"No pude marcar {id_mov} como {estado_movimiento} en MOVIMIENTOS DETECTADOS -- "
                f"riesgo de reproceso/duplicado si se reintenta: {e}")
            return (
                "El gasto se cargó, pero no pude marcar el movimiento como resuelto en la planilla. "
                "Puede seguir apareciendo como pendiente -- no lo vuelvas a cargar, avisale a Martin."
            )

    # Estado y aprendizaje del diccionario en paralelo (19-nov-26, perfilado
    # real: ~0,7 s cada uno). return_exceptions: una falla del diccionario NO
    # corta la escritura del estado -- se propaga recién cuando las dos
    # terminaron (mismo contrato que test_aceptar_falla_aprender_diccionario_ya_quedo_cargado).
    advertencia_estado, error_diccionario = await asyncio.gather(
        _actualizar_estado(),
        _aprender_diccionario_movimiento(
            descripcion, body.categoria, _actor_email_personal(_auth)),
        return_exceptions=True,
    )
    _marca("estado_y_diccionario")
    if isinstance(advertencia_estado, BaseException):
        raise advertencia_estado
    advertencia = advertencia_ledger
    if advertencia_estado:
        advertencia = f"{advertencia} {advertencia_estado}" if advertencia else advertencia_estado
    if isinstance(error_diccionario, BaseException):
        # La request sigue en error (contrato de
        # test_aceptar_falla_aprender_diccionario_ya_quedo_cargado), pero sin
        # tragarse los avisos del estado/ledger: antes el handler genérico
        # mostraba "error inesperado" y se perdía que el movimiento podía
        # seguir pendiente (auditoría backend 19-28 nov-26).
        logger.error("No pude aprender el diccionario al aceptar %s", id_mov, exc_info=error_diccionario)
        raise HTTPException(status_code=500, detail=(
            "El gasto se cargó, pero no pude actualizar el diccionario de categorías."
            + (f" {advertencia}" if advertencia else "")))

    logger.info(
        "aceptar_movimiento_tiempos id_mov=%s total_ms=%s %s",
        id_mov, sum(tiempos_ms.values()),
        " ".join(f"{etapa}_ms={ms}" for etapa, ms in tiempos_ms.items()),
    )
    return {
        "fila": fila, "descripcion": descripcion, "categoria": body.categoria, "monto": monto,
        **({"advertencia": advertencia} if advertencia else {}),
        **({"ledger_pendiente": True} if ledger_pendiente else {}),
    }


@app.post("/api/movimientos-pendientes/{id_mov}/reintentar-ledger")
async def reintentar_ledger_movimiento(
    id_mov: str,
    user_id: str = Depends(require_ledger_user_id),
):
    """Reintenta solamente el alta compartida; nunca repite el gasto personal."""
    mov = await _leer_movimiento_postgres(user_id, id_mov)
    pendiente = mov.get("ledger_pendiente") if mov else None
    if not mov or not pendiente:
        raise HTTPException(status_code=404, detail="Este movimiento no tiene un ledger pendiente para reintentar.")
    if mov["estado"] != "CARGADO_SIN_LEDGER":
        raise HTTPException(status_code=409, detail=f"Este movimiento ya está '{mov['estado']}'.")

    campos = {
        "compartido_con", "compartido_valor", "descripcion", "categoria",
        "monto", "fecha_ledger", "recurrencia_tipo", "source_ref",
    }
    faltantes = sorted(campo for campo in campos if pendiente.get(campo) in (None, ""))
    if faltantes:
        logger.error("Ledger pendiente incompleto para %s: faltan %s", id_mov, ", ".join(faltantes))
        raise HTTPException(status_code=409, detail="El reintento guardado está incompleto; avisale a Martin.")

    from webapp.backend.shared_ledger_pg import compartir_movimiento_pendiente, _fecha as _fecha_ledger
    try:
        resultado = await compartir_movimiento_pendiente(
            user_id=user_id,
            compartido_con=pendiente["compartido_con"],
            descripcion=pendiente["descripcion"],
            categoria=pendiente["categoria"],
            monto_total=float(pendiente["monto"]),
            valor_compartido=float(pendiente["compartido_valor"]),
            fecha=_fecha_ledger(pendiente["fecha_ledger"]),
            recurrencia_tipo=pendiente["recurrencia_tipo"],
            cantidad=pendiente.get("cantidad"),
            source_ref=pendiente["source_ref"],
            periodo=pendiente.get("periodo_ledger"),
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("No pude reintentar el ledger de %s: %s", id_mov, exc)
        raise HTTPException(status_code=502, detail="No pude compartir el gasto todavía. Probá de nuevo.") from exc

    actualizado = await _actualizar_estado_movimiento_postgres(user_id, id_mov, "CARGADO")
    if not actualizado:
        raise HTTPException(status_code=500, detail="El ledger se completó, pero no pude limpiar el pendiente.")
    return {"ok": True, "ledger_id": resultado["id"]}


@app.post("/api/movimientos-pendientes/{id_mov}/rechazar")
async def rechazar_movimiento(
    id_mov: str, _auth: Optional[str] = Depends(require_auth),
):
    # Mismo guard que aceptar_movimiento (línea ~1329): sin esto, una
    # carrera cliente/servidor o un doble click podía rechazar un
    # movimiento que ya estaba CARGADO, pisándolo a IGNORADO sin borrar
    # el gasto real ya escrito en GASTOS BOT/MAILS_BNA -- quedaba un gasto
    # real mostrado como "Rechazado" en el historial (encontrado ago-14
    # mientras se auditaba justamente ese síntoma).
    user_id = _user_id_postgres(_auth)
    mov = await _leer_movimiento_postgres(user_id, id_mov)
    if not mov:
        raise HTTPException(status_code=404, detail=f"No encontré el movimiento '{id_mov}'.")
    if mov["estado"] != "PENDIENTE":
        raise HTTPException(status_code=409, detail=f"Este movimiento ya está '{mov['estado']}'.")
    await _actualizar_estado_movimiento_postgres(user_id, id_mov, "IGNORADO")
    return {"ok": True}


async def _quitar_pago_de_vinculo(user_id: str, id_mov: str) -> None:
    from services.family_payments_db import FamilyPaymentsStore
    pagos = FamilyPaymentsStore(DATABASE_URL)
    try:
        await pagos.marcar_papelera_por_source_ref(user_id, f"propio:vinculo:{id_mov}")
    finally:
        await pagos.close()


@app.post("/api/movimientos-pendientes/{id_mov}/vincular")
async def vincular_movimiento(
    id_mov: str, body: MovimientoVincular, _auth: Optional[str] = Depends(require_auth),
):
    """Vincula un movimiento con un gasto fijo de Mis Pagos (10-dic-26,
    pedido de Martin): no crea gasto (contaría el fijo dos veces en
    RESUMEN), registra el pago en Mis Pagos si ese concepto todavía no está
    cubierto ese mes y deja el movimiento VINCULADO (antes IGNORADO, se veía
    como "Rechazado"). El pago va primero y con clave fija `vinculo:<id>`:
    si el cambio de estado falla, reintentar no lo duplica."""
    user_id = _user_id_postgres(_auth)
    mov = await _leer_movimiento_postgres(user_id, id_mov)
    if not mov:
        raise HTTPException(status_code=404, detail=f"No encontré el movimiento '{id_mov}'.")
    if mov["estado"] != "PENDIENTE":
        raise HTTPException(status_code=409, detail=f"Este movimiento ya está '{mov['estado']}'.")
    concepto, mes = body.concepto.strip().lower(), body.mes.strip().lower()
    activos = {c["concept"]: c for c in await _conceptos_carga_manual_activos(user_id)}
    if concepto not in activos:
        raise HTTPException(status_code=404, detail="Concepto de Mis Pagos no configurado para esta cuenta.")
    cargado = (await _estados_cargas_manuales_postgres(user_id, [concepto], mes))[concepto]["monto"]
    pagado = await _pagado_por_concepto(user_id, mes)
    if pagado is None:
        raise HTTPException(status_code=503, detail="No pude leer los pagos de Mis Pagos. Probá de nuevo.")
    pago_registrado = False
    if pagado.get(concepto, 0.0) < cargado - 1:
        fecha = _parse_fecha_real(mov.get("fecha_real")) or datetime.now(ZoneInfo("America/Argentina/Buenos_Aires")).date()
        try:
            await mis_pagos.registrar_pago_postgres(
                DATABASE_URL, user_id, mes, concepto, abs(_limpiar_numero(str(mov["monto"]))),
                fecha, f"Vinculado: {mov.get('detalle') or ''}".strip(),
                idempotency_key=f"vinculo:{id_mov}")
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
        pago_registrado = True
    store = DetectedMovementsStore(DATABASE_URL)
    try:
        vinculado = await store.vincular(user_id, id_mov, concepto, mes)
    except Exception:
        # Auditoría 12-dic-26 (Codex): si el cambio de estado falla (no solo
        # si devuelve False), el pago recién registrado quedaba suelto con el
        # movimiento todavía PENDIENTE.
        if pago_registrado:
            await _quitar_pago_de_vinculo(user_id, id_mov)
        raise
    finally:
        await store.close()
    if not vinculado:
        # Otro dispositivo lo resolvió entre la lectura y el cambio de estado
        # (11-dic-26): el pago recién registrado quedaría suelto. Salvo que
        # haya ganado otro vincular del mismo aviso, que usa ese mismo pago.
        actual = await _leer_movimiento_postgres(user_id, id_mov)
        if pago_registrado and (actual or {}).get("estado") != "VINCULADO":
            await _quitar_pago_de_vinculo(user_id, id_mov)
        raise HTTPException(status_code=409, detail="Este movimiento ya no está pendiente.")
    return {"ok": True, "pago_registrado": pago_registrado,
            "label": activos[concepto]["label"], "mes": mes}


@app.post("/api/movimientos-pendientes/{id_mov}/reabrir")
async def reabrir_movimiento(
    id_mov: str, _auth: Optional[str] = Depends(require_auth),
):
    """Vuelve un movimiento RECHAZADO a PENDIENTE (ago-14, ver /api/
    movimientos-historial). Solo para IGNORADO -- a propósito, NO para
    CARGADO: un movimiento aceptado ya generó una fila real en GASTOS BOT/
    MAILS_BNA, así que solo cambiarle el estado acá (sin borrar esa fila)
    dejaría reabrir y volver a aceptar como un camino directo a duplicar
    el gasto. Para deshacer un CARGADO, la vía correcta sigue siendo
    /deshacer (borra la fila Y reabre el movimiento en el mismo paso, ver
    services/cambios.py::revertir_estado_movimiento_asociado)."""
    user_id = _user_id_postgres(_auth)
    mov = await _leer_movimiento_postgres(user_id, id_mov)
    if not mov:
        raise HTTPException(status_code=404, detail=f"No encontré el movimiento '{id_mov}'.")
    if mov["estado"] not in ("IGNORADO", "VINCULADO"):
        raise HTTPException(
            status_code=409,
            detail=f"Este movimiento está '{mov['estado']}', no rechazado -- para deshacerlo usá /deshacer, no reabrir.",
        )
    pago_quitado = False
    if mov["estado"] == "VINCULADO":
        # Reabrir un vínculo deshace también el pago que registró (si lo
        # hizo): si no, aceptarlo después como gasto lo contaría dos veces.
        # pago_quitado (11-dic-26): si el fijo ya estaba pagado el vínculo no
        # registró pago, y el aviso no debe decir "quité su pago".
        from services.family_payments_db import FamilyPaymentsStore
        pagos = FamilyPaymentsStore(DATABASE_URL)
        try:
            pago_quitado = await pagos.marcar_papelera_por_source_ref(user_id, f"propio:vinculo:{id_mov}")
        finally:
            await pagos.close()
    await _actualizar_estado_movimiento_postgres(user_id, id_mov, "PENDIENTE")
    return {"ok": True, "pago_quitado": pago_quitado}


@app.post("/api/movimientos-pendientes/{id_mov}/deshacer-carga")
async def deshacer_carga_movimiento(
    id_mov: str, _auth: Optional[str] = Depends(require_auth),
):
    """Deshace la carga completa de un movimiento CARGADO (11-dic-26): borra
    el gasto, sus cuotas y la deuda en Compartido (los meses cerrados quedan y
    se compensan con un ajuste) y lo devuelve a PENDIENTE para volver a
    aprobarlo editando. Todo en una transacción, ver services/deshacer_carga_db.py.
    409 con `codigo` cuando no aplica (no cargado, confirmado por el resumen)."""
    from services.deshacer_carga_db import (
        CargaAmbigua, CompartidoNoEncontrado, DeshacerCargaError, DeshacerCargaStore,
        MovimientoNoEncontrado,
    )
    from services.shared_ledger_db import BloqueoGrupoTimeout
    user_id = _user_id_postgres(_auth)
    store = DeshacerCargaStore(DATABASE_URL)
    try:
        resultado = await store.deshacer(user_id, id_mov)
    except MovimientoNoEncontrado as e:
        raise HTTPException(status_code=404, detail={"codigo": e.codigo, "mensaje": str(e)})
    except (CargaAmbigua, CompartidoNoEncontrado) as e:
        logger.error(f"deshacer-carga {id_mov}: {e}")
        raise HTTPException(status_code=409, detail={"codigo": e.codigo, "mensaje": str(e)})
    except DeshacerCargaError as e:
        raise HTTPException(status_code=409, detail={"codigo": e.codigo, "mensaje": str(e)})
    except BloqueoGrupoTimeout:
        raise HTTPException(status_code=409, detail={
            "codigo": "ocupado", "mensaje": "Compartido está ocupado con otro cambio; probá de nuevo en unos segundos."})
    finally:
        await store.close()
    return {"ok": True, **resultado}


# Servir el frontend ya compilado (npm run build) -- SIEMPRE al final del
# archivo: Starlette resuelve rutas en orden de registro, así que esto tiene
# que quedar después de todas las rutas /api/* de arriba para no taparlas.
# Si dist/ no existe (dev local sin build), se omite en silencio -- el
# frontend en ese caso corre aparte con `npm run dev`.
_frontend_dist = Path(__file__).resolve().parents[1] / "frontend" / "dist"
if _frontend_dist.is_dir():
    app.mount("/assets", StaticFiles(directory=str(_frontend_dist / "assets")), name="frontend-assets")

    # Fallback de SPA (jul-29, rutas de cliente tipo /pagos, /cuotas): antes
    # esto era un app.mount("/", StaticFiles(html=True)) -- servía bien la
    # carga inicial en "/", pero un mount NO cae a index.html para un path
    # que no es un archivo real (StaticFiles.html=True solo resuelve "/" o
    # "carpeta/" -> "carpeta/index.html", no un catch-all genérico). Con
    # react-router manejando rutas del lado del cliente, entrar directo a
    # "/pagos" (link compartido, refresh del navegador) daba 404 del backend
    # en vez de dejar que el front la resuelva. Este @app.get catch-all sirve
    # el archivo real si existe (favicon, manifest, robots.txt, etc. en la
    # raíz de dist/) y si no, siempre index.html -- react-router adentro ya
    # decide qué pantalla mostrar según el path.
    @app.get("/{full_path:path}")
    async def _spa_fallback(full_path: str):
        candidato = _frontend_dist / full_path
        if full_path and candidato.is_file():
            return FileResponse(candidato)
        return FileResponse(_frontend_dist / "index.html")
