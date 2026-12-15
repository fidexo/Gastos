# services/alertas_conexion.py
"""Aviso genérico de "conexión externa rota" para watchers/jobs periódicos
(Gmail, Mercado Pago, Google Sheets, Splitwise). Antes, una falla acá solo
quedaba en el log del proceso -- nadie la veía hasta mucho después (caso
real: el token de Gmail expiró y GmailBNAWatcher falló en silencio ~60 veces
por hora sin que Martin se enterara). Esto avisa por Telegram UNA sola vez
por corte -- no en cada chequeo periódico, que sería spam -- y de nuevo
cuando se recupera.

Estado en un dict que el caller controla (bot_data para los watchers,
un dict de instancia para SchedulerService) -- vive en memoria del proceso,
no se persiste a disco. Si el bot reinicia con la conexión todavía rota,
avisa una vez más; preferible a que el aviso se pierda para siempre.
"""
import logging

from config import ALLOWED_USER_ID

logger = logging.getLogger(__name__)


async def avisar_standalone(texto: str) -> bool:
    """Avisa por Telegram sin depender de un `bot` en memoria -- para
    procesos que no tienen el Application/polling corriendo (ej. los jobs
    de Cloud Run en services/scheduler.py, que solo reciben `bot=None`,
    ver el comentario "Los watchers secundarios corren exclusivamente
    desde Cloud Run" en start()). `telegram.Bot` funciona standalone con
    el mismo TELEGRAM_TOKEN, sin Application/polling -- mismo patrón ya
    probado en producción por
    services/pdf_estado_cuenta.py::enviar_pdf_para_revision. No
    bloqueante: si Telegram falla, el caller no se cae por eso."""
    import config
    from telegram import Bot

    if not config.TELEGRAM_TOKEN or not ALLOWED_USER_ID:
        logger.error("avisar_standalone: falta TELEGRAM_TOKEN o ALLOWED_USER_ID")
        return False
    try:
        bot = Bot(token=config.TELEGRAM_TOKEN)
        await bot.send_message(chat_id=ALLOWED_USER_ID, text=texto, parse_mode="Markdown")
        return True
    except Exception as e:
        logger.error(f"avisar_standalone: no pude enviar a Telegram: {e}")
        return False


async def avisar_estado_conexion(bot, estado: dict, nombre: str, ok: bool, detalle: str = "") -> None:
    rotas = estado.setdefault("conexiones_rotas", set())
    ya_avisado = nombre in rotas

    if not ok and not ya_avisado:
        rotas.add(nombre)
        texto = f"🔌⚠️ *{nombre}* dejó de responder."
        if detalle:
            texto += f"\n{detalle}"
        try:
            await bot.send_message(chat_id=ALLOWED_USER_ID, text=texto, parse_mode="Markdown")
        except Exception as e:
            logger.error(f"No pude avisar por Telegram que se rompió {nombre}: {e}")
    elif ok and ya_avisado:
        rotas.discard(nombre)
        try:
            await bot.send_message(
                chat_id=ALLOWED_USER_ID,
                text=f"🔌✅ *{nombre}* volvió a funcionar.",
                parse_mode="Markdown",
            )
        except Exception as e:
            logger.error(f"No pude avisar por Telegram que se recuperó {nombre}: {e}")
