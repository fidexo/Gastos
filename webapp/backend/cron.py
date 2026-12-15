# webapp/backend/cron.py
"""Jobs internos para Cloud Scheduler (tercera tajada de H4, auditoría
7-sep-26). No usan require_auth: una sesión normal de la webapp nunca
autoriza estas rutas, el único credential aceptado es X-Cron-Secret ==
CRON_SECRET.

Jobs de Cloud Scheduler (reemplazar variables; no ejecutar desde el deploy):
gcloud scheduler jobs create http fincheck-mp-secundarios --schedule="*/5 * * * *" --time-zone="America/Argentina/Buenos_Aires" --uri="$CLOUD_RUN_URL/api/cron/mp-secundarios" --http-method=POST --headers="X-Cron-Secret=$CRON_SECRET"
gcloud scheduler jobs update http fincheck-gmail-secundarios --schedule="*/5 * * * *" --time-zone="America/Argentina/Buenos_Aires" --uri="$CLOUD_RUN_URL/api/cron/gmail-secundarios" --http-method=POST --update-headers="X-Cron-Secret=$CRON_SECRET"

_cron_scheduler y telegram_bot() viven en webapp/backend/servicios.py para
que otro módulo que los necesite en el futuro los importe sin ciclo."""
import logging
import os
import secrets
import time

from fastapi import APIRouter, Depends, HTTPException, Request

from webapp.backend.servicios import _cron_scheduler, telegram_bot

router = APIRouter()
logger = logging.getLogger(__name__)


def _verificar_cron_secret(request: Request) -> None:
    configurado = os.getenv("CRON_SECRET") or ""
    recibido = request.headers.get("X-Cron-Secret") or ""
    if not configurado:
        raise HTTPException(status_code=503, detail="CRON_SECRET no está configurado.")
    if not secrets.compare_digest(recibido, configurado):
        raise HTTPException(status_code=401, detail="Credencial de cron inválida.")


@router.post("/api/cron/mp-secundarios", dependencies=[Depends(_verificar_cron_secret)])
async def cron_mp_secundarios():
    t0 = time.perf_counter()
    await _cron_scheduler.sync_mp_secundarios_job(None)
    t_job = time.perf_counter()
    bot = await telegram_bot()
    t_telegram = time.perf_counter()
    await _cron_scheduler.movimientos_notifier.chequear_nuevos(bot)
    t_fin = time.perf_counter()
    logger.info("cron_timing job=mp-secundarios deteccion=%.2fs telegram_bot=%.2fs avisos=%.2fs",
                t_job - t0, t_telegram - t_job, t_fin - t_telegram)
    return {"ok": True}


@router.post("/api/cron/gmail-secundarios", dependencies=[Depends(_verificar_cron_secret)])
async def cron_gmail_secundarios():
    t0 = time.perf_counter()
    await _cron_scheduler.sync_gmail_secundarios_job(None)
    t_job = time.perf_counter()
    bot = await telegram_bot()
    t_telegram = time.perf_counter()
    await _cron_scheduler.movimientos_notifier.chequear_nuevos(bot)
    t_fin = time.perf_counter()
    logger.info("cron_timing job=gmail-secundarios deteccion=%.2fs telegram_bot=%.2fs avisos=%.2fs",
                t_job - t0, t_telegram - t_job, t_fin - t_telegram)
    return {"ok": True}


@router.post("/api/cron/bcra", dependencies=[Depends(_verificar_cron_secret)])
async def cron_bcra():
    bot = await telegram_bot()
    await _cron_scheduler.sync_bcra_job(bot)
    return {"ok": True}


@router.post("/api/cron/materializar-recurrencias", dependencies=[Depends(_verificar_cron_secret)])
async def cron_materializar_recurrencias():
    await _cron_scheduler.materializar_recurrencias_job()
    return {"ok": True}
