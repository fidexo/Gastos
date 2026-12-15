"""Identidad de red detrás del borde administrado de Cloud Run."""
import ipaddress
import os

from fastapi import Request


def ip_cliente(request: Request) -> str:
    """Devuelve una clave no spoofeable para límites/auditoría por IP.

    Google agrega al final de X-Forwarded-For la IP real del cliente y la
    del balanceador. Los valores previos pueden venir del cliente y no son
    confiables. Fuera de Cloud Run se usa el peer directo del socket.
    """
    if os.environ.get("K_SERVICE"):
        cadena = request.headers.get("x-forwarded-for", "")
        partes = [parte.strip() for parte in cadena.split(",") if parte.strip()]
        if len(partes) >= 2:
            try:
                return str(ipaddress.ip_address(partes[-2]))
            except ValueError:
                pass
        # En Cloud Run no se vuelve a request.client: Uvicorn ya pudo haberlo
        # reemplazado usando el primer valor, controlable por el cliente.
        return "proxy-desconocido"
    return request.client.host if request.client else "desconocido"
