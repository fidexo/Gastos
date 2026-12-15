# webapp/backend/pdf_import.py
"""Importador de resúmenes de tarjeta en PDF (sexta tajada de H4, auditoría
7-sep-26) -- el único consumidor real de estas rutas es Cloud Tasks
(/api/internal/pdf-import) o, si el async está deshabilitado, el propio
request del usuario (fallback local en importar_pdf_resumen). _pdf_jobs_store
vive en webapp/backend/servicios.py (no acá) porque /api/estado-operativo en
main.py también lo necesita para el health-check agregado."""
import hashlib
import logging
import re
import secrets
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse
from gspread.exceptions import APIError, WorksheetNotFound

from webapp.backend.auth import require_auth
from webapp.backend.servicios import (
    _pdf_jobs_store,
    actor_email_personal as _actor_email_personal,
    user_id_postgres as _user_id_postgres,
    claude,
)
from config import PDF_IMPORT_TASK_SECRET

logger = logging.getLogger("uvicorn.error").getChild("fincheck")

router = APIRouter()

PDF_MAX_BYTES = 20 * 1024 * 1024  # 20 MB

# Parte de la identidad durable del job (job_id): con la misma versión, un
# job terminal existente se devuelve tal cual, así que dobles taps y
# recargas no duplican escrituras. Se cambia cuando el MISMO archivo debe
# producir un resultado persistido distinto -- por parsing, transformación,
# decisiones de rama (p. ej. qué se resuelve directo vs. queda pendiente) o
# persistencia -- no sólo por mejoras del parser. Sin bump, volver a subir
# el PDF devuelve el resultado viejo cacheado. El bump NO migra
# identidades: antes de cambiarlo revisá si cambian campos de
# `external_ref`/`id_fn` (ver AGENTS.md, "Cambios en parsers de PDF").
# "mail-por-fecha" (9-dic-26): Fase 5 cruza mail y renglón también por
# monto + día real; no cambia external_ref. "mail-compartido-uuid"
# (9-dic-26): la mudanza de deuda de un mail compartido fallaba siempre.
# "mp-cuota-siguiente" (9-dic-26): la cuota 2/N de MP tiene id propio
# (`pdf-mp-<op>-c<n>`) y ya no se saltea por monto+fecha de la 1/N.
PDF_IMPORT_JOB_VERSION = b"mp-cuota-siguiente"


async def _leer_pdf_limitado(archivo: UploadFile) -> bytes:
    """Lee el upload por bloques, sin confiar en el tamaño que declare el
    cliente -- corta apenas se supera el límite en vez de bufferear todo
    en memoria antes de rechazar (un archivo enorme podía comerse toda la
    memoria del proceso de Cloud Run, auditoría ago-26). También valida
    los primeros bytes del contenido ('%PDF-'), no solo que el nombre
    termine en .pdf -- compartido por /api/pdf/santander y /api/pdf/tarjeta."""
    partes = []
    total = 0
    while True:
        bloque = await archivo.read(1024 * 1024)
        if not bloque:
            break
        total += len(bloque)
        if total > PDF_MAX_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"El PDF supera el límite de {PDF_MAX_BYTES // (1024 * 1024)} MB.")
        partes.append(bloque)
    contenido = b"".join(partes)
    # La cabecera "%PDF-" puede aparecer en cualquier lugar de los primeros
    # 1024 bytes, no necesariamente en el byte 0 -- así lo permite la propia
    # especificación de PDF (tolera basura/preámbulo antes, algunos flujos
    # de descarga/compartir de celular la agregan sin que el archivo deje
    # de ser un PDF real). Exigirla justo al principio (bug real, 24-ago-26)
    # rechazaba PDFs legítimos subidos desde el celular.
    if b"%PDF-" not in contenido[:1024]:
        raise HTTPException(status_code=422, detail="El archivo no es un PDF válido.")
    return contenido


