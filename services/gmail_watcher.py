# services/gmail_watcher.py
"""Funciones puras de detección/parseo de mails del BNA (Visa / Mastercard /
Transferencias) y de Santander, reusadas desde services/gmail_watcher_webapp.py
(el camino vigente, Postgres-first, sin Telegram -- ver ese archivo).

1-sep-26: la clase `GmailBNAWatcher` que vivía acá (notificaba por Telegram
con botones "Cargar"/"Ignorar"/"Otra categoría") quedó huérfana desde el
25-ago-26 ("bot solo informativo", ver Skills/fincheck-arquitectura/SKILL.md)
-- su único caller, el registro del watcher en main.py, se sacó ese día y
nadie lo notó durante una semana. Se borró junto con sus tests dedicados
(tests/test_gmail_watcher_transferencia.py y
tests/test_watchers_olvidar_visto.py, borrado del todo el 3-dic-26). El chequeo periódico de mails del BNA
hoy es informativo (`services/movimientos_notifier.py::MovimientosNotifier`,
registrado en `services/scheduler.py`) -- avisa por Telegram en texto plano,
la aceptación real pasa por la webapp (Registros), no por botones acá.
"""

import calendar
import logging
from datetime import date, datetime, timedelta

from finance.utils import MESES
from finance.bna_parser import (
    html_a_texto,
    REMITENTE_VISA,
    REMITENTE_MASTER,
    REMITENTE_TRANSFERENCIA,
    REMITENTE_TRANSFERENCIA_NUEVA,
)

logger = logging.getLogger(__name__)


class ConexionGmailRota(Exception):
    """Falló el listado de mensajes de Gmail (401/403/quota/red) -- no
    "no hay mails nuevos". Bug real (1-sep-26, hallado por Codex):
    _paginar_y_extraer atrapaba esto y devolvía [], indistinguible de una
    corrida sin novedades -- se dejaba de detectar TODO para ese usuario
    (BNA y Santander), sin ningún aviso, y el error quedaba solo en un
    log. Separada en su propia excepción para que services/scheduler.py
    la distinga de un error genérico y marque la conexión rota.

    Desde el 4-dic-26 sólo para errores de permiso (401, 403 que no sea de
    cuota, refresh_token muerto); lo momentáneo levanta ErrorTransitorioGmail."""


class ErrorTransitorioGmail(Exception):
    """Gmail falló por algo momentáneo (5xx, cuota/429, red). No marca la
    conexión rota: el próximo cron reintenta (mismo incidente que MP,
    30-nov-26: una falla puntual desconectaba la cuenta para siempre)."""


_RAZONES_CUOTA_GMAIL = ("ratelimitexceeded", "userratelimitexceeded", "quotaexceeded")


def _es_error_de_permiso_gmail(exc: Exception) -> bool:
    """True sólo si el token/permiso ya no sirve; False si es momentáneo."""
    from google.auth.exceptions import RefreshError
    from googleapiclient.errors import HttpError
    if isinstance(exc, RefreshError):
        return True
    if isinstance(exc, HttpError):
        status = getattr(exc.resp, "status", None)
        if status == 401:
            return True
        if status == 403:
            detalle = str(exc).lower().replace(" ", "")
            return not any(r in detalle for r in _RAZONES_CUOTA_GMAIL)
    return False
CIERRE_DB_TIMEOUT_SECONDS = 3.0

# Ventana de búsqueda: no hace falta escanear toda la casilla, con los
# últimos N días alcanza y sobra (el watcher corre cada minuto). Ampliada de
# 3 a 15 (jul-24): con 3 días, un mail válido y parseable se pierde para
# siempre si el bot está caído más de 3 días seguidos — no hay catch-up más
# allá de la ventana. Ampliada de 15 a 30 (jul-26): con 15 días, sacar un id
# de bna_vistos.json (recuperación de MOVIMIENTOS DETECTADOS, ver main.py)
# no alcanzaba para que el watcher lo re-encontrara si tenía más de 15 días
# — el query de búsqueda ni lo miraba. 30 días también es el corte que
# Martin eligió para qué tan atrás vale la pena trackear. bna_vistos.json
# ya filtra lo repetido, así que agrandar la ventana no reprocesa nada ya
# notificado, solo evita perder lo nuevo si el bot estuvo un tiempo sin
# correr (o recuperar algo más viejo a propósito).
DIAS_VENTANA_BUSQUEDA = 30


