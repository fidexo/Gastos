# webapp/backend/servicios.py
"""Infra "core" compartida entre los endpoints personales (main.py) y los
routers extraídos de main.py (ago-4), para que todos la importen sin generar
un ciclo de imports. Nada acá es específico del ledger compartido; ese vive
en webapp/backend/shared_ledger_pg.py (el viejo webapp/backend/ledger.py de
Sheets ya no existe)."""
import logging
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Optional
from uuid import UUID

from fastapi import HTTPException

from telegram import Bot

import config
from config import (
    DATABASE_URL, GOOGLE_CREDENTIALS, SHEET_ID, USUARIOS_WEBAPP, TELEGRAM_TOKEN,
    PDF_IMPORT_BUCKET, PDF_IMPORT_TASK_QUEUE, PDF_IMPORT_TASK_LOCATION,
    PDF_IMPORT_TASK_PROJECT, PDF_IMPORT_WORKER_URL, PDF_IMPORT_TASK_SECRET,
)
from finance.utils import MESES as _MESES, limpiar_numero
from services.bcra import BCRAService
from services.claude import ClaudeService
from services.movimientos_notifier import MovimientosNotifier
from services.scheduler import SchedulerService
from services.sheets import SheetsService
from services.cambios import cargar_cambios
from services.detected_movements_db import DetectedMovementsStore
from services.personal_data_mirror import (
    actualizar_categoria_diccionario, borrar_palabra_diccionario,
)
from services.shared_ledger_db import resolver_actor_user_id
from webapp.backend.user_context import resolve_user_context


@dataclass
class Servicios:
    """Multi-usuario (jul-26): cada usuario configurado en
    config.USUARIOS_WEBAPP tenía su PROPIO Google Sheet. Onboarding Fase 1
    ("final sweep" de Depends(servicios), 9-sep-26) sacó el último caller
    HTTP real -- ningún endpoint de la webapp depende de esto hoy. Sigue
    viva solo para el bootstrap del bot/scheduler (self.sheets de Martin,
    ver _servicios_de(_config_de(None)) más abajo)."""
    sheets: SheetsService


# Cache por spreadsheet_id (no por email -- si dos emails apuntaran al mismo
# Sheet, comparten instancia) para no rehacer el handshake de gspread en
# cada request. Nunca se invalida sola: si USUARIOS_WEBAPP cambia el
# spreadsheet_id de un usuario ya en cache, hace falta reiniciar el proceso
# (caso raro, no vale la pena una invalidación más fina para esto).
_cache_servicios: dict[str, Servicios] = {}


def _config_de(email: Optional[str]) -> dict:
    """Config completa del usuario (spreadsheet_id + campos opcionales:
    tiene_familia/pagos_config/splitwise_persona, ver config.py). Sin auth
    activo (email=None) se sigue usando el Sheet de Martin (SHEET_ID) sin
    ningún override, como siempre -- ver diseño "apagado por default" en
    auth.py."""
    if email is None:
        return {"spreadsheet_id": SHEET_ID, "actor_email": None}
    config_usuario = USUARIOS_WEBAPP.get(email)
    if not config_usuario:
        raise HTTPException(
            status_code=409,
            detail="Tu espacio financiero todavía está en preparación.",
        )
    return {**config_usuario, "actor_email": email}


def _servicios_de(config_usuario: dict) -> Servicios:
    spreadsheet_id = config_usuario["spreadsheet_id"]
    if spreadsheet_id not in _cache_servicios:
        sh = SheetsService(
            spreadsheet_id, credentials_path=GOOGLE_CREDENTIALS,
            database_url=DATABASE_URL,
            detected_movements_user_id=resolver_actor_user_id(
                config_usuario.get("actor_email")),
        )
        _cache_servicios[spreadsheet_id] = Servicios(
            sheets=sh,
        )
    return _cache_servicios[spreadsheet_id]


def actor_email_personal(auth_email: Optional[str]) -> Optional[str]:
    # Con auth apagado (solo desarrollo local) actúa el dueño del Sheet
    # principal, el mismo email que config suma a USUARIOS_WEBAPP; sin él,
    # None cae en BOT_OWNER_USER_ID (ver resolver_actor_user_id).
    return auth_email or config.ALLOWED_GOOGLE_EMAIL