def _con_titular_coincide(resultado: dict, nombre_usuario: str) -> dict:
    """Aviso no bloqueante compartido por /api/pdf/santander y /api/pdf/tarjeta
    (antes duplicado carácter por carácter entre los dos, ver auditoría de
    Mis Finanzas #6): si el titular del PDF no se parece al nombre de la
    cuenta logueada, probablemente subieron el resumen de otra persona --
    se avisa para que lo confirme, no se rechaza (por si el nombre
    configurado no coincide textualmente con el del banco)."""
    nombre_cuenta = str(nombre_usuario or "").strip().casefold()
    titular = str(resultado.get("titular") or "").strip().casefold()
    resultado["titular_coincide"] = (
        not nombre_cuenta or not titular
        or nombre_cuenta in titular or titular in nombre_cuenta
        or any(parte in titular for parte in nombre_cuenta.split() if len(parte) > 2)
    )
    return resultado


async def _procesar_pdf_directo(
    *, contenido: bytes, filename: str, consentimiento: bool,
    auth_email: Optional[str], titular_user_id: Optional[str],
) -> dict:
    """Unidad idempotente compartida por el fallback local y Cloud Tasks.

    titular_user_id (identidad de fincheck.card_signatures, para saber de
    quién es cada tarjeta/bloque del PDF) y el "dueño" del diccionario/
    MOVIMIENTOS DETECTADOS/nombre de cuenta son dos identidades DISTINTAS --
    confundirlas fue una regresión real encontrada en la revisión de este
    mismo cambio (D1, 9-sep-26): sin sesión Postgres real (auth deshabilitado
    local, fallback del bot), titular_user_id puede venir None a propósito
    (ver importar_pdf_resumen más abajo -- Visa/Mastercard no pueden
    clasificar nada y todo cae a pendientes_clasificar), pero el diccionario/
    registrar_movimiento_detectado/nombre de la cuenta (para el aviso de
    titular_coincide, antes _config_de(auth).get("nombre")) siempre
    necesitan una identidad válida (BOT_OWNER_USER_ID como fallback, mismo
    criterio que _config_de(None) ya usaba). _user_id_postgres(auth_email)
    resuelve exactamente eso."""
    from config import DATABASE_URL
    from services.pdf_estado_cuenta import (
        PdfImportContext, procesar_pdf_resumen, enviar_pdf_para_revision)
    from webapp.backend.shared_ledger_pg import _store as _card_signatures_store

    owner_user_id = _user_id_postgres(auth_email)
    contexto = PdfImportContext(DATABASE_URL, owner_user_id)
    diccionario_bot = await contexto.cargar_diccionario_bot()
    nombre_usuario = await _card_signatures_store.nombre_persona(owner_user_id, owner_user_id)
    async with contexto._lock_import_pdf:
        try:
            resultado = await procesar_pdf_resumen(
                contenido, contexto, claude, diccionario_bot,
                titular_user_id, _card_signatures_store, actor_email=auth_email)
        except ValueError:
            if not consentimiento:
                return {"reconocido": False, "requiere_consentimiento": True}
            if not await enviar_pdf_para_revision(contenido, filename, auth_email):
                # No convertir esto en un resultado "exitoso" (24-sep-26,
                # auditoria): el worker async borra el PDF apenas esta
                # funcion vuelve sin excepcion (ver jobs.completar en
                # ejecutar_importacion_pdf_task), dejando al usuario sin el
                # archivo y sin ningun job "failed" para reintentar. Levantar
                # acá hace que el worker llame jobs.fallar en su lugar, que
                # SI conserva el payload y habilita /jobs/{id}/reintentar.
                raise EnvioRevisionFallido(
                    "No se pudo enviar el PDF a revision por Telegram.")
            return {"reconocido": False, "enviado_para_revision": True}
        return _con_titular_coincide(resultado, nombre_usuario or "")


