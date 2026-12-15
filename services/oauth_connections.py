"""Conexiones OAuth, 100% Postgres.

El espejo de escritura best-effort a la hoja _CONEXIONES se retiró el
9-sep-26 (onboarding Fase 1, lote 2, tajada D-mirror): confirmado por grep
que nada leía esa hoja en producción (los `_sync_leer_conexion`/
`_sync_estado_conexiones` de SheetsService que la leían no tenían ningún
caller productivo, solo su propio test -- ver tests/test_sheets_conexiones.py,
borrado en el mismo commit)."""
from __future__ import annotations

import asyncio
import logging

from config import DATABASE_URL
from services.oauth_connections_db import OAuthConnectionsStore
from services.shared_ledger_db import resolver_actor_user_id
from services.sheets import _cifrar_token, _descifrar_token

logger = logging.getLogger(__name__)

PROVIDER_SHEETS_A_POSTGRES = {"mp": "mercadopago", "gmail": "gmail"}
PROVIDER_POSTGRES_A_SHEETS = {v: k for k, v in PROVIDER_SHEETS_A_POSTGRES.items()}

_store = OAuthConnectionsStore(DATABASE_URL) if DATABASE_URL else None


def _identidad(actor_email: str) -> str:
    if not actor_email or not actor_email.strip():
        raise ValueError("actor_email es obligatorio para acceder a conexiones OAuth.")
    if not _store:
        raise RuntimeError("Postgres no está configurado para conexiones OAuth.")
    return resolver_actor_user_id(actor_email)


def external_account_id_para(
    servicio: str, user_id: str, external_account_id: str | None,
) -> str:
    """Resuelve la clave externa sin atribuirle a Gmail un email desconocido.

    Mercado Pago entrega su ``user_id`` en ``/oauth/token``. El flujo Gmail
    actual sólo pide ``gmail.readonly`` y no consulta UserInfo, por lo que usa
    un placeholder determinístico ligado al usuario Fincheck.
    """
    if servicio == "mp":
        valor = str(external_account_id or "").strip()
        if not valor:
            raise ValueError("Mercado Pago no devolvió user_id; no se guardó la conexión.")
        return valor
    if servicio == "gmail":
        return f"fincheck-user:{user_id}"
    raise ValueError(f"Proveedor OAuth no soportado: {servicio}")


async def guardar_conexion(
    servicio: str, access_token: str, refresh_token: str,
    expira: str, external_account_id: str | None, actor_email: str,
) -> None:
    user_id = _identidad(actor_email)
    provider = PROVIDER_SHEETS_A_POSTGRES.get(servicio)
    if not provider:
        raise ValueError(f"Proveedor OAuth no soportado: {servicio}")
    account_id = external_account_id_para(servicio, user_id, external_account_id)

    try:
        await _store.upsert(
            user_id=user_id, provider=provider, external_account_id=account_id,
            access_token_encrypted=_cifrar_token(access_token),
            refresh_token_encrypted=_cifrar_token(refresh_token),
            expires_at=expira,
        )
    except Exception:
        # No encadenar el error del driver: puede incluir parámetros de la
        # sentencia. El contrato público nunca expone tokens ni ciphertext.
        raise RuntimeError("No se pudo guardar la conexión OAuth en Postgres.") from None