def user_id_postgres(actor_email: Optional[str]) -> str:
    """H4 (auditoría 7-sep-26): vivía en main.py -- se movió acá (no se
    duplicó) para que routers extraídos a otros archivos (ej.
    webapp/backend/diccionario.py) puedan usarla sin crear un import
    circular con main.py.

    Delega en resolve_user_context (9-sep-26, onboarding Fase 1 lote 1) --
    mismo comportamiento de siempre, pero por el camino que el resto de
    los lotes va a ir enchufando en vez de llamar resolver_actor_user_id
    directo."""
    if not DATABASE_URL:
        raise HTTPException(status_code=503, detail="DATABASE_URL no configurado.")
    try:
        return resolve_user_context(actor_email).user_id
    except ValueError as exc:
        raise HTTPException(
            status_code=403, detail="Este usuario no tiene datos personales en Postgres todavía."
        ) from exc


def periodo_etiqueta(periodo) -> str:
    """H4 (auditoría 7-sep-26, séptima tajada): vivía en main.py -- se
    movió acá porque main.py sigue necesitándola (para-hoy, resumen-
    postgres/anual, CRUD de gastos, buscar) Y los routers de rutas chicas
    (webapp/backend/paneles.py) también, mismo criterio que user_id_postgres."""
    return f"{_MESES[periodo.month - 1]}-{str(periodo.year)[2:]}"


HOJA_GASTOS_APP = "GASTOS BOT"
HOJA_GASTOS_TC = "GASTOS TC"

# Fase 2 (ago-18) -- unificación de "Mails" por banco. Un consumo de un
# banco en este mapping tiene su propia hoja de staging (mismo layout que
# MAILS_BNA; hoy vive en Postgres, source mails_<banco>), en vez de ir
# directo a GASTOS BOT y perder tarjeta/últimos4/cuotas -- bug real que
# afectaba a Dani (Santander), corregido junto con este mapping. Sumar un
# banco nuevo es agregar una entrada acá, no tocar la lógica de aceptar_movimiento.
HOJA_STAGING_POR_BANCO = {"BNA": "MAILS_BNA", "SANTANDER": "MAILS_SANTANDER"}


def monto_con_signo(fila: dict) -> float:
    """fincheck.transactions guarda amount siempre positivo y el signo
    real en direction ("income"/"expense") -- mismo criterio que
    services/resumen_db.py."""
    monto = float(fila["amount"])
    return -monto if fila.get("direction") == "income" else monto


_FUENTES_MANUALES = {"gastos_bot", "sheets_gastos_bot"}


def fecha_fila(fila: dict) -> Optional[str]:
    """Día real de una transacción para Movimientos (ISO), o None si no se
    conoce. `occurred_on` es el MES al que pertenece (día 1), no el día:
    el día sale de `posted_on` (PDF o editado a mano), del movimiento
    detectado que se aceptó, o -- solo en cargas manuales -- de cuándo se
    cargó, si cae en el mismo mes. Consumos de Tarjeta importados antes del
    8-dic-26 no tienen día (Movimientos los agrupa por tarjeta)."""
    for candidata in (fila.get("posted_on"), fila.get("fecha_detectada")):
        if candidata:
            return candidata.isoformat()
    mes = fila.get("occurred_on")
    if mes and mes.day != 1:
        return mes.isoformat()
    creado = fila.get("created_at")
    if creado and mes and str(fila.get("source")) in _FUENTES_MANUALES:
        from services.shared_ledger_db import _TZ_AR
        dia = creado.astimezone(_TZ_AR).date()
        if (dia.year, dia.month) == (mes.year, mes.month):
            return dia.isoformat()
    return None


