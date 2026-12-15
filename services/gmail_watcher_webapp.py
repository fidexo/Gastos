# services/gmail_watcher_webapp.py
"""Detección de mails de banco (BNA + Santander) para un usuario
secundario de la webapp (ej. Dani, jul-31 -- extensión de la conexión
propia de Registros, después de MP; Santander sumado ago-3, banco real de
Dani) SIN Telegram -- mismo espíritu que services/mp_watcher_webapp.py,
mismo "mitad del trabajo" (detectar + clasificar + dejar PENDIENTE en
MOVIMIENTOS DETECTADOS) sin la parte de Telegram de GmailBNAWatcher.

Reusa `buscar_mensajes_bna`/`buscar_mensajes_santander`/`mes_imputado_bna`
de services/gmail_watcher.py y `clasificar_mail`/`parsear` de
finance/bna_parser.py y finance/santander_parser.py -- ni un mail nuevo se
parsea con reglas propias, es EXACTAMENTE el mismo parsing que ya usan los
watchers del bot (BNA) o el que se armó para Santander a partir de mails
reales de Dani.

Se buscan AMBOS bancos en cada corrida, sin configuración por usuario: los
remitentes de BNA y Santander no se superponen, así que no hay ambigüedad
posible, y correr una búsqueda de más (vacía) para el usuario que no
corresponda es barato -- mismo criterio que evitó agregar un campo nuevo
a USUARIOS_WEBAPP para esto.

A diferencia de mp_watcher_webapp.py, acá el caller (scheduler) tiene que
pasar los `service` de la API de Gmail YA CONSTRUIDOS (build("gmail","v1",
credentials=...)) en vez de un objeto liviano tipo MercadoPagoService --
construirlos hace falta un access_token FRESCO en cada corrida (dura ~1
hora, mucho menos que el de MP), así que el refresh ya se hizo antes de
llamar acá (ver services/scheduler.py::sync_gmail_secundarios_job). DOS
objetos, uno por búsqueda (BNA/Santander) -- perfilado 9-sep-26, revisión
de Codex: comparten `credentials` pero no el mismo `service`/`httplib2.Http`,
que no es seguro de usar concurrentemente desde dos `asyncio.to_thread` a
la vez. `build()` es local (sin red) con las mismas `credentials`, así que
construir dos no cuesta nada extra."""
import logging
from datetime import datetime

from finance.bna_parser import (
    clasificar_mail as clasificar_mail_bna, parsear as parsear_bna, es_reversa, CUIT_COCOS_CAPITAL,
)
from finance.santander_parser import clasificar_mail as clasificar_mail_santander, parsear as parsear_santander
from services.alertas_conexion import avisar_standalone
from services.gmail_watcher import (
    buscar_mensajes_bna, buscar_mensajes_santander, mes_imputado_bna, corregir_anio_mail,
)
from services.vistos_store import cargar_vistos, guardar_vistos, es_primera_corrida

logger = logging.getLogger(__name__)