# ── Funciones de módulo (jul-31): extraídas de GmailBNAWatcher para poder
# reusarlas desde services/gmail_watcher_webapp.py (usuarios secundarios,
# sin Telegram) sin duplicar el parsing de mails -- mismo criterio que ya
# se usó para MercadoPagoService.clasificar_movimiento (una sola fuente de
# verdad, compartida entre el bot y la webapp). No dependen de ninguna
# instancia: reciben el `service` de Gmail y la lista de `vistos` como
# parámetros explícitos en vez de leerlos de `self`.

def _extraer_texto(payload) -> str:
    """Busca el primer part text/html (o text/plain como fallback) y lo decodifica."""
    import base64

    def _decode(data):
        return base64.urlsafe_b64decode(data.encode("UTF-8")).decode("utf-8", errors="ignore")

    def _buscar(parts, mime_target):
        for p in parts:
            if p.get("mimeType") == mime_target and p.get("body", {}).get("data"):
                return _decode(p["body"]["data"])
            if p.get("parts"):
                r = _buscar(p["parts"], mime_target)
                if r:
                    return r
        return None

    if payload.get("body", {}).get("data"):
        data = _decode(payload["body"]["data"])
        return html_a_texto(data) if payload.get("mimeType") == "text/html" else data

    parts = payload.get("parts", [])
    html = _buscar(parts, "text/html")
    if html:
        return html_a_texto(html)
    plano = _buscar(parts, "text/plain")
    return plano or ""


def _remitente_efectivo(remitente_header: str, texto_body: str) -> str:
    """Si el remitente real (header From) ya es uno de los 3 conocidos,
    se usa tal cual. Si no (ej. reenviado a mano desde otra cuenta —
    antes los mails de Mastercard llegaban a otro correo), busca la
    dirección del banco DENTRO del cuerpo: los reenvíos normales
    (Gmail/Outlook/etc.) incluyen 'De: alertas@...' como texto plano
    en el bloque de "mensaje reenviado", aunque el header From real
    ahora sea el de quien reenvió."""
    header_l = (remitente_header or "").lower()
    for addr in (REMITENTE_VISA, REMITENTE_MASTER, REMITENTE_TRANSFERENCIA, REMITENTE_TRANSFERENCIA_NUEVA):
        if addr in header_l:
            return remitente_header
    texto_l = (texto_body or "").lower()
    for addr in (REMITENTE_VISA, REMITENTE_MASTER, REMITENTE_TRANSFERENCIA, REMITENTE_TRANSFERENCIA_NUEVA):
        if addr in texto_l:
            return addr  # se usa la dirección encontrada en el cuerpo como remitente "efectivo"
    return remitente_header  # nada encontrado -> clasificar_mail va a dar None, como antes


def _paginar_y_extraer(service, vistos, query: str):
    """Devuelve [(msg_id, remitente, asunto, texto_plano), ...] para los ids
    no vistos que matcheen `query`. Factor común (ago-3) entre
    buscar_mensajes_bna y buscar_mensajes_santander -- pagina la búsqueda,
    lee cada mensaje y extrae headers/texto, sin ninguna lógica de
    reenvío (eso lo agrega el caller si le hace falta, ver
    _remitente_efectivo más abajo, específico de BNA)."""
    resultados = []
    ids = []
    try:
        # Paginado (jul-26): sin esto, maxResults=50 SIN nextPageToken
        # cortaba en los 50 más recientes — con ventana ancha (30 días)
        # y suficiente volumen de mails, un mail más viejo dentro de la
        # ventana pero fuera del top-50 quedaba invisible para siempre,
        # aunque no estuviera en vistos (confirmado en vivo: 106 mails
        # en 30 días, 15 recuperados de MOVIMIENTOS DETECTADOS nunca
        # aparecían porque no entraban en los primeros 50).
        page_token = None
        while True:
            resp = service.users().messages().list(
                userId="me", q=query, maxResults=100, pageToken=page_token
            ).execute()
            ids.extend(m["id"] for m in resp.get("messages", []))
            page_token = resp.get("nextPageToken")
            if not page_token:
                break
    except Exception as e:
        if _es_error_de_permiso_gmail(e):
            raise ConexionGmailRota(f"No pude listar mensajes de Gmail: {type(e).__name__}") from e
        raise ErrorTransitorioGmail(f"Falla momentánea al listar Gmail: {type(e).__name__}") from e

    for mid in ids:
        if mid in vistos:
            continue
        try:
            msg = service.users().messages().get(userId="me", id=mid, format="full").execute()
        except Exception as e:
            logger.warning(f"_paginar_y_extraer: no pude leer el mensaje {mid}: {e}")
            continue

        headers = {h["name"].lower(): h["value"] for h in msg["payload"].get("headers", [])}
        remitente = headers.get("from", "")
        asunto = headers.get("subject", "")
        texto = _extraer_texto(msg["payload"])
        resultados.append((mid, remitente, asunto, texto))

    return resultados