@router.post("/api/pdf/resumen")
async def importar_pdf_resumen(
    request: Request,
    archivo: UploadFile = File(...),
    consentimiento: bool = Form(False),
    _auth: Optional[str] = Depends(require_auth),
):
    """Importador único de resúmenes de tarjeta (ago-14: antes eran dos
    endpoints separados, /api/pdf/santander y /api/pdf/tarjeta -- pedido
    de Martin: "un único ingreso para cualquier tipo de resumen, que no
    haya una opción para Santander y otra para BNA y MP"). Sube el PDF,
    auto-detecta el banco/tarjeta por contenido (Santander, Visa/Mastercard
    del BNA, o Mercado Pago). Los consumos quedan PENDIENTE en MOVIMIENTOS
    DETECTADOS (se resuelven en Registros), salvo los que BNA resuelve
    directo a transactions; además escribe bruto mensual y vencimiento
    (card_statements) -- no es sólo staging, reprocesar reemplaza esos
    valores. Detalle por formato en services/pdf_estado_cuenta.py
    (docstring del módulo y procesar_pdf_resumen).

    Si el banco no se reconoce (ej. BBVA), NO se analiza sin permiso
    (ago-21, pedido de Martin): primer intento (consentimiento=False)
    devuelve requiere_consentimiento=True sin tocar el PDF más allá de
    detectarlo; el frontend pregunta y, si el usuario acepta, reintenta
    con consentimiento=True -- recién ahí se manda a revisión por
    Telegram (ver enviar_pdf_para_revision)."""
    if not (archivo.filename or "").lower().endswith(".pdf"):
        raise HTTPException(status_code=422, detail="Subí un PDF de resumen de tarjeta.")
    contenido = await _leer_pdf_limitado(archivo)

    # titular_user_id (identidad Postgres, para fincheck.card_signatures --
    # ver services/pdf_estado_cuenta.py::procesar_pdf_bna_visa/_master):
    # solo existe si DATABASE_AUTH_ENABLED puso user_id en la sesión al
    # loguearse (auth.py::_set_authenticated_session). Sin eso (auth
    # deshabilitado local) queda None -- Visa/Mastercard no pueden
    # clasificar nada y todo cae a pendientes_clasificar, Santander/MP no
    # se ven afectados (no usan esto).
    titular_user_id = (
        _user_id_postgres(_auth) if _auth else request.session.get("user_id")
    )

    jobs = _pdf_jobs_store()
    if jobs is not None:
        if not titular_user_id:
            titular_user_id = _user_id_postgres(_auth)
        # Misma cuenta + mismos bytes + mismo consentimiento = mismo trabajo.
        # Evita que recargas, dobles taps o dos pestañas creen importaciones
        # paralelas del PDF -- pero el consentimiento SÍ tiene que entrar en
        # la identidad: sin esto, reintentar el mismo PDF tras dar consentimiento
        # colisionaba con el job viejo (creado sin consentimiento) y devolvía
        # su resultado cacheado ("requiere_consentimiento") en vez de mandar
        # el PDF a revisión (bug real, 3-sep-26: Dani daba OK y no pasaba nada).
        job_id = hashlib.sha256(
            PDF_IMPORT_JOB_VERSION + b"\0" + titular_user_id.encode("utf-8") + b"\0"
            + (b"\x01" if consentimiento else b"\x00") + contenido
        ).hexdigest()[:32]
        try:
            await jobs.crear(
                job_id=job_id, user_id=titular_user_id,
                actor_email=_actor_email_personal(_auth),
                filename=archivo.filename or "resumen.pdf",
                consentimiento=consentimiento, contenido=contenido,
            )
        except Exception:
            logger.exception("No se pudo encolar la importación PDF")
            raise HTTPException(
                status_code=503,
                detail="No pude iniciar el procesamiento. El PDF no fue importado; probá nuevamente.",
            )
        return JSONResponse(status_code=202, content={"job_id": job_id, "status": "queued"})

    try:
        return await _procesar_pdf_directo(
            contenido=contenido, filename=archivo.filename or "resumen.pdf",
            consentimiento=consentimiento, auth_email=_auth,
            titular_user_id=titular_user_id,
        )
    except APIError:
        raise
    except EnvioRevisionFallido as e:
        raise HTTPException(status_code=502, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=422, detail=f"No pude leer el PDF: {e}")


