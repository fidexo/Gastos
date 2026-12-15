# services/mp_watcher_webapp.py
"""Detección de movimientos nuevos de Mercado Pago para un usuario
secundario de la webapp (ej. Dani, jul-30 -- Fase B del rediseño de
conexiones propias), SIN Telegram.

El viejo `services/mp_watcher.py::MPWatcher` (watcher local de Martin,
BORRADO el 3-dic-26 junto con el bot local) estaba acoplado al bot: mandaba
mensajes con botones y guardaba "pendientes" en memoria del proceso. Desde
entonces este módulo, vía el cron `sync_mp_secundarios_job`, es el único
detector de Mercado Pago, también para Martin. Un usuario secundario
no tiene chat de Telegram propio (decisión de Martin, jul-30: todo vive en
la webapp) -- este módulo hace SOLO la mitad "detectar + clasificar +
escribir en fincheck.detected_movements" (PENDIENTE) del mismo trabajo,
reusando las mismas piezas de bajo nivel (MercadoPagoService, ClaudeService)
sin ninguna de las partes de Telegram.

Dependencias inyectadas: `sheets_service` es en realidad un objeto con la
interfaz de services/scheduler.py::WatcherPostgresContext (usuarios
secundarios; registra vía DetectedMovementsStore -> fincheck.detected_movements)
o el SheetsService de Martin (token fijo; delega en el mismo store). Los
"vistos" durables viven en fincheck.watcher_seen_items (WatcherSeenStore,
services/watcher_seen_db.py). `vistos_path` es solo un adaptador JSON
temporal (helpers de services/vistos_store.py): services/scheduler.py::
_detectar_con_vistos lo hidrata desde Postgres, llama a este detector y lo
borra al terminar, incluso si falla.

Se llama desde services/scheduler.py::sync_mp_secundarios_job, una vez por
cada owner con conexión OAuth de MP activa en fincheck.oauth_connections
(leer_conexion de WatcherPostgresContext) y para la cuenta de Martin por
MP_ACCESS_TOKEN."""
import logging

from services.claude import ClaudeService
from services.mercadopago import MercadoPagoService
from services.sheets import SheetsService
from services.vistos_store import cargar_vistos, guardar_vistos, es_primera_corrida

logger = logging.getLogger(__name__)


class ConexionMPRota(Exception):
    """MercadoPagoService.ultimos_pagos devolvió None -- MP rechazó el token
    (401/403), no "sin pagos". Una caída momentánea de MP (5xx, red) NO llega
    acá: levanta ErrorTransitorioMP (incidente 30-nov-26).
    Bug real (1-sep-26, hallado por Codex): el caller de acá abajo hacía
    `if not pagos: return 0`, que trata None y [] igual -- una falla de la
    API quedaba indistinguible de "no hay pagos nuevos", sin ningún aviso.
    Se separa en una excepción propia para que services/scheduler.py la
    distinga de un error genérico (Sheet inalcanzable, etc.) y marque la
    conexión rota en vez de solo loguear."""