def buscar_mensajes_bna(service, vistos, dias_ventana: int = DIAS_VENTANA_BUSQUEDA):
    """Devuelve [(msg_id, remitente_efectivo, asunto, texto_plano), ...]
    para los últimos `dias_ventana` días, filtrando por los 3 remitentes —
    directos O reenviados (ver _remitente_efectivo). `vistos` es cualquier
    contenedor con soporte a `in` (lista o set) -- los ids ya vistos ni
    siquiera se leen con `.get()`, para no gastar cuota de la API de más."""
    desde = (date.today() - timedelta(days=dias_ventana)).strftime("%Y/%m/%d")
    # Además de from:, se busca la dirección como texto plano (sin
    # prefijo) para matchear reenvíos, donde Gmail indexa el cuerpo
    # citado ("De: alertas@...") aunque el remitente real sea otro.
    query = (
        f"after:{desde} ("
        f"from:{REMITENTE_VISA} OR from:{REMITENTE_MASTER} OR from:{REMITENTE_TRANSFERENCIA} OR from:{REMITENTE_TRANSFERENCIA_NUEVA}"
        f' OR "{REMITENTE_VISA}" OR "{REMITENTE_MASTER}" OR "{REMITENTE_TRANSFERENCIA}" OR "{REMITENTE_TRANSFERENCIA_NUEVA}"'
        f")"
    )
    resultados = []
    for mid, remitente, asunto, texto in _paginar_y_extraer(service, vistos, query):
        remitente_efectivo = _remitente_efectivo(remitente, texto)
        if remitente_efectivo != remitente:
            logger.info(f"buscar_mensajes_bna: mail {mid} parece reenviado — "
                        f"remitente real '{remitente}', detectado en cuerpo: '{remitente_efectivo}'.")
        resultados.append((mid, remitente_efectivo, asunto, texto))

    return resultados


def buscar_mensajes_santander(service, vistos, dias_ventana: int = DIAS_VENTANA_BUSQUEDA):
    """Mismo esqueleto que buscar_mensajes_bna (ago-3, mails de Dani) pero
    sin detección de reenvío -- no hay caso conocido de forwarding para
    estos mails (Dani los recibe directo en su propia casilla), a
    diferencia del Mastercard de Martín que históricamente sí llegaba
    reenviado desde otra cuenta."""
    from finance.santander_parser import REMITENTE_SANTANDER

    desde = (date.today() - timedelta(days=dias_ventana)).strftime("%Y/%m/%d")
    query = f"after:{desde} from:{REMITENTE_SANTANDER}"
    return _paginar_y_extraer(service, vistos, query)


def corregir_anio_mail(fecha_str: str, hoy: date | None = None) -> str:
    """A veces el mail del banco trae mal el año de la transacción (año - 1,
    ej. "03/09/2025" en un mail que llegó en septiembre de 2026) -- bug real
    confirmado 4-sep-26 en BNA, 7 movimientos con año -1 respecto a cuándo
    llegó el mail (occurred_on vs created_at en detected_movements).

    buscar_mensajes_bna/buscar_mensajes_santander ya garantizan que el mail
    llegó dentro de DIAS_VENTANA_BUSQUEDA (30 días, ver query `after:`), así
    que una fecha de transacción más vieja que eso es imposible salvo por
    este bug -- no hace falta el asunto de recepción real del mail, alcanza
    con comparar contra hoy y sumar 1 año."""
    hoy = hoy or date.today()
    try:
        fecha_dt = datetime.strptime(fecha_str, "%d/%m/%Y").date()
    except ValueError:
        return fecha_str
    limite = hoy - timedelta(days=DIAS_VENTANA_BUSQUEDA + 10)
    if fecha_dt >= limite:
        return fecha_str
    try:
        corregida = fecha_dt.replace(year=fecha_dt.year + 1)
    except ValueError:  # 29/feb en año no bisiesto
        return fecha_str
    if not (limite <= corregida <= hoy + timedelta(days=1)):
        return fecha_str  # la corrección tampoco cae en rango razonable, no tocar
    return corregida.strftime("%d/%m/%Y")