@router.get("/api/pdf/resumen/jobs")
async def listar_importaciones_pdf(_auth: Optional[str] = Depends(require_auth)):
    jobs = _pdf_jobs_store()
    if jobs is None:
        raise HTTPException(status_code=503, detail="Procesamiento asíncrono no configurado.")
    estados = await jobs.listar(user_id=_user_id_postgres(_auth))
    return {"jobs": [{
        "job_id": e["id"], "status": e["status"], "filename": e.get("filename"),
        "result": e.get("result"), "error": e.get("error"), "error_code": e.get("error_code"),
        "attempts": e.get("attempts", 0), "updated_at": e.get("updated_at"),
        "retryable": bool(e.get("retryable")), "ack": bool(e.get("ack")),
    } for e in estados]}


@router.get("/api/pdf/resumen/jobs/{job_id}")
async def estado_importacion_pdf(job_id: str, _auth: Optional[str] = Depends(require_auth)):
    if not re.fullmatch(r"[0-9a-f]{32}", job_id):
        raise HTTPException(status_code=404, detail="Importación no encontrada.")
    jobs = _pdf_jobs_store()
    if jobs is None:
        raise HTTPException(status_code=503, detail="Procesamiento asíncrono no configurado.")
    estado = await jobs.obtener(job_id, user_id=_user_id_postgres(_auth))
    if estado is None:
        raise HTTPException(status_code=404, detail="Importación no encontrada.")
    return {
        "job_id": job_id, "status": estado["status"],
        "result": estado.get("result"), "error": estado.get("error"),
        "error_code": estado.get("error_code"),
        "attempts": estado.get("attempts", 0),
    }


@router.post("/api/pdf/resumen/jobs/{job_id}/reintentar")
async def reintentar_importacion_pdf(job_id: str, _auth: Optional[str] = Depends(require_auth)):
    if not re.fullmatch(r"[0-9a-f]{32}", job_id):
        raise HTTPException(status_code=404, detail="Importación no encontrada.")
    jobs = _pdf_jobs_store()
    if jobs is None:
        raise HTTPException(status_code=503, detail="Procesamiento asíncrono no configurado.")
    estado = await jobs.reintentar(job_id, user_id=_user_id_postgres(_auth))
    if estado is None:
        raise HTTPException(status_code=404, detail="Importación no encontrada.")
    return {"job_id": job_id, "status": estado["status"]}


@router.post("/api/pdf/resumen/jobs/{job_id}/visto")
async def marcar_visto_importacion_pdf(job_id: str, _auth: Optional[str] = Depends(require_auth)):
    """Confirma del lado del servidor que el usuario ya vio este resultado
    -- reemplaza a localStorage como fuente de verdad de "ya lo vi" (bug
    real, 31-ago-26: Safari en modo standalone/PWA en iPhone no persiste
    localStorage de forma confiable entre aperturas completas, un resumen
    exitoso reaparecía en cada apertura de la app pese a haberse marcado
    "visto" del lado del cliente)."""
    if not re.fullmatch(r"[0-9a-f]{32}", job_id):
        raise HTTPException(status_code=404, detail="Importación no encontrada.")
    jobs = _pdf_jobs_store()
    if jobs is None:
        raise HTTPException(status_code=503, detail="Procesamiento asíncrono no configurado.")
    ok = await jobs.marcar_visto(job_id, user_id=_user_id_postgres(_auth))
    if not ok:
        raise HTTPException(status_code=404, detail="Importación no encontrada.")
    return {"job_id": job_id, "ack": True}


class EnvioRevisionFallido(Exception):
    """El PDF de un banco no reconocido se pudo leer, pero el envío a
    revisión por Telegram (la única "persistencia" de ese PDF, ver
    enviar_pdf_para_revision) falló. Debe tratarse como fallo del job, no
    como éxito -- de lo contrario el worker async llama jobs.completar(),
    que borra el payload sin dejar ningún camino de reintento (24-sep-26,
    hallazgo de auditoría)."""