async def detectar_movimientos_pendientes(
    mp_service: MercadoPagoService,
    sheets_service: SheetsService,
    claude_service: ClaudeService,
    diccionario_bot: dict,
    vistos_path: str,
    avisar_telegram: bool = False,
    baseline_si_no_hay_vistos: bool = False,
) -> int:
    """Detecta pagos nuevos de MP, los clasifica y los deja en PENDIENTE en
    fincheck.detected_movements vía `sheets_service`. Por defecto no pide aviso;
    Martin puede activar `avisar_telegram` y el notificador del cron lo
    entrega después de persistir, sin acoplar este detector a Telegram.

    Sin baseline silencioso en la primera corrida (a diferencia del
    watcher de Martin, mp_vistos.json) -- un usuario secundario que RECIÉN
    conecta MP espera ver su historial reciente como pendiente, no que se
    descarte en silencio (mismo criterio y mismo incidente real, ago-13,
    ver gmail_watcher_webapp.py y Skills/bna-gmail-watcher/SKILL.md).
    registrar_movimiento_detectado es un upsert idempotente en Postgres
    (constraint de duplicados de fincheck.detected_movements), así que
    procesar el historial completo desde la primera corrida no duplica.
    `baseline_si_no_hay_vistos`: para una cuenta que YA venía siendo vigilada
    por otro camino (Martin: el MPWatcher local, hoy borrado, + historial
    cargado antes), una
    lista de vistos vacía no significa "recién conecta" sino "este camino
    nunca corrió". Con el flag, esa primera pasada solo marca los pagos
    actuales como vistos, sin registrarlos ni avisar. Incidente real
    (1-oct-26): la primera pasada del cron para Martin registró 70 pagos
    viejos como pendientes y le mandó 70 avisos de Telegram.
    Devuelve cuántos movimientos nuevos quedaron pendientes."""
    vistos = cargar_vistos(vistos_path, es_primera_corrida(vistos_path))

    pagos = await mp_service.ultimos_pagos(100)
    if pagos is None:
        raise ConexionMPRota("Mercado Pago rechazó el token al listar los últimos pagos.")
    if not pagos:
        return 0

    if baseline_si_no_hay_vistos and not vistos:
        guardar_vistos(vistos_path, [str(p["id"]) for p in pagos])
        logger.info("mp_watcher_webapp: baseline inicial con %s pagos, sin registrar.", len(pagos))
        return 0

    vistos_set = set(vistos)
    nuevos = [p for p in pagos if str(p["id"]) not in vistos_set and p.get("estado") == "approved"]

    n_pendientes = 0
    for pago in reversed(nuevos):  # del más viejo al más nuevo
        pid = str(pago["id"])
        tipo = mp_service.clasificar_movimiento(pago)

        if tipo == "ignorar":
            vistos.append(pid)
            continue

        fecha_real = str(pago.get("fecha", ""))[:10]
        categoria = None
        try:
            if tipo in ("recibida", "enviada"):
                # Mismo detalle que ya ve Martin por Telegram (_notificar_transferencia,
                # mp_watcher.py) -- el `description` crudo de MP para transferencias
                # P2P es casi siempre un genérico sin sentido ("Varios"), no vale la
                # pena mostrarlo. "recibida" sí puede traer el email de quien pagó,
                # pero SOLO cuando la API realmente lo expone (money_transfer P2P) --
                # por CVU/alias (account_fund) el payer siempre es uno mismo, ver
                # MercadoPagoService.remitente_transferencia. "enviada" nunca lo
                # trae -- confirmado contra la API real (jul-30): MP no expone el
                # destinatario cuando vos sos quien envía (collector_id/payer_id ya
                # vienen null, ver clasificar_movimiento), ni en el payload completo
                # del pago (todo lo identificable ahí también es null) -- no es una
                # limitación nuestra, es de MP.
                monto = pago.get("monto", 0)
                if tipo == "recibida":
                    quien = mp_service.remitente_transferencia(pago) or ""
                    # detalle = quien a secas (no una oración), mismo formato
                    # que ya usa mp_watcher.py -- necesario para que el
                    # diccionario aprendido por un canal sirva en el otro
                    # (ago-11, caso real de Martin: categorizó una
                    # transferencia y la siguiente de la misma persona no
                    # venía sugerida). También es la clave que se clasifica
                    # acá abajo, igual que un gasto -- si ya se aprendió
                    # esta persona, sugiere la categoría en vez de dejarla
                    # en blanco.
                    detalle = quien or "Transferencia recibida"
                    if quien:
                        try:
                            res = await claude_service.clasificar_gasto(
                                quien, diccionario_bot=diccionario_bot, sheets_service=sheets_service)
                            categoria = res.get("categoria")
                        except Exception as e:
                            logger.warning(f"mp_watcher_webapp: no pude clasificar transferencia de '{quien}': {e}")
                else:
                    detalle = "Transferencia enviada"
            else:  # gasto
                desc = pago.get("descripcion", "Sin descripción")
                monto = pago.get("monto", 0)
                try:
                    res = await claude_service.clasificar_gasto(
                        desc, diccionario_bot=diccionario_bot, sheets_service=sheets_service)
                    categoria = res.get("categoria")
                except Exception as e:
                    logger.warning(f"mp_watcher_webapp: no pude clasificar '{desc}': {e}")
                    categoria = None
                detalle = f"{desc}" + (f" ({categoria})" if categoria else "")

            registrar_kwargs = {
                "fecha_real": fecha_real,
                "categoria_sugerida": categoria or "",
            }
            if avisar_telegram:
                registrar_kwargs["avisar_telegram"] = True
            await sheets_service.registrar_movimiento_detectado(
                "MP", pid, tipo, detalle, monto, **registrar_kwargs)
            n_pendientes += 1
            vistos.append(pid)
        except Exception as e:
            logger.error(f"mp_watcher_webapp: no pude registrar {pid}, se reintenta en la próxima pasada: {e}")

    guardar_vistos(vistos_path, vistos)
    return n_pendientes
