"""Comprobación OAuth de solo lectura, sin refrescar ni persistir tokens."""
from __future__ import annotations

import asyncio

import httpx

from services.oauth_connections import leer_conexion

OAUTH_HEALTH_TIMEOUT_SECONDS = 4.0
_ENDPOINTS = {
    "gmail": "https://gmail.googleapis.com/gmail/v1/users/me/profile",
    "mp": "https://api.mercadopago.com/users/me",
}


async def _verificar(servicio: str, actor_email: str) -> dict[str, str]:
    conexion = await leer_conexion(servicio, actor_email)
    if not conexion:
        return {"status": "missing", "detail": "Necesita conexión"}
    try:
        async with httpx.AsyncClient(timeout=OAUTH_HEALTH_TIMEOUT_SECONDS) as client:
            respuesta = await client.get(
                _ENDPOINTS[servicio],
                headers={"Authorization": f"Bearer {conexion['access_token']}"},
            )
    except (httpx.HTTPError, TimeoutError):
        return {"status": "unknown", "detail": "Proveedor no disponible para verificar"}
    if respuesta.status_code == 200:
        return {"status": "ok", "detail": "Acceso verificado"}
    if respuesta.status_code in {401, 403}:
        return {"status": "invalid", "detail": "Acceso vencido o revocado"}
    return {"status": "unknown", "detail": "Proveedor no disponible para verificar"}


async def verificar_conexiones_oauth(actor_email: str) -> dict[str, dict[str, str]]:
    gmail, mp = await asyncio.gather(
        _verificar("gmail", actor_email), _verificar("mp", actor_email),
        return_exceptions=True,
    )
    seguro = lambda valor: (
        {"status": "unknown", "detail": "No se pudo verificar"}
        if isinstance(valor, Exception) else valor
    )
    return {"gmail": seguro(gmail), "mp": seguro(mp)}