async def leer_conexion(servicio: str, actor_email: str) -> dict | None:
    """Devuelve access_token/refresh_token DESCIFRADOS (texto plano) en el
    dict resultante -- son secretos reales. El caller debe usarlos solo para
    la llamada OAuth inmediata (refrescar token, pegarle a la API del
    proveedor): nunca loguearlos, serializarlos a JSON de respuesta HTTP, ni
    guardarlos en una variable de vida larga."""
    user_id = _identidad(actor_email)
    provider = PROVIDER_SHEETS_A_POSTGRES.get(servicio)
    if not provider:
        raise ValueError(f"Proveedor OAuth no soportado: {servicio}")
    try:
        fila = await _store.obtener_activa(user_id, provider)
    except Exception:
        raise RuntimeError("No se pudo leer la conexión OAuth desde Postgres.") from None
    if not fila:
        return None

    access_token = _descifrar_token(fila.get("access_token_encrypted") or "")
    refresh_token = _descifrar_token(fila.get("refresh_token_encrypted") or "")
    if access_token is None or refresh_token is None:
        logger.warning("Conexión OAuth sin prefijo fc1 ignorada; requiere reconexión")
        return None
    expires_at = fila.get("expires_at")
    return {
        "servicio": servicio,
        "access_token": access_token,
        "refresh_token": refresh_token,
        "expira": expires_at.isoformat() if hasattr(expires_at, "isoformat") else str(expires_at or ""),
        "user_id": fila.get("external_account_id") if servicio == "mp" else "",
        "external_account_id": fila.get("external_account_id") or "",
    }


async def marcar_conexion_invalida(servicio: str, actor_email: str) -> bool:
    """True solo si ESTA llamada marcó la transición active -> reauth_required
    (no si ya estaba así) -- el caller lo usa para avisar una sola vez."""
    user_id = _identidad(actor_email)
    provider = PROVIDER_SHEETS_A_POSTGRES.get(servicio)
    if not provider:
        raise ValueError(f"Proveedor OAuth no soportado: {servicio}")
    return await _store.marcar_reauth_requerido(user_id, provider)


async def conectado(servicio: str, actor_email: str) -> bool:
    """Existencia liviana (sin descifrar tokens) de una conexión ACTIVA --
    para enumerar usuarios watcheables (services/scheduler.py::
    _usuarios_para_watcher) sin pagar el costo de leer_conexion()."""
    user_id = _identidad(actor_email)
    provider = PROVIDER_SHEETS_A_POSTGRES.get(servicio)
    if not provider:
        raise ValueError(f"Proveedor OAuth no soportado: {servicio}")
    return await _store.obtener_activa(user_id, provider) is not None


async def usuarios_con_conexion_activa(servicio: str) -> list[dict]:
    """Enumera owners activos directamente desde Postgres para el scheduler."""
    if not _store:
        raise RuntimeError("Postgres no está configurado para conexiones OAuth.")
    provider = PROVIDER_SHEETS_A_POSTGRES.get(servicio)
    if not provider:
        raise ValueError(f"Proveedor OAuth no soportado: {servicio}")
    admin_user_id = resolver_actor_user_id(None)
    filas = await _store.listar_usuarios_activos(provider, admin_user_id)
    return [
        {"user_id": str(fila["user_id"]), "email": str(fila["email"])}
        for fila in filas
    ]


async def necesita_reconexion(servicio: str, actor_email: str) -> bool:
    user_id = _identidad(actor_email)
    provider = PROVIDER_SHEETS_A_POSTGRES.get(servicio)
    if not provider:
        raise ValueError(f"Proveedor OAuth no soportado: {servicio}")
    estado = await _store.obtener_estado(user_id, provider)
    return estado == "reauth_required"


async def estado_conexiones(actor_email: str) -> dict[str, bool]:
    mp, gmail = await asyncio.gather(
        leer_conexion("mp", actor_email), leer_conexion("gmail", actor_email))
    return {"mp": mp is not None, "gmail": gmail is not None}


async def conexiones_rotas(actor_email: str) -> list[str]:
    """Providers marcados reauth_required -- a diferencia de estado_conexiones
    (que colapsa "nunca conectado" y "roto" en el mismo False), esto SOLO
    devuelve los que estaban andando y dejaron de funcionar. Sirve para no
    alarmar con "reconectá" a alguien que directamente nunca usó Gmail/MP."""
    mp, gmail = await asyncio.gather(
        necesita_reconexion("mp", actor_email), necesita_reconexion("gmail", actor_email))
    rotas = []
    if mp:
        rotas.append("mp")
    if gmail:
        rotas.append("gmail")
    return rotas