async def detectar_movimientos_pendientes(
    service_bna,
    service_santander,
    sheets_service,
    claude_service,
    diccionario_bot: dict,
    vistos_path: str,
    avisar_telegram: bool = False,
) -> int:
    """Detecta mails BNA/Santander nuevos, los clasifica y los deja en
    PENDIENTE en MOVIMIENTOS DETECTADOS de `sheets_service` -- ninguna
    notificación, eso lo resuelve la webapp (pestaña Registros).

    A diferencia del watcher de Martin (bna_vistos.json, baseline
    silencioso en la primera corrida -- tiene sentido ahí porque su
    inbox ya tenía años de historial cuando se armó el watcher), un
    usuario secundario que RECIÉN conecta Gmail espera ver su historial
    reciente como pendiente, no que se descarte en silencio (bug real,
    ago-13: Dani conectó Gmail, la primera corrida bajó los últimos 30
    días como "vistos" sin registrar ni un solo pendiente -- forzar la
    carga retroactiva a mano, en paralelo con el scheduler real, corrió
    filas hasta la columna 581 en MOVIMIENTOS DETECTADOS; ver Skills/
    bna-gmail-watcher/SKILL.md). registrar_movimiento_detectado ya tiene
    lock por spreadsheet (services/sheets.py, mismo incidente) que
    serializa esta corrida contra cualquier otra en paralelo para el
    mismo usuario, así que no hace falta blindarse con un baseline --
    con el lock ya no hay riesgo de corromper la hoja procesando el
    historial completo desde la primera corrida. Devuelve cuántos
    movimientos nuevos quedaron pendientes."""
    import asyncio

    vistos = cargar_vistos(vistos_path, es_primera_corrida(vistos_path))
    vistos_set = set(vistos)

    # Búsquedas independientes (remitentes distintos, ninguna muta vistos_set
    # ni nada compartido) -- perfilado 9-sep-26: se esperaban una detrás de
    # otra, pagando el listado+fetch de mensajes de Gmail dos veces seguidas
    # en vez de una sola vez en paralelo. Dos objetos `service` DISTINTOS a
    # propósito (revisión de Codex): comparten el mismo `httplib2.Http` no
    # thread-safe si se pasa uno solo a los dos `to_thread` -- dos requests
    # concurrentes sobre la misma conexión pueden pisarse o devolver
    # respuestas cruzadas. El caller (services/scheduler.py) ya construye
    # dos `service` con las mismas credenciales, es barato (sin red).
    mensajes_bna, mensajes_santander = await asyncio.gather(
        asyncio.to_thread(buscar_mensajes_bna, service_bna, vistos_set),
        asyncio.to_thread(buscar_mensajes_santander, service_santander, vistos_set),
    )
    if not mensajes_bna and not mensajes_santander:
        return 0

    # Compra + reversa del mismo consumo (BNA manda un mail aparte para
    # cada una) se anulan entre sí -- ninguna de las dos es un gasto real,
    # ver finance/bna_parser.py::es_reversa (pedido real de Martin, ago-17,
    # después de encontrar el par en Registros). Pre-pasada para contar
    # cuántas reversas hay por (comercio, monto) en este lote, antes de
    # decidir qué registrar.
    reversas_pendientes: dict = {}
    for _mid, _remitente, _asunto, _texto in mensajes_bna:
        _tipo_mail = clasificar_mail_bna(_remitente, _asunto)
        if _tipo_mail not in ("VISA", "MASTER"):
            continue
        _datos = parsear_bna(_tipo_mail, _texto)
        if not _datos or not es_reversa(_datos):
            continue
        _monto_total = sheets_service.limpiar_numero(_datos["monto_texto"])
        _cuotas = _datos.get("cuotas", 1)
        _monto = round(_monto_total / _cuotas) if _cuotas > 1 else _monto_total
        # tipo_mail + ultimos4 en la clave (18-sep-26, auditoría de Codex
        # sobre el fix de reversa cruzada): sin tipo_mail, una Visa y una
        # Mastercard del mismo comercio/importe en el mismo lote podían
        # anularse entre sí aunque la reversa real fuera de una sola de las
        # dos. ultimos4 además distingue dos tarjetas de la MISMA red. Si el
        # mail de reversa no trae últimos4 (algunos formatos no lo incluyen),
        # esta clave exacta simplemente no matchea y el caso cae al segundo
        # pase de abajo (contra pendientes ya persistidas), que sí tolera
        # last4 vacío de un solo lado -- no se pierde el caso, solo usa el
        # camino más lento.
        _clave = (_datos["comercio"].strip().upper(), _monto, _tipo_mail, _datos.get("ultimos4", ""))
        reversas_pendientes[_clave] = reversas_pendientes.get(_clave, 0) + 1

    n_pendientes = 0
    for mid, remitente, asunto, texto in mensajes_bna:
        tipo_mail = clasificar_mail_bna(remitente, asunto)
        if not tipo_mail:
            # No matchea ninguno de los patrones conocidos -> ni se toca ni
            # se marca visto (puede ser ruido de otro mail del banco).
            continue

        datos = parsear_bna(tipo_mail, texto)
        if not datos:
            logger.warning(
                f"gmail_watcher_webapp: mail {mid} matcheó '{tipo_mail}' pero no pude "
                f"parsear los campos (¿cambió el formato del mail?)."
            )
            # Bug real (1-sep-26, hallado por Codex): se marcaba visto y
            # se perdía para siempre -- solo un warning en el log, sin que
            # nadie se enterara de que el banco cambió su formato de mail
            # y hay que actualizar el parser. Se avisa a Martin (es el
            # único que puede arreglar el parser, no un usuario final) --
            # standalone porque esto corre en Cloud Run, sin bot en
            # memoria (ver services/alertas_conexion.py::avisar_standalone).
            await avisar_standalone(
                f"⚠️ Un mail de BNA ('{tipo_mail}', asunto: {asunto[:80]!r}) matcheó pero no "
                f"pude parsearlo -- puede que el banco haya cambiado el formato. Revisar el "
                f"parser (finance/bna_parser.py)."
            )
            vistos.append(mid)
            continue

        if tipo_mail == "DEBIN" and datos.get("cuit_pagador") == CUIT_COCOS_CAPITAL:
            # Plata de la cuenta de inversión propia volviendo -- no es un
            # tercero pagando, no se registra nada (ver finance/bna_parser.py).
            vistos.append(mid)
            continue

        if datos.get("fecha"):
            datos["fecha"] = corregir_anio_mail(datos["fecha"])

        try:
            if tipo_mail in ("TRANSFERENCIA", "TRANSFERENCIA_ENVIADA", "DEBIN"):
                tipo = "enviada" if tipo_mail == "TRANSFERENCIA_ENVIADA" else "recibida"
                monto = sheets_service.limpiar_numero(datos["monto_texto"])
                quien = datos.get("quien") or ""
                etiqueta = "Debin" if tipo_mail == "DEBIN" else "Transferencia"
                # Clasificación local (sin IA), igual que un consumo -- si
                # ya sabemos quién mandó, es una palabra clave tan válida
                # como el nombre de un comercio (ago-11, mismo bug real y
                # mismo fix que mp_watcher_webapp.py: nunca se consultaba
                # el diccionario para transferencias). "enviada" de BNA
                # nunca trae quien (ver finance/bna_parser.py), Debin y
                # "recibida" sí pueden.
                categoria_transfer = ""
                if quien:
                    try:
                        res = await claude_service.clasificar_gasto(
                            quien, diccionario_bot=diccionario_bot, sheets_service=sheets_service)
                        categoria_transfer = res.get("categoria") or ""
                    except Exception as e:
                        logger.warning(f"gmail_watcher_webapp: no pude clasificar transferencia de '{quien}': {e}")
                # detalle = quien a secas (no una oración) -- mismo motivo
                # que mp_watcher_webapp.py: el diccionario matchea por
                # substring, así que lo aprendido en Telegram (bare quien,
                # ver gmail_watcher.py) sirve acá también. "enviada" de BNA
                # nunca trae nombre, pero sí el CBU de destino -- mismo
                # fallback que ya usa Santander (CUIT/CBU crudo) en vez de
                # un "Transferencia enviada" genérico sin ningún dato de a
                # quién (pedido real de Martin, ago-17).
                cbu_destino = datos.get("cbu_destino") or ""
                detalle = quien or (f"Transferencia enviada a {cbu_destino}" if cbu_destino else f"{etiqueta} {tipo}")

                if tipo_mail == "TRANSFERENCIA_ENVIADA":
                    # BNA manda dos mails distintos para la misma transferencia
                    # saliente (formato viejo + nuevo, ver finance/bna_parser.py)
                    # -- si ya hay una "enviada" del mismo monto detectada hace
                    # poco, esta es su duplicado (ago-26, pedido real de Martin).
                    try:
                        if await sheets_service.buscar_transferencia_enviada_reciente("BNA", "enviada", monto):
                            logger.info(
                                f"gmail_watcher_webapp: mail {mid} parece duplicado de una transferencia "
                                f"enviada reciente (mismo monto) -- se ignora, no se registra."
                            )
                            vistos.append(mid)
                            continue
                    except Exception as e:
                        logger.warning(f"gmail_watcher_webapp: no pude chequear duplicados de transferencia enviada: {e}")

                await sheets_service.registrar_movimiento_detectado(
                    "BNA", mid, tipo, detalle, monto, fecha_real=datos.get("fecha", ""),
                    categoria_sugerida=categoria_transfer, avisar_telegram=avisar_telegram)
            else:  # VISA | MASTER
                comercio = datos["comercio"]
                fecha_str = datos["fecha"]
                monto_total = sheets_service.limpiar_numero(datos["monto_texto"])
                cuotas = datos.get("cuotas", 1)
                # Mismo criterio que GmailBNAWatcher/MAILS_BNA: solo la 1ra
                # cuota impacta el próximo resumen, cargar el total duplicaría.
                monto = round(monto_total / cuotas) if cuotas > 1 else monto_total

                if es_reversa(datos):
                    # Se resuelve en la segunda pasada de abajo (necesita
                    # saber si ya se saltearon todas sus compras en este
                    # mismo lote antes de buscar en la hoja).
                    continue

                clave = (comercio.strip().upper(), monto, tipo_mail, datos.get("ultimos4", ""))
                if reversas_pendientes.get(clave):
                    # Su reversa está en este mismo lote -- se anulan entre
                    # sí, no se registra ninguna de las dos.
                    reversas_pendientes[clave] -= 1
                    vistos.append(mid)
                    continue

                try:
                    res = await claude_service.clasificar_gasto(
                        comercio, diccionario_bot=diccionario_bot, sheets_service=sheets_service)
                    categoria = res.get("categoria")
                except Exception as e:
                    logger.warning(f"gmail_watcher_webapp: no pude clasificar '{comercio}': {e}")
                    categoria = None

                detalle = comercio
                # "Mes de carga" lo sigue eligiendo quien acepta en
                # Registros (queda editable), pero desde ago-10 se
                # PRECALCULA acá con el mismo criterio que el bot de
                # Telegram (mes_imputado_bna, según cierre real de la
                # tarjeta) en vez de dejar que Registros default al mes
                # calendario -- bug real: consumos de un viaje con cierre
                # posterior quedaban en el mes equivocado porque nadie
                # tenía forma de saber el cierre al aceptar a mano.
                try:
                    fecha_dt = datetime.strptime(fecha_str, "%d/%m/%Y").date()
                except ValueError:
                    fecha_dt = None
                mes_sugerido = (
                    await mes_imputado_bna(sheets_service, tipo_mail, fecha_dt)
                    if fecha_dt else ""
                )
                await sheets_service.registrar_movimiento_detectado(
                    "BNA", mid, "gasto", detalle, monto, fecha_real=fecha_str,
                    mes_sugerido=mes_sugerido, categoria_sugerida=categoria or "",
                    tarjeta=tipo_mail, ultimos4=datos.get("ultimos4", ""), cuotas=cuotas,
                    avisar_telegram=avisar_telegram,
                    monto_total=monto_total if cuotas > 1 else None)

            n_pendientes += 1
            vistos.append(mid)
        except Exception as e:
            logger.error(f"gmail_watcher_webapp: no pude registrar {mid}, se reintenta en la próxima pasada: {e}")

    # Reversas sin su compra en este mismo lote -- puede ser que la compra
    # ya esté PENDIENTE de una corrida anterior (se cancela en la hoja) o
    # que todavía no haya llegado / ya se haya cargado (se loguea, no se
    # revierte un gasto ya aceptado de forma automática).
    for mid, remitente, asunto, texto in mensajes_bna:
        tipo_mail = clasificar_mail_bna(remitente, asunto)
        if tipo_mail not in ("VISA", "MASTER"):
            continue
        datos = parsear_bna(tipo_mail, texto)
        if not datos or not es_reversa(datos):
            continue
        monto_total = sheets_service.limpiar_numero(datos["monto_texto"])
        cuotas = datos.get("cuotas", 1)
        monto = round(monto_total / cuotas) if cuotas > 1 else monto_total
        clave = (datos["comercio"].strip().upper(), monto, tipo_mail, datos.get("ultimos4", ""))
        if reversas_pendientes.get(clave, 0) > 0:
            try:
                cancelado = await sheets_service.cancelar_movimiento_pendiente(
                    "BNA", datos["comercio"], monto,
                    tarjeta=tipo_mail, ultimos4=datos.get("ultimos4", ""))
            except Exception as e:
                # Falla operativa (Postgres caído/timeout), no "no había
                # compra que cancelar" -- si se marca visto igual, la
                # reversa nunca se reintenta y la compra sigue disponible
                # para cargarse como gasto real (hallazgo real, auditoría
                # cruzada 19-sep-26). No se decuenta reversas_pendientes ni
                # se agrega a vistos: la próxima corrida reintenta el mismo
                # mail desde cero.
                logger.error(f"gmail_watcher_webapp: no pude cancelar la compra de la reversa {mid}: {e}")
                continue
            if not cancelado:
                # Puede ser que ya se haya cargado (nada que hacer, correcto
                # marcar vista) o que la reversa haya llegado ANTES que su
                # compra -- cancelar_movimiento_pendiente no distingue los
                # dos casos. Marcarla vista igual pierde la reversa para
                # siempre: cuando la compra llegue en una corrida posterior
                # queda PENDIENTE sin nada que la cancele y puede aceptarse
                # como gasto real (hallazgo real, auditoría cruzada
                # 20/21-sep-26). Mismo criterio que el error operativo de
                # arriba: no se decuenta reversas_pendientes ni se agrega a
                # vistos, la próxima corrida reintenta el mismo mail desde
                # cero -- si para entonces la compra ya está PENDIENTE, la
                # cancela. Puede repetir este warning mientras la compra no
                # llegue, pero nunca pierde la reversa.
                logger.warning(
                    f"gmail_watcher_webapp: reversa de '{datos['comercio']}' ${monto} sin compra "
                    f"PENDIENTE para cancelar (mid {mid}) -- ¿ya se cargó, o llegó antes que la compra?"
                )
                continue
            reversas_pendientes[clave] -= 1
        vistos.append(mid)

    for mid, remitente, asunto, texto in mensajes_santander:
        tipo_mail = clasificar_mail_santander(remitente, asunto)
        if not tipo_mail:
            continue

        datos = parsear_santander(tipo_mail, texto)
        if not datos:
            logger.warning(
                f"gmail_watcher_webapp: mail santander {mid} matcheó '{tipo_mail}' pero no pude "
                f"parsear los campos (¿cambió el formato del mail?)."
            )
            await avisar_standalone(
                f"⚠️ Un mail de Santander ('{tipo_mail}', asunto: {asunto[:80]!r}) matcheó pero no "
                f"pude parsearlo -- puede que el banco haya cambiado el formato. Revisar el "
                f"parser (finance/santander_parser.py)."
            )
            vistos.append(mid)
            continue

        if datos.get("fecha"):
            datos["fecha"] = corregir_anio_mail(datos["fecha"])

        try:
            if tipo_mail == "TRANSFERENCIA":
                monto = sheets_service.limpiar_numero(datos["monto_texto"])
                quien = datos.get("quien") or ""
                # A diferencia de BNA/MP, Santander SÍ expone el
                # destinatario de una transferencia "enviada" (ver
                # finance/santander_parser.py) -- vale igual de bien como
                # palabra clave (ago-11, mismo fix que la rama BNA de
                # arriba y que mp_watcher_webapp.py).
                categoria_transfer = ""
                if quien:
                    try:
                        res = await claude_service.clasificar_gasto(
                            quien, diccionario_bot=diccionario_bot, sheets_service=sheets_service)
                        categoria_transfer = res.get("categoria") or ""
                    except Exception as e:
                        logger.warning(f"gmail_watcher_webapp: no pude clasificar transferencia de '{quien}': {e}")
                detalle = quien or "Transferencia enviada"
                await sheets_service.registrar_movimiento_detectado(
                    "SANTANDER", mid, "enviada", detalle, monto, fecha_real=datos.get("fecha", ""),
                    categoria_sugerida=categoria_transfer)
            else:  # PAGO
                comercio = datos["comercio"]
                monto_total = sheets_service.limpiar_numero(datos["monto_texto"])
                cuotas = datos.get("cuotas", 1)
                monto = round(monto_total / cuotas) if cuotas > 1 else monto_total

                try:
                    res = await claude_service.clasificar_gasto(
                        comercio, diccionario_bot=diccionario_bot, sheets_service=sheets_service)
                    categoria = res.get("categoria")
                except Exception as e:
                    logger.warning(f"gmail_watcher_webapp: no pude clasificar '{comercio}': {e}")
                    categoria = None

                detalle = comercio + (f" ({categoria})" if categoria else "")
                # tarjeta/ultimos4/cuotas (ago-18): el mail de Santander trae
                # exactamente los mismos datos que el de BNA (confirmado,
                # finance/santander_parser.py), pero antes se descartaban acá
                # -- nunca llegaban ni a MOVIMIENTOS DETECTADOS. Sin esto,
                # un consumo Santander en cuotas quedaba sin rastro de
                # cuántas cuotas tenía apenas se aceptaba (bug real, ver
                # Skills/webapp-frontend). mes_sugerido: mismo cálculo que ya
                # usa la rama BNA de arriba, contra la fecha_cierre real de
                # ESTA tarjeta en VENCIMIENTOS.
                try:
                    fecha_dt = datetime.strptime(datos.get("fecha", ""), "%d/%m/%Y").date()
                except ValueError:
                    fecha_dt = None
                tarjeta = datos.get("tarjeta", "")
                mes_sugerido = (
                    await mes_imputado_bna(sheets_service, tarjeta, fecha_dt)
                    if fecha_dt and tarjeta else ""
                )
                await sheets_service.registrar_movimiento_detectado(
                    "SANTANDER", mid, "gasto", detalle, monto, fecha_real=datos.get("fecha", ""),
                    mes_sugerido=mes_sugerido, categoria_sugerida=categoria or "",
                    tarjeta=tarjeta, ultimos4=datos.get("ultimos4", ""), cuotas=cuotas,
                    monto_total=monto_total if cuotas > 1 else None)

            n_pendientes += 1
            vistos.append(mid)
        except Exception as e:
            logger.error(f"gmail_watcher_webapp: no pude registrar {mid}, se reintenta en la próxima pasada: {e}")

    guardar_vistos(vistos_path, vistos)
    return n_pendientes