_PDF_ERROR_MENSAJES = {
    "parser_error": "No pude leer el resumen. Podés reintentar la carga; no se duplicarán consumos.",
    "database_error": "Hubo un problema guardando los datos. Podés reintentar la carga; no se duplicarán consumos.",
    "sheets_unavailable": "Hubo un problema con la hoja de cálculo. Podés reintentar la carga; no se duplicarán consumos.",
    "storage_error": "Hubo un problema con el almacenamiento del archivo. Podés reintentar la carga; no se duplicarán consumos.",
    "revision_send_failed": "No pude enviar tu resumen para revisión. Reintentá en unos minutos; el PDF se conserva.",
    "unknown_error": "No pude procesar el resumen. Podés reintentar la carga; no se duplicarán consumos.",
}


def _clasificar_error_pdf(exc: Exception) -> str:
    """Código estable por categoría para un job de PDF fallido. Nunca se
    persiste str(exc)/traceback/nombres de archivo -- solo este código y el
    mensaje público fijo de _PDF_ERROR_MENSAJES; el detalle completo de la
    excepción queda únicamente en logger.exception, correlacionado por
    job_id (ver el único caller, ejecutar_importacion_pdf_task)."""
    import psycopg
    from google.api_core.exceptions import GoogleAPICallError
    if isinstance(exc, EnvioRevisionFallido):
        return "revision_send_failed"
    if isinstance(exc, (APIError, WorksheetNotFound)):
        return "sheets_unavailable"
    if isinstance(exc, psycopg.Error):
        return "database_error"
    if isinstance(exc, GoogleAPICallError):
        return "storage_error"
    if isinstance(exc, (ValueError, RuntimeError)):
        return "parser_error"
    return "unknown_error"


@router.post("/api/internal/pdf-import")
async def ejecutar_importacion_pdf_task(request: Request):
    recibido = request.headers.get("X-Task-Secret", "")
    if not PDF_IMPORT_TASK_SECRET or not secrets.compare_digest(recibido, PDF_IMPORT_TASK_SECRET):
        raise HTTPException(status_code=403, detail="Worker no autorizado.")
    body = await request.json()
    job_id = str(body.get("job_id") or "")
    if not re.fullmatch(r"[0-9a-f]{32}", job_id):
        raise HTTPException(status_code=422, detail="job_id inválido")
    jobs = _pdf_jobs_store()
    if jobs is None:
        raise HTTPException(status_code=503, detail="Procesamiento asíncrono no configurado.")
    reclamado = await jobs.reclamar(job_id)
    if reclamado is None:
        existente = await jobs.obtener(job_id)
        if existente and existente.get("status") == "processing":
            # Una entrega duplicada no debe confirmar la tarea mientras el
            # lease original sigue vigente. Si la instancia murió, Cloud
            # Tasks reintentará y podrá reclamarla al vencer el lease.
            raise HTTPException(status_code=409, detail="Importación todavía en proceso")
        return {"ok": True, "ignored": True}
    estado, lease_token, contenido = reclamado
    try:
        auth_email = estado["actor_email"]
        resultado = await _procesar_pdf_directo(
            contenido=contenido, filename=estado["filename"],
            consentimiento=bool(estado["consentimiento"]),
            auth_email=auth_email, titular_user_id=estado["user_id"],
        )
        if not await jobs.completar(job_id, lease_token, resultado):
            raise RuntimeError("El lease del trabajo PDF cambió antes de guardar el resultado")
        return {"ok": True}
    except Exception as exc:
        codigo = _clasificar_error_pdf(exc)
        logger.exception("Falló el worker de importación PDF job=%s error_code=%s", job_id, codigo)
        await jobs.fallar(job_id, lease_token, _PDF_ERROR_MENSAJES[codigo], error_code=codigo)
        return {"ok": False}
