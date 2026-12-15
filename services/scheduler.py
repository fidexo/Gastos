# services/scheduler.py
import asyncio
import json
import logging
import os
import tempfile
import time
from datetime import date, datetime, timedelta, timezone
import httpx
from config import DATABASE_URL
from finance.utils import enmascarar_email
from services.alertas_conexion import avisar_estado_conexion, avisar_standalone
from services.shared_ledger_db import SharedLedgerStore, resolver_actor_user_id
from services.sheets import SheetsService

# Configuración básica de logs para no perder rastros si algo falla
logger = logging.getLogger(__name__)
MARTIN_USER_ID = resolver_actor_user_id(None)


class WatcherPostgresContext:
    """Interfaz Postgres-only requerida por los watchers secundarios."""

    def __init__(self, database_url: str, user_id: str, email: str):
        if not database_url or not user_id or not email:
            raise RuntimeError("El watcher requiere DATABASE_URL, user_id y email explícitos.")
        self._database_url = database_url
        self._detected_movements_user_id = user_id
        self._email = email

    @staticmethod
    def limpiar_numero(texto):
        from finance.utils import limpiar_numero
        return limpiar_numero(texto)

    async def leer_conexion(self, servicio: str, *, actor_email: str):
        from services.oauth_connections import leer_conexion
        if actor_email != self._email:
            raise ValueError("actor_email no coincide con el owner del watcher.")
        return await leer_conexion(servicio, actor_email)

    async def guardar_conexion(self, servicio: str, access_token: str, refresh_token: str,
                               expira: str, external_account_id: str = "", *, actor_email: str):
        from services.oauth_connections import guardar_conexion
        if actor_email != self._email:
            raise ValueError("actor_email no coincide con el owner del watcher.")
        return await guardar_conexion(
            servicio, access_token, refresh_token, expira, external_account_id, actor_email)

    async def cargar_diccionario_bot(self) -> dict:
        from services.personal_data_mirror import cargar_diccionario_bot
        return await cargar_diccionario_bot(self._detected_movements_user_id)

    async def registrar_movimiento_detectado(self, fuente, id_mov, tipo, detalle, monto, **kwargs):
        from services.detected_movements_db import DetectedMovementsStore
        store = DetectedMovementsStore(self._database_url)
        try:
            return await store.registrar(
                user_id=self._detected_movements_user_id, fuente=fuente,
                external_id=str(id_mov), tipo=tipo, detalle=detalle,
                monto=self.limpiar_numero(str(monto)), **kwargs)
        finally:
            await store.close()

    async def buscar_transferencia_enviada_reciente(
        self, fuente: str, tipo: str, monto, minutos_ventana: int = 10,
    ) -> bool:
        from services.detected_movements_db import DetectedMovementsStore
        store = DetectedMovementsStore(self._database_url)
        try:
            return await store.transferencia_reciente(
                self._detected_movements_user_id, fuente, tipo,
                self.limpiar_numero(str(monto)), minutos_ventana)
        finally:
            await store.close()

    async def cancelar_movimiento_pendiente(
        self, fuente: str, detalle: str, monto, tarjeta: str = "", ultimos4: str = "",
    ) -> bool:
        from services.detected_movements_db import DetectedMovementsStore
        store = DetectedMovementsStore(self._database_url)
        try:
            return await store.cancelar_pendiente(
                self._detected_movements_user_id, fuente, detalle,
                self.limpiar_numero(str(monto)), tarjeta, ultimos4)
        finally:
            await store.close()


def _tiempo_hasta(expira: datetime) -> timedelta:
    """Compara expiraciones naive/aware sin mezclar zonas horarias.

    Sheets guardaba fechas naive, mientras que Postgres devuelve
    ``timestamptz`` con offset. Ambos formatos siguen siendo legibles durante
    la transición, pero el reloj usado para compararlos debe tener el mismo
    tipo de ``tzinfo``.
    """
    ahora = datetime.now(expira.tzinfo) if expira.tzinfo is not None else datetime.now()
    return expira - ahora