def compartido_final(compartido: bool, compartido_con: Optional[str], compartido_tipo: Optional[str],
                      compartido_valor: Optional[float], monto_base: float) -> tuple[str, float, str]:
    """H4 (auditoría 8-sep-26): vivía en main.py -- se movió acá porque tanto
    el CRUD de gastos (webapp/backend/gastos.py) como aceptar_movimiento
    (main.py, vía _validar_y_normalizar_aceptar) la necesitan, mismo criterio
    que el resto de las tajadas de H4. Misma regla que el bot
    (handlers/bna_callbacks.py). Los callers que ofrecen 50% como decisión
    inicial deben mandarlo explícitamente; un valor ausente ya no se convierte
    silenciosamente en 50. monto_base siempre positivo (quien llama ya resolvió
    el signo real del gasto y limpió el texto a número)."""
    if not compartido:
        return "No", 0, ""
    if not compartido_con:
        raise ValueError("Elegí con quién se comparte el gasto.")
    try:
        con_quien = str(UUID(str(compartido_con).strip()))
    except (ValueError, AttributeError, TypeError) as exc:
        raise ValueError("La persona compartida debe identificarse por user_id UUID.") from exc
    tipo = compartido_tipo or "%"
    if tipo not in ("%", "$"):
        raise ValueError(f"Tipo de compartido inválido: {tipo!r} (debe ser '%' o '$').")
    if compartido_valor is None:
        raise ValueError("Ingresá el porcentaje o monto compartido.")
    valor_crudo = compartido_valor
    if valor_crudo < 0:
        raise ValueError("El valor compartido no puede ser negativo.")
    if tipo == "%":
        if valor_crudo > 100:
            raise ValueError("El porcentaje compartido no puede superar 100.")
        valor_final = round(monto_base * valor_crudo / 100)
    else:
        if valor_crudo > monto_base:
            raise ValueError("El monto fijo compartido no puede superar el total del gasto.")
        valor_final = valor_crudo
    return tipo, valor_final, con_quien


async def mes_mas_reciente_postgres(actor_email: Optional[str]) -> Optional[str]:
    from services.resumen_db import ResumenStore

    store = ResumenStore(DATABASE_URL)
    user_id = user_id_postgres(actor_email)
    try:
        periodo = await store.mes_activo(user_id)
        if periodo is None:
            # Sin ningún resumen procesado todavía (usuario nuevo): cae al
            # mes más nuevo que exista en transacciones sueltas, mismo
            # comportamiento que antes de este fix.
            periodos = await store.listar_periodos(user_id)
            periodo = max(periodos) if periodos else None
    finally:
        await store.close()
    return periodo_etiqueta(periodo) if periodo else None


async def listar_categorias_postgres(actor_email: Optional[str]) -> list[str]:
    from services.personal_data_db import PersonalDataStore

    store = PersonalDataStore(DATABASE_URL)
    try:
        return await store.listar_categorias(user_id_postgres(actor_email))
    finally:
        await store.close()


async def listar_categorias_detalle_postgres(actor_email: Optional[str]) -> list[dict]:
    from services.personal_data_db import PersonalDataStore

    store = PersonalDataStore(DATABASE_URL)
    try:
        return await store.listar_categorias_detalle(user_id_postgres(actor_email))
    finally:
        await store.close()


async def _bot_data_fresco(svc_o_user_id: Servicios | str) -> dict:
    """Relee la pila Postgres antes de cualquier push/peek/pop.

    Para callers con UUID directo arma el contexto completo que consume el
    motor compartido de undo: identidad de la pila, reapertura de movimientos,
    parseo numérico, cargas manuales Postgres-only y diccionario Postgres.
    Los métodos de diccionario siguen recibiendo el ``actor_email`` guardado
    en cada cambio; no se sustituye esa identidad por el UUID de la pila.
    Los callers legacy que todavía necesitan Sheets pasan ``Servicios``."""
    if isinstance(svc_o_user_id, Servicios):
        identidad = svc_o_user_id.sheets
    else:
        user_id = svc_o_user_id

        async def _actualizar_estado_movimiento(id_mov, estado, **kwargs):
            store = DetectedMovementsStore(DATABASE_URL)
            try:
                return await store.actualizar_estado(
                    user_id, str(id_mov), estado, kwargs.get("ledger_pendiente"))
            finally:
                await store.close()

        identidad = SimpleNamespace(
            _detected_movements_user_id=user_id,
            actualizar_estado_movimiento=_actualizar_estado_movimiento,
            limpiar_numero=limpiar_numero,
            actualizar_categoria_diccionario_bot=actualizar_categoria_diccionario,
            borrar_palabra_diccionario_bot=borrar_palabra_diccionario,
        )
    return {
        "cambios": await cargar_cambios(identidad),
        "sheets_service": identidad,
        "diccionario_bot": {},
    }