def proyectar_cierre(ultimo_cierre: date | None, fecha_consumo: date) -> date | None:
    """Primer cierre estimado >= fecha_consumo, sumando meses al último cierre
    conocido (mismo día, recortado al fin de mes). Aproximación: el día real
    varía unos días; el PDF real corrige el mes cuando llega."""
    if not ultimo_cierre:
        return None
    n = 0
    while True:
        n += 1
        total = ultimo_cierre.year * 12 + (ultimo_cierre.month - 1) + n
        anio, mes0 = divmod(total, 12)
        dia = min(ultimo_cierre.day, calendar.monthrange(anio, mes0 + 1)[1])
        candidato = date(anio, mes0 + 1, dia)
        if candidato >= fecha_consumo:
            return candidato


def redes_de_tarjeta(tarjeta: str) -> list[str]:
    """Redes canónicas (`cards.network`) para el texto de tarjeta que llega.
    El mail de Santander trae un label libre ("Santander Visa Crédito") que no
    coincide con la red guardada ("VISA"): consultarlo tal cual no encuentra
    cierres y el consumo caía al mes calendario (auditoría 30-sep-26)."""
    t = tarjeta.upper()
    if "MASTER" in t or t == "MC":
        return ["MASTER", "MASTERCARD", "MC"]
    if "AMEX" in t or "AMERICAN" in t:
        return ["AMEX", "AMERICAN EXPRESS"]
    if "VISA" in t:
        return ["VISA"]
    return [t]


async def _cierre_del_ciclo(store, user_id: str, redes: list[str], fecha_consumo: date):
    """(cierre del resumen que contiene el consumo, cierre real del que sale
    el desfase al vencimiento). Cierre de un resumen ya cargado, o el PRÓXIMO
    cierre que imprimió el último PDF (migración 0066); si todavía no se cargó
    el resumen del ciclo, se proyecta desde el último cierre conocido (mismo
    día cada mes) en vez de caer al mes calendario, que ignora el corte."""
    import asyncio
    fecha_cierre = await asyncio.wait_for(
        store.proximo_cierre_tarjeta(user_id, redes, fecha_consumo),
        timeout=CIERRE_DB_TIMEOUT_SECONDS,
    )
    if fecha_cierre:
        return fecha_cierre, fecha_cierre
    ultimo = await asyncio.wait_for(
        store.ultimo_cierre_tarjeta(user_id, redes, fecha_consumo),
        timeout=CIERRE_DB_TIMEOUT_SECONDS,
    )
    return proyectar_cierre(ultimo, fecha_consumo), ultimo


async def periodo_compartido_tarjeta(
    database_url: str, user_id: str, tarjeta: str, fecha_consumo: date,
) -> str | None:
    """Período de Compartido ("nov-26") de un consumo de tarjeta: el mes en
    que CIERRA su resumen -- mismo corte que Mis Finanzas (mes_imputado_bna),
    que en cambio lo rotula por el mes de vencimiento. Pedido de Martin
    (30-nov-26): ellos ya movían a mano al mes siguiente lo comprado después
    del cierre. None si no hay cierre conocido ni proyectable (el caller cae
    al mes calendario de la compra)."""
    from finance.ledger_periodos import fecha_a_periodo
    from services.resumen_db import ResumenStore
    store = ResumenStore(database_url)
    try:
        cierre, _ = await _cierre_del_ciclo(store, user_id, redes_de_tarjeta(tarjeta), fecha_consumo)
    except Exception as e:
        logger.warning(f"No pude leer el cierre de {tarjeta} para Compartido: {e}")
        return None
    finally:
        await store.close()
    return fecha_a_periodo(cierre) if cierre else None


