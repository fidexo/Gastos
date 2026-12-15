# services/cambios.py
"""Pila de cambios reversibles (historial de /deshacer) -- vive en
fincheck.pending_changes (Postgres, migración 0043), no en Sheets ni en un
archivo local (3-sep-26; antes de eso vivió en la hoja CAMBIOS_PENDIENTES,
ver git log para ese diseño).

push_cambio/replace_top_cambio/pop_cambio/cargar_cambios son async (hacen
red real contra Postgres) -- cualquier call site nuevo necesita `await` y
vivir dentro de una función `async def`. peek_cambio queda sync a propósito,
porque solo lee el cache en memoria de bot_data["cambios"], nunca toca la
base -- no tiene sentido pagar latencia de red para un "mirar la cima sin
sacarla".

push_cambio sigue actualizando bot_data["cambios"] en memoria de forma
optimista (siempre es seguro sumar, nunca pisa nada). replace_top_cambio y
pop_cambio -- las operaciones DESTRUCTIVAS -- releen el estado real (con
SELECT ... FOR UPDATE, ver services/pending_changes_db.py) justo antes de
escribir y comparan el tope fresco con el cambio que el caller espera
operar: si difieren (otro proceso pusheó/sacó algo desde que el bot cacheó
su última vista), refrescan el cache y abortan en vez de tocar una acción
distinta -- ver HistorialCambioError. Sin esto, el bot podía quedarse con
bot_data["cambios"] desactualizado toda su vida útil (peek_cambio nunca
relee sola) y /deshacer terminar revirtiendo/pisando la acción equivocada
si la webapp escribió un cambio mientras tanto."""
import logging

from config import DATABASE_URL
from services.pending_changes_db import MAX_CAMBIOS, PendingChangesStore

logger = logging.getLogger(__name__)

MENSAJE_HISTORIAL_CAMBIO = (
    "El historial cambió mientras tanto, no encontré la acción que ibas a "
    "deshacer o modificar -- volvé a intentarlo."
)


class HistorialCambioError(RuntimeError):
    """El tope real ya no es el que el caller esperaba operar."""


def _user_id_de(sheets_service) -> str:
    user_id = getattr(sheets_service, "_detected_movements_user_id", None)
    if not user_id:
        raise RuntimeError("sheets_service sin detected_movements_user_id -- no puedo resolver la pila de deshacer.")
    return user_id


async def cargar_cambios(sheets_service) -> list:
    store = PendingChangesStore(DATABASE_URL)
    try:
        return await store.cargar(_user_id_de(sheets_service))
    finally:
        await store.close()


async def push_cambio(
    bot_data: dict, cambio: dict, grupo: str = None, idempotency_key: str = None,
) -> None:
    """grupo (opcional): si dos+ cambios comparten el mismo grupo, un solo
    /deshacer (sin número) los revierte a TODOS juntos como una unidad —
    para acciones que generan más de una escritura (ej. aprender una
    palabra nueva del diccionario + guardar el gasto que la disparó).

    idempotency_key (opcional, migración 0060): permite llamar a push_cambio
    más de una vez para la misma acción (ej. un reintento tras una falla
    parcial) sin duplicar la entrada -- Postgres es quien decide si ya
    existe, no el caller. bot_data["cambios"] se sincroniza con lo que
    Postgres realmente tiene (auditoría 16-sep-26: antes se sumaba en
    memoria ANTES de escribir, así que un push fallido dejaba el cache
    creyendo que había una entrada que nunca se persistió)."""
    sheets_service = bot_data["sheets_service"]
    if grupo:
        cambio = {**cambio, "_grupo": grupo}
    store = PendingChangesStore(DATABASE_URL)
    try:
        cambios = await store.push(_user_id_de(sheets_service), cambio, idempotency_key=idempotency_key)
    finally:
        await store.close()
    bot_data["cambios"] = cambios[-MAX_CAMBIOS:]


async def replace_top_cambio(bot_data: dict, cambio: dict, esperado: dict | None = None) -> None:
    """Para 'Modificar': el último cambio sigue siendo el mismo gasto, actualizado."""
    sheets_service = bot_data["sheets_service"]
    if esperado is None:
        esperado = peek_cambio(bot_data)
    store = PendingChangesStore(DATABASE_URL)
    try:
        cambios, ok = await store.replace_top(_user_id_de(sheets_service), esperado, cambio)
    finally:
        await store.close()
    bot_data["cambios"] = cambios
    if not ok:
        raise HistorialCambioError(MENSAJE_HISTORIAL_CAMBIO)


def peek_cambio(bot_data: dict):
    cambios = bot_data.get("cambios") or []
    return cambios[-1] if cambios else None


async def validar_top_cambio(bot_data: dict, esperado: dict) -> None:
    """Refresca el cache y exige que la base conserve el tope esperado."""
    cambios = await cargar_cambios(bot_data["sheets_service"])
    bot_data["cambios"] = cambios
    actual = cambios[-1] if cambios else None
    if actual != esperado:
        raise HistorialCambioError(MENSAJE_HISTORIAL_CAMBIO)


async def pop_cambio(bot_data: dict, esperado: dict | None = None):
    sheets_service = bot_data["sheets_service"]
    if esperado is None:
        esperado = peek_cambio(bot_data)
    if esperado is None:
        return None
    store = PendingChangesStore(DATABASE_URL)
    try:
        cambios, ok = await store.pop(_user_id_de(sheets_service), esperado)
    finally:
        await store.close()
    bot_data["cambios"] = cambios
    if not ok:
        raise HistorialCambioError(MENSAJE_HISTORIAL_CAMBIO)
    return esperado


async def revertir_estado_movimiento_asociado(bot_data: dict, cambio: dict) -> None:
    """Si el cambio deshecho venía de aceptar un movimiento detectado
    (gasto_bot o mail_bna con id_mov/id_mail, ver webapp/backend/
    main.py::aceptar_movimiento), devuelve ese movimiento a PENDIENTE en
    MOVIMIENTOS DETECTADOS.

    Bug real (ago-14): sin esto, deshacer un gasto aceptado por error lo
    borraba de GASTOS BOT/MAILS_BNA, pero el movimiento original quedaba
    CARGADO para siempre -- invisible en Registros/Movimientos pendientes,
    efectivamente perdido del todo aunque el /deshacer haya dicho "listo".
    Antes esto solo lo hacía el botón inline "↩️ Deshacer"
    (handlers/callbacks.py) y solo para mail_bna -- unificado acá para que
    /deshacer (bot y webapp) y el botón inline se comporten igual, y para
    que gasto_bot (aceptar desde Registros/MP/BNA transferencias) también
    quede cubierto, no solo mail_bna.

    Best-effort a propósito: si esto falla, no aborta el undo principal
    (el gasto ya se borró, que es lo importante) -- solo se loguea."""
    id_mov = cambio.get("id_mov") or cambio.get("id_mail")
    if not id_mov:
        return
    sheets_service = bot_data.get("sheets_service")
    if not sheets_service:
        return
    try:
        await sheets_service.actualizar_estado_movimiento(id_mov, "PENDIENTE")
    except Exception:
        logger.warning(f"No pude devolver a PENDIENTE el movimiento {id_mov} tras deshacer", exc_info=True)