# claude no tiene estado por-usuario (wrapper sin memoria sobre la API de
# Anthropic) -- se queda global, a diferencia de sheets/dashboard/pagos/
# proyeccion_visual de arriba, que son por-usuario (ver Servicios).
claude = ClaudeService()

# H4 (auditoría 7-sep-26): _cron_scheduler y el singleton de Telegram vivían
# en main.py -- se movieron acá para que webapp/backend/cron.py (los 4 jobs
# de Cloud Scheduler) usen la MISMA instancia sin import circular. Jobs
# internos para Cloud Scheduler, no usan require_auth -- el único
# credential aceptado es X-Cron-Secret == CRON_SECRET (ver
# webapp/backend/cron.py::_verificar_cron_secret).
_cron_scheduler = SchedulerService(
    _servicios_de(_config_de(None)).sheets,
    movimientos_notifier=MovimientosNotifier(_servicios_de(_config_de(None)).sheets),
    bcra_service=BCRAService(),
    claude_service=claude,
)

# Reducción del bot a único avisador de consumos (20-oct-26): el bot ya no
# tiene Application ni handlers (no hay updates entrantes que procesar,
# ver Skills/fincheck-arquitectura/SKILL.md) -- los crons de Cloud Scheduler
# solo necesitan un `telegram.Bot` de salida para avisar, mismo patrón ya
# probado en producción por services/alertas_conexion.py::avisar_standalone.
# Un `Bot` no abre conexión en el constructor (lazy, en la primera request),
# así que no hace falta initialize()/shutdown() ni lock.
# httpx/httpcore loguean en INFO la URL completa de cada request, y la URL
# de la API de Telegram lleva el token (/bot<TOKEN>/method) -- mismo guard
# que tenía main.py (hoy código muerto en producción, pendiente de borrar
# tras la reducción del bot, ver tests/test_main_logging.py). Hoy no hay
# fuga real porque nada en la webapp sube el logger raíz a INFO, pero esa
# ausencia es implícita; este es el proceso real que construye el `Bot` y
# llama a la API de Telegram en producción, así que el guard explícito va
# acá, no atado a un módulo que ya no corre (auditoría de cobertura
# 21-oct-26, ver tests/test_servicios_webapp.py).
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

_telegram_bot: Bot | None = None


async def telegram_bot() -> Bot:
    global _telegram_bot
    if _telegram_bot is None:
        _telegram_bot = Bot(token=TELEGRAM_TOKEN)
    return _telegram_bot


# H4 (auditoría 7-sep-26, sexta tajada): vivía en main.py -- se movió acá
# porque /api/estado-operativo (que sigue en main.py) y las rutas de
# webapp/backend/pdf_import.py comparten el mismo singleton de jobs.
_pdf_jobs = None


def _pdf_jobs_store():
    global _pdf_jobs
    habilitado = all((
        PDF_IMPORT_BUCKET, PDF_IMPORT_TASK_QUEUE, PDF_IMPORT_TASK_LOCATION,
        PDF_IMPORT_TASK_PROJECT, PDF_IMPORT_WORKER_URL, PDF_IMPORT_TASK_SECRET,
    ))
    if not habilitado:
        return None
    if _pdf_jobs is None:
        from services.pdf_import_jobs import PdfImportJobStore
        _pdf_jobs = PdfImportJobStore(
            bucket=PDF_IMPORT_BUCKET, project=PDF_IMPORT_TASK_PROJECT,
            location=PDF_IMPORT_TASK_LOCATION, queue=PDF_IMPORT_TASK_QUEUE,
            worker_url=PDF_IMPORT_WORKER_URL, task_secret=PDF_IMPORT_TASK_SECRET,
        )
    return _pdf_jobs