async def mes_imputado_bna(sheets_service, tarjeta: str, fecha_consumo: date) -> str:
    """A qué mes de RESUMEN (bucket) corresponde un consumo, según el
    PRÓXIMO cierre de esa tarjeta (columna fecha_cierre de VENCIMIENTOS,
    fecha real desde julio 2026 — no hace falta parsear texto).

    Convención del proyecto: el bucket es el mes de VENCIMIENTO del resumen.
    Lo habitual es que venza al mes siguiente del cierre (cierre en julio ->
    bucket agosto), pero no siempre: la Visa de Dani cierra el 1-oct y vence
    el 9-oct (mismo mes). Por eso el desfase cierre->vencimiento sale del
    `due_date` real del resumen (`vencimiento_de_cierre`; en una proyección,
    el del último cierre conocido) y solo si no hay uno coherente se asume 1
    mes. Un consumo hasta el próximo cierre inclusive entra en ESE ciclo
    (bucket = mes del cierre + desfase); posterior a ese cierre, cae un ciclo
    más adelante (+1 mes más).

    Extraída a función de módulo (jul-31) para reusarla desde
    gmail_watcher_webapp.py contra el `sheets_service` (y su propia hoja
    VENCIMIENTOS) de un usuario secundario -- mismo criterio que
    buscar_mensajes_bna más arriba.

    Cacheado vía leer_valores_cacheados (24-ago-26): antes leía VENCIMIENTOS
    fresca en cada llamada -- el importador de PDF la llama una vez por
    resumen (services/pdf_estado_cuenta.py::_mes_bucket_bna), y sumada al
    resto de lecturas por consumo de la misma request agotaba la cuota de
    Sheets (bug real). Reconstruye a mano el formato de get_all_records()
    (lista de dicts, cabecera como claves) a partir de get_all_values()
    porque leer_valores_cacheados solo envuelve esa segunda."""
    def _fallback():
        # Sin VENCIMIENTOS: mes calendario siguiente (aproximación cruda,
        # no considera si el consumo ya pasó el cierre real).
        total = fecha_consumo.year * 12 + (fecha_consumo.month - 1) + 1
        a, m = divmod(total, 12)
        return f"{MESES[m]}-{str(a)[2:]}"

    database_url = getattr(sheets_service, "_database_url", None)
    user_id = getattr(sheets_service, "_detected_movements_user_id", None)
    if not database_url or not user_id:
        logger.warning("No hay contexto Postgres para calcular mes imputado; uso fallback calendario.")
        return _fallback()
    # Meses entre el cierre y el vencimiento del resumen (0 si vence el mismo
    # mes del cierre, ej. cierre 1-oct vence 9-oct). Sin vencimiento real
    # conocido sigue el criterio de siempre: vence al mes siguiente.
    meses_cierre_a_vencimiento = 1
    try:
        import asyncio
        from services.resumen_db import ResumenStore
        store = ResumenStore(database_url)
        try:
            redes = redes_de_tarjeta(tarjeta)
            fecha_cierre, cierre_con_vencimiento = await _cierre_del_ciclo(
                store, user_id, redes, fecha_consumo)
            if cierre_con_vencimiento and hasattr(store, "vencimiento_de_cierre"):
                try:
                    vencimiento = await asyncio.wait_for(
                        store.vencimiento_de_cierre(user_id, redes, cierre_con_vencimiento),
                        timeout=CIERRE_DB_TIMEOUT_SECONDS,
                    )
                except Exception as e:  # sin vencimiento se conserva el +1 de siempre
                    logger.warning(f"No pude leer el vencimiento del resumen: {e}")
                    vencimiento = None
                if vencimiento:
                    meses_cierre_a_vencimiento = (
                        (vencimiento.year * 12 + vencimiento.month)
                        - (cierre_con_vencimiento.year * 12 + cierre_con_vencimiento.month))
        finally:
            await store.close()
    except Exception as e:
        logger.warning(f"No pude leer cierres Postgres para calcular mes imputado: {e}")
        fecha_cierre = None
    if not fecha_cierre:
        return _fallback()

    offset = meses_cierre_a_vencimiento + (0 if fecha_consumo <= fecha_cierre else 1)
    total = fecha_cierre.year * 12 + (fecha_cierre.month - 1) + offset
    a, m = divmod(total, 12)
    return f"{MESES[m]}-{str(a)[2:]}"

