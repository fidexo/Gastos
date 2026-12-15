"""Avisos Telegram de movimientos que Cloud Run ya dejó en Sheets."""
import logging

from config import ALLOWED_USER_ID, WEBAPP_FRONTEND_URL

logger = logging.getLogger(__name__)


class MovimientosNotifier:
    def __init__(self, sheets_service):
        self.sheets = sheets_service

    @staticmethod
    def _texto(mov: dict) -> str:
        fuente = str(mov.get("fuente") or "BNA").upper()
        tipo = str(mov.get("tipo") or "").lower()
        detalle = str(mov.get("detalle") or f"Movimiento {fuente}")
        monto = str(mov.get("monto") or "")
        fecha = str(mov.get("fecha_real") or "")
        tarjeta = str(mov.get("tarjeta") or "")
        ultimos4 = str(mov.get("ultimos4") or "")
        cuotas = str(mov.get("cuotas") or "")
        # Link a Hoy, donde se acepta (auditoría UX 19-28 nov-26: el aviso
        # decía "en la web" sin llevar a ningún lado).
        revisar = f"Revisalo en la web: {WEBAPP_FRONTEND_URL.rstrip('/')}/"

        if tipo == "gasto":
            contexto = ""
            if tarjeta:
                contexto = f" con {tarjeta.title()}"
                if ultimos4:
                    contexto += f" terminada en {ultimos4}"
            if cuotas and cuotas not in ("", "1", "1.0"):
                contexto += f" ({cuotas} cuotas)"
            return (
                f"Te entró un consumo {fuente}{contexto}: {detalle}, ${monto}"
                f"{f' del {fecha}' if fecha else ''}. {revisar}"
            )
        return (
            f"Te entró un movimiento {fuente}: {detalle}, ${monto}"
            f"{f' del {fecha}' if fecha else ''}. {revisar}"
        )

    async def chequear_nuevos(self, bot) -> None:
        if not ALLOWED_USER_ID:
            return
        try:
            pendientes = await self.sheets.leer_avisos_telegram_pendientes()
        except Exception as e:
            logger.warning(f"MovimientosNotifier: no pude leer avisos pendientes: {e}")
            return

        for mov in pendientes:
            try:
                await bot.send_message(chat_id=ALLOWED_USER_ID, text=self._texto(mov))
                if not await self.sheets.marcar_aviso_telegram(mov["id"]):
                    logger.warning(f"MovimientosNotifier: envié {mov['id']} pero no encontré la fila para marcarla")
            except Exception as e:
                # Se marca sólo después de enviar. Si el marcado falla, se
                # reintentará y puede duplicar el aviso: preferencia explícita
                # por avisar de más antes que perderlo.
                logger.warning(f"MovimientosNotifier: no pude avisar {mov.get('id')}: {e}")