async def _reflejar_indicador_bcra(indicator: str, mes_anio: str, valor: float) -> bool:
    """Guarda en la fuente productiva y confirma si insertó un valor nuevo.

    El nombre se conserva para no romper imports históricos, pero desde el
    corte Postgres es primario: una falla se propaga y el caller no toca
    Sheets. El conflicto por indicador/período preserva el primer dato.
    """
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL no configurado para guardar indicadores BCRA")
    import psycopg
    periodo = date(1899, 12, 30) + timedelta(days=SheetsService.mes_a_serial(mes_anio))
    async with await psycopg.AsyncConnection.connect(DATABASE_URL) as conn:
        async with conn.cursor() as cur:
            await cur.execute("SELECT fincheck.set_request_context(%s, true)", (MARTIN_USER_ID,))
            await cur.execute(
                """INSERT INTO fincheck.economic_indicators (indicator, period, value)
                   VALUES (%s, %s, %s)
                   ON CONFLICT (indicator, period) DO NOTHING
                   RETURNING indicator""",
                (indicator, periodo, valor),
            )
            return await cur.fetchone() is not None


class SchedulerService:
    def __init__(self, sheets,
                 movimientos_notifier=None, bcra_service=None, claude_service=None,
                 shared_ledger_store=None):
        self.sheets = sheets
        self.movimientos_notifier = movimientos_notifier
        self.bcra = bcra_service
        # claude_service (jul-30, Fase B): solo lo usa sync_mp_secundarios_job
        # para clasificar los movimientos de un usuario secundario -- mismo
        # ClaudeService global que ya usa el bot (sin estado por-usuario, ver
        # comentario en webapp/backend/main.py).
        self.claude = claude_service
        self.shared_ledger_store = shared_ledger_store or (
            SharedLedgerStore(DATABASE_URL) if DATABASE_URL else None
        )
        # Estado de "conexión rota" para los jobs de este scheduler (Sheets, etc.).
        self._estado_conexiones = {}
        # Contextos livianos Postgres-only, estables por owner entre ticks.
        self._watcher_contextos = {}

    async def materializar_recurrencias_job(self) -> None:
        """Asegura la próxima ocurrencia mensual del ledger Postgres.

        Es silencioso para Telegram: el resultado queda en logs y la operación
        es idempotente, por lo que un retry del scheduler es seguro.
        """
        if self.shared_ledger_store is None:
            return
        try:
            creadas = await self.shared_ledger_store.materializar_proximas_recurrencias(
                resolver_actor_user_id(None)
            )
            logger.info("✅ Recurrencias del ledger materializadas: %s.", len(creadas))
        except Exception:
            logger.error("❌ Error al materializar recurrencias del ledger.", exc_info=True)
            raise

    async def _detectar_con_vistos(self, servicio, user_id, detector, *args, **kwargs):
        """Adapta los watchers existentes (que reciben un path JSON) al
        estado durable de fincheck.watcher_seen_items (Postgres, ver
        services/watcher_seen_db.py -- reemplaza la hoja "_VISTOS_WEBAPP"
        en Sheets, 8-sep-26, B1 de la auditoría de arquitectura). El JSON
        es temporal por request: se hidrata desde Postgres y se elimina
        incluso si el detector falla."""
        from services.watcher_seen_db import WatcherSeenStore

        store = WatcherSeenStore(DATABASE_URL)
        t0 = time.perf_counter()
        try:
            vistos = sorted(await store.leer(user_id, servicio))
            vistos_set = set(vistos)
            t_leer = time.perf_counter()
            fd, path = tempfile.mkstemp(prefix=f"fincheck_{servicio}_", suffix=".json")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as archivo:
                    json.dump(vistos, archivo)
                resultado = await detector(*args, path, **kwargs)
                t_detectar = time.perf_counter()
                try:
                    with open(path, "r", encoding="utf-8") as archivo:
                        actualizados = json.load(archivo)
                except (OSError, json.JSONDecodeError):
                    actualizados = vistos
                # Solo los ids nuevos: reenviar todo el set en cada tick eran >99,98% conflictos.
                await store.marcar(user_id, servicio, [i for i in actualizados if i not in vistos_set])
                t_fin = time.perf_counter()
                # Medición por fase (sin datos del usuario): ver cuál domina antes de optimizar.
                logger.info(
                    "watcher_timing servicio=%s vistos=%s leer=%.2fs detectar=%.2fs marcar=%.2fs",
                    servicio, len(vistos), t_leer - t0, t_detectar - t_leer, t_fin - t_detectar)
                return resultado
            finally:
                try:
                    os.unlink(path)
                except OSError:
                    pass
        finally:
            await store.close()

    async def _usuarios_para_watcher(self, servicio: str) -> list[dict]:
        """Owners activos enumerados por su conexión OAuth en Postgres."""
        from services.oauth_connections import usuarios_con_conexion_activa
        return await usuarios_con_conexion_activa(servicio)

    def _contexto_para_secundario(self, user_id: str, email: str):
        if user_id not in self._watcher_contextos:
            self._watcher_contextos[user_id] = WatcherPostgresContext(
                DATABASE_URL, user_id, email)
        return self._watcher_contextos[user_id]

    async def _marcar_conexion_rota_y_avisar(self, servicio: str, email: str, motivo: str) -> None:
        """Marca la conexión (mp/gmail) de `email` como reauth_required y,
        si ESTA llamada fue la que hizo la transición (no si ya estaba
        rota), avisa a Martin por Telegram al instante.

        Corregido (1-sep-26): antes esto salía de avisar_conexion_gmail_job,
        un job LOCAL aparte que solo corría si el bot de Martin estaba
        prendido, cada 15 minutos -- ya no hace falta: Cloud Run puede
        mandar Telegram directo con un Bot standalone (mismo TELEGRAM_TOKEN,
        sin Application/polling, ver services/alertas_conexion.py::
        avisar_standalone -- patrón ya probado en producción por
        services/pdf_estado_cuenta.py::enviar_pdf_para_revision). El aviso
        sale apenas se detecta la falla, no en el próximo tick del bot
        local, y sigue funcionando aunque el bot esté apagado."""
        from services.oauth_connections import marcar_conexion_invalida

        try:
            es_nueva = await marcar_conexion_invalida(servicio, email)
        except Exception:
            logger.error(
                "_marcar_conexion_rota_y_avisar: no pude marcar reauth_required (%s, %s)",
                servicio, email)
            return
        nombre = {"mp": "Mercado Pago", "gmail": "Gmail"}.get(servicio, servicio)
        logger.warning(
            "_marcar_conexion_rota_y_avisar: %s roto para %s, marcado reauth_required", servicio, email)
        if es_nueva:
            await avisar_standalone(
                f"🔌⚠️ Se rompió la conexión de *{nombre}* de {email}.\n"
                f"{motivo}\nReconectá desde Ajustes en la webapp."
            )

    async def sync_mp_secundarios_job(self, bot) -> None:
        """Detección de MP para usuarios secundarios de la webapp (ej. Dani,
        jul-30, Fase B del rediseño de conexiones propias) -- SIN Telegram,
        ver services/mp_watcher_webapp.py. Reusa el mismo proceso/cadencia
        que ya corre gratis para Martin, en vez de un servicio nuevo (mismo
        criterio ya aceptado para _sync_terceros de Splitwise). Silencioso
        para usuarios sin conexión de MP guardada (leer_conexion -> None).
        La enumeración viene de fincheck.oauth_connections, ver _usuarios_para_watcher()."""
        from config import MP_ACCESS_TOKEN
        from services.mercadopago import MercadoPagoService
        from services.mercadopago import ErrorTransitorioMP
        from services.mp_watcher_webapp import ConexionMPRota, detectar_movimientos_pendientes

        # Martin es el owner de la app de Mercado Pago y la plataforma no le
        # permite autorizarse a si mismo por OAuth. Su token fijo usa el mismo
        # detector headless y el mismo store durable de vistos que el resto.
        if MP_ACCESS_TOKEN:
            try:
                mp_martin = MercadoPagoService(access_token=MP_ACCESS_TOKEN)
                diccionario_martin = await self.sheets.cargar_diccionario_bot()
                n = await self._detectar_con_vistos(
                    "mp", resolver_actor_user_id(None), detectar_movimientos_pendientes,
                    mp_martin, self.sheets, self.claude, diccionario_martin,
                    # Reducción del bot a único avisador de consumos (20-oct-26):
                    # este cron headless es ahora la ÚNICA fuente de aviso de MP
                    # para Martin (el MPWatcher local se borró el 3-dic-26).
                    avisar_telegram=True, baseline_si_no_hay_vistos=True)
                if n:
                    logger.info("mp_watcher_webapp: %s movimiento(s) nuevo(s) para Martin.", n)
            except ConexionMPRota:
                # No existe una conexion OAuth que marcar para reautorizacion:
                # el token fijo se corrige en Secret Manager/configuracion.
                logger.error(
                    "sync_mp_secundarios_job: la API de MP rechazo el token fijo de Martin")
            except ErrorTransitorioMP as exc:
                logger.warning("sync_mp_secundarios_job: falla momentanea de MP para Martin (%s)", exc)
            except Exception:
                logger.error("sync_mp_secundarios_job: error procesando MP de Martin")

        async def _procesar(usuario: dict) -> None:
            email = usuario["email"]
            user_id = usuario["user_id"]
            try:
                sh = self._contexto_para_secundario(user_id, email)
                conexion = await sh.leer_conexion("mp", actor_email=email)
                if not conexion or not conexion.get("access_token"):
                    return

                access_token = conexion["access_token"]
                refresh_token = conexion.get("refresh_token") or ""
                expira_str = conexion.get("expira") or ""
                try:
                    expira = datetime.fromisoformat(expira_str) if expira_str else None
                except ValueError:
                    expira = None

                # Refresca proactivamente si falta menos de 7 días -- el
                # access_token de Connect dura 180, así que esto corre como
                # mucho un puñado de veces por conexión, nunca en cada pasada.
                if expira and refresh_token and _tiempo_hasta(expira) < timedelta(days=7):
                    try:
                        nuevos = await MercadoPagoService.refrescar_token(refresh_token)
                    except httpx.HTTPStatusError as exc:
                        if exc.response.status_code in (400, 401):
                            # El refresh_token murió de verdad, no tiene
                            # sentido reintentar cada rato para siempre.
                            # Aparece en /api/para-hoy para TODOS los
                            # usuarios, no solo Martin (bug real, 1-sep-26).
                            await self._marcar_conexion_rota_y_avisar(
                                "mp", email, "El refresh_token quedó inválido (invalid_grant).")
                        else:
                            logger.warning(
                                "sync_mp_secundarios_job: error HTTP %s al refrescar MP para %s",
                                exc.response.status_code, email)
                        return
                    access_token = nuevos["access_token"]
                    nueva_expira = (
                        datetime.now(timezone.utc)
                        + timedelta(seconds=nuevos.get("expires_in", 15552000))
                    ).isoformat()
                    await sh.guardar_conexion(
                        "mp", access_token, nuevos.get("refresh_token", refresh_token),
                        nueva_expira, conexion.get("user_id", ""), actor_email=email)
                    logger.info(f"mp_watcher_webapp: token de MP renovado para {enmascarar_email(email)}.")

                mp_service = MercadoPagoService(access_token=access_token, mi_user_id=conexion.get("user_id"))
                diccionario_bot = await sh.cargar_diccionario_bot()
                try:
                    n = await self._detectar_con_vistos(
                        "mp", user_id, detectar_movimientos_pendientes,
                        mp_service, sh, self.claude, diccionario_bot)
                except ConexionMPRota:
                    # Bug real (1-sep-26, hallado por Codex): esto caía en
                    # el except genérico de abajo, indistinguible de un
                    # error transitorio de Sheets -- dejábamos de leer los
                    # pagos de este usuario sin marcar nada ni avisar.
                    await self._marcar_conexion_rota_y_avisar(
                        "mp", email, "Mercado Pago rechazó el token al listar los pagos.")
                    return
                except ErrorTransitorioMP as exc:
                    # Momentánea (504, red...): sin marcar nada, el próximo
                    # cron reintenta (incidente 30-nov-26).
                    logger.warning(
                        "sync_mp_secundarios_job: falla momentanea de MP para %s (%s)",
                        enmascarar_email(email), exc)
                    return
                if n:
                    logger.info(f"mp_watcher_webapp: {n} movimiento(s) nuevo(s) para {enmascarar_email(email)}.")
            except Exception:
                # Una excepción de OAuth/driver puede contener request params.
                # Nunca interpolar ni adjuntar traceback en rutas con tokens.
                logger.error("sync_mp_secundarios_job: error OAuth para %s", enmascarar_email(email))

        # Perfilado 9-sep-26: cada usuario es independiente (conexión propia,
        # su propio WatcherPostgresContext) -- procesarlos de a uno pagaba la
        # suma de todas las llamadas a la API de MP + Postgres en serie, el
        # motivo real de que este cron (cada 2min, /api/cron/mp-secundarios)
        # tardara 7-19s ocupando la única instancia/pool de conexiones que
        # también sirve el tráfico de usuarios. asyncio.gather no agrega
        # costo (menos CPU-tiempo facturado, no más instancias) -- cada
        # usuario ya atrapa sus propias excepciones, así que un fallo de uno
        # no afecta a los demás.
        await asyncio.gather(*(
            _procesar(usuario) for usuario in await self._usuarios_para_watcher("mp")
        ))

    async def sync_gmail_secundarios_job(self, bot) -> None:
        """Detección de mails BNA para usuarios secundarios de la webapp
        (ej. Dani, jul-31, extensión de Registros después de MP) -- SIN
        Telegram, ver services/gmail_watcher_webapp.py. Mismo criterio que
        sync_mp_secundarios_job (reusar el proceso que ya corre gratis).
        El access_token dura ~1 hora: se reutiliza mientras le queden al
        menos 5 minutos y se refresca/persiste recién al vencer. Si el
        refresh_token en sí venció (modo Testing, ~7 días), se loguea y se
        salta ese usuario hasta que reconecte desde Registros."""
        from services.gmail_oauth import GmailOAuthService
        from services.gmail_watcher import ConexionGmailRota, ErrorTransitorioGmail
        from services.gmail_watcher_webapp import detectar_movimientos_pendientes

        try:
            from google.oauth2.credentials import Credentials
            from googleapiclient.discovery import build
        except ImportError:
            logger.error(
                "sync_gmail_secundarios_job: faltan las libs de Google "
                "(google-api-python-client / google-auth) -- no se puede armar el service."
            )
            return

        async def _procesar(usuario: dict) -> None:
            email = usuario["email"]
            user_id = usuario["user_id"]
            try:
                sh = self._contexto_para_secundario(user_id, email)
                conexion = await sh.leer_conexion("gmail", actor_email=email)
                if not conexion or not conexion.get("refresh_token"):
                    return

                access_token = conexion.get("access_token") or ""
                expira_str = conexion.get("expira") or ""
                try:
                    expira = datetime.fromisoformat(expira_str) if expira_str else None
                except ValueError:
                    expira = None
                if not access_token or not expira or _tiempo_hasta(expira) < timedelta(minutes=5):
                    try:
                        nuevos = await GmailOAuthService.refrescar_token(conexion["refresh_token"])
                    except httpx.HTTPStatusError as exc:
                        if exc.response.status_code in (400, 401):
                            # invalid_grant real (típico a los ~7 días en modo
                            # Testing): el refresh_token en sí murió, no
                            # alcanza con refrescar y reintentar cada 5 min
                            # para siempre no tiene sentido. Deja de aparecer
                            # en leer_conexion(), así que el próximo tick la
                            # salta sin volver a pegarle a Google.
                            await self._marcar_conexion_rota_y_avisar(
                                "gmail", email, "El refresh_token quedó inválido (invalid_grant).")
                        else:
                            logger.warning(
                                "sync_gmail_secundarios_job: error HTTP %s al refrescar Gmail para %s",
                                exc.response.status_code, email)
                        return
                    except Exception:
                        # Error transitorio (red, timeout) -- no se marca
                        # nada, se reintenta en el próximo tick.
                        logger.warning(
                            "sync_gmail_secundarios_job: no pude refrescar Gmail para %s (transitorio)",
                            email,
                        )
                        return
                    access_token = nuevos["access_token"]
                    nueva_expira = (
                        datetime.now(timezone.utc)
                        + timedelta(seconds=nuevos.get("expires_in", 3599))
                    ).isoformat()
                    await sh.guardar_conexion(
                        "gmail", access_token, conexion["refresh_token"],
                        nueva_expira, conexion.get("user_id", ""), actor_email=email)
                creds = Credentials(token=access_token)
                # Dos `service` independientes, uno por búsqueda (BNA y
                # Santander corren en paralelo) -- revisión de Codex
                # 9-sep-26: comparten `credentials` pero no el mismo
                # `httplib2.Http` interno, que no tolera dos requests
                # concurrentes. build() es local, construir dos es gratis.
                service_bna = build("gmail", "v1", credentials=creds)
                service_santander = build("gmail", "v1", credentials=creds)

                diccionario_bot = await sh.cargar_diccionario_bot()
                try:
                    n = await self._detectar_con_vistos(
                        "gmail", user_id, detectar_movimientos_pendientes,
                        service_bna, service_santander, sh, self.claude, diccionario_bot,
                        avisar_telegram=(user_id == MARTIN_USER_ID))
                except ConexionGmailRota:
                    # Bug real (1-sep-26, hallado por Codex): esto caía en
                    # el except genérico de abajo, indistinguible de un
                    # error transitorio de Sheets -- dejábamos de detectar
                    # TODO (BNA y Santander) para este usuario sin marcar
                    # nada ni avisar.
                    await self._marcar_conexion_rota_y_avisar(
                        "gmail", email, "Gmail rechazó el permiso al listar mensajes.")
                    return
                except ErrorTransitorioGmail as exc:
                    logger.warning(
                        "sync_gmail_secundarios_job: falla momentanea de Gmail para %s (%s)",
                        enmascarar_email(email), exc)
                    return
                if n:
                    logger.info(f"gmail_watcher_webapp: {n} movimiento(s) nuevo(s) para {enmascarar_email(email)}.")
            except Exception:
                logger.error("sync_gmail_secundarios_job: error OAuth para %s", enmascarar_email(email))

        # Perfilado 9-sep-26: mismo motivo que sync_mp_secundarios_job --
        # cada usuario es independiente (su propia credencial de Gmail,
        # su propio WatcherPostgresContext), procesarlos de a uno era el
        # motivo real de que este cron tardara 7-19s. Google no comparte
        # cuota entre usuarios distintos (cada uno pega con su propio
        # token), así que en paralelo es seguro.
        await asyncio.gather(*(
            _procesar(usuario) for usuario in await self._usuarios_para_watcher("gmail")
        ))

    async def sync_bcra_job(self, bot) -> None:
        """Dólar (oficial+blue+MEP, mes actual) + inflación mensual (completa
        huecos de los últimos ~4 meses si el BCRA ya los publicó). Nunca
        pisa un valor ya cargado — ver _reflejar_indicador_bcra.

        Postgres decide de forma idempotente si el valor es nuevo -- 100%
        Postgres desde el 8-sep-26 (desligar Sheets, ver
        actualizar_indicador_bcra en services/sheets.py, que se retiró de
        acá; el respaldo histórico en RESUMEN quedó a cargo únicamente de
        scripts/backfill_indicadores_bcra.py, no del job)."""
        from finance.utils import mes_actual, MESES
        escritos = []
        hubo_error = False

        async def guardar(indicador_db, mes, valor, texto):
            nuevo = await _reflejar_indicador_bcra(indicador_db, mes, valor)
            if not nuevo:
                return
            escritos.append(texto)

        try:
            oficial = await self.bcra.dolar_oficial()
            await guardar("dolar_oficial", mes_actual(), oficial,
                          f"Dólar oficial: ${oficial:,.0f}".replace(",", "."))
        except Exception as e:
            logger.warning(f"BCRA: no pude traer/guardar dólar oficial: {e}")
            hubo_error = True

        try:
            blue = await self.bcra.dolar_blue()
            await guardar("dolar_blue", mes_actual(), blue,
                          f"Dólar blue: ${blue:,.0f}".replace(",", "."))
        except Exception as e:
            logger.warning(f"BCRA: no pude traer/guardar dólar blue: {e}")
            hubo_error = True

        try:
            mep = await self.bcra.dolar_mep()
            await guardar("dolar_mep", mes_actual(), mep,
                          f"Dólar MEP: ${mep:,.0f}".replace(",", "."))
        except Exception as e:
            logger.warning(f"BCRA: no pude traer/guardar dólar MEP: {e}")
            hubo_error = True

        try:
            hoy = datetime.now().date()
            desde = (hoy.replace(day=1) - timedelta(days=120)).strftime("%Y-%m-01")
            hasta = hoy.strftime("%Y-%m-%d")
            datos = await self.bcra.inflacion_mensual(desde, hasta)
            for fecha_iso, valor in datos:
                d = datetime.strptime(fecha_iso[:10], "%Y-%m-%d").date()
                mes_dato = f"{MESES[d.month - 1]}-{str(d.year)[2:]}"
                await guardar("inflacion_mensual", mes_dato, valor,
                              f"Inflación {mes_dato}: {valor}%")
        except Exception as e:
            logger.warning(f"BCRA: no pude traer/guardar inflación mensual: {e}")
            hubo_error = True

        await avisar_estado_conexion(
            bot, self._estado_conexiones, "DolarAPI / BCRA", ok=not hubo_error,
            detalle="Falló al menos una consulta de dólar/inflación — ver logs para el detalle.",
        )

        # Reducción del bot a único avisador de consumos (20-oct-26): el
        # resumen "BCRA actualizado" ya no se manda por Telegram -- el job
        # sigue escribiendo igual en fincheck.economic_indicators, solo
        # dejó de avisar. avisar_estado_conexion (arriba) sigue activo: es
        # una alerta de salud de conexión, no un resumen de este job.
        logger.info(f"BCRA sync: {len(escritos)} valores nuevos escritos.")
