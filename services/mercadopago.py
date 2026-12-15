import os
# services/mercadopago.py

import logging

import httpx
from config import MP_ACCESS_TOKEN, MP_OAUTH_CLIENT_ID, MP_OAUTH_CLIENT_SECRET

logger = logging.getLogger(__name__)

# Tu user_id de MP (el que aparece como collector/payer cuando el movimiento
# es de tu propia cuenta). Usado para distinguir dirección de transferencias.
# Default para Martin (flujo de siempre, access_token fijo) -- un usuario
# secundario conectado por OAuth (jul-30, Mercado Pago Connect) tiene el
# SUYO propio (viene en la respuesta de /oauth/token como "user_id"), nunca
# este -- ver __init__.
MI_USER_ID = os.getenv("MP_USER_ID", "100000001")

API_OAUTH_TOKEN = "https://api.mercadopago.com/oauth/token"

# Sólo estos códigos significan "el token ya no sirve" (revocado/vencido).
# Cualquier otra falla (504, 429, red) es momentánea y se reintenta en el
# próximo cron -- incidente real 30-nov-26: un 504 de MP marcó como rota la
# conexión de Dani y quedó desconectada para siempre.
STATUS_TOKEN_INVALIDO = (401, 403)


class ErrorTransitorioMP(Exception):
    """La API de MP falló por algo momentáneo (5xx, 429, red, respuesta
    rara). NO implica que la conexión esté rota: se reintenta solo."""
HTTP_TIMEOUT = httpx.Timeout(15.0, connect=5.0)


class MercadoPagoService:

    def __init__(self, access_token=None, mi_user_id=None):
        """access_token/mi_user_id=None -- comportamiento de Martin sin
        cambios (token fijo de config, MI_USER_ID de arriba). Para un
        usuario secundario conectado por OAuth, pasar su propio access_token
        y el user_id que devolvió /oauth/token -- si no, clasificar_movimiento
        compararía sus movimientos contra el ID de Martin y los confundiría
        todos como "enviada"/"recibida" mal."""
        self.token = access_token or MP_ACCESS_TOKEN
        self.mi_user_id = str(mi_user_id) if mi_user_id else MI_USER_ID
        self.url_search = "https://api.mercadopago.com/v1/payments/search"

    @staticmethod
    async def intercambiar_code(code: str, redirect_uri: str) -> dict:
        """Primer intercambio del flujo OAuth (Mercado Pago Connect,
        Authorization Code) -- 'code' es lo que MP le agrega al redirect_uri
        cuando el usuario acepta. Devuelve el dict crudo de MP (incluye
        access_token, refresh_token, expires_in, user_id)."""
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            r = await client.post(API_OAUTH_TOKEN, data={
                "grant_type": "authorization_code",
                "client_id": MP_OAUTH_CLIENT_ID,
                "client_secret": MP_OAUTH_CLIENT_SECRET,
                "code": code,
                "redirect_uri": redirect_uri,
            })
        r.raise_for_status()
        return r.json()

    @staticmethod
    async def refrescar_token(refresh_token: str) -> dict:
        """El access_token de Connect dura 180 días -- esto lo renueva sin
        que el usuario tenga que volver a aceptar nada."""
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            r = await client.post(API_OAUTH_TOKEN, data={
                "grant_type": "refresh_token",
                "client_id": MP_OAUTH_CLIENT_ID,
                "client_secret": MP_OAUTH_CLIENT_SECRET,
                "refresh_token": refresh_token,
            })
        r.raise_for_status()
        return r.json()

    async def ultimos_pagos(self, limite=10):
        """None = el token ya no sirve (401/403: el caller marca la conexión
        rota y avisa), [] = la API respondió OK pero no hay pagos. Cualquier
        otra falla levanta ErrorTransitorioMP (se reintenta en el próximo cron)."""
        if not self.token:
            return []

        # Forzamos a la API a ordenar por fecha de creación descendente (los más nuevos primero)
        params = {
            "limit": limite,
            "sort": "date_created",
            "criteria": "desc"
        }

        headers = {
            "Authorization": f"Bearer {self.token}"
        }

        try:
            async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
                response = await client.get(
                    self.url_search,
                    params=params,
                    headers=headers
                )

                if response.status_code in STATUS_TOKEN_INVALIDO:
                    logger.error(f"Mercado Pago rechazó el token: {response.status_code}")
                    return None
                if response.status_code != 200:
                    raise ErrorTransitorioMP(f"Error API Mercado Pago: {response.status_code}")

                data = response.json()
                resultados = []

                for pago in data.get("results", []):
                    payer = pago.get("payer") or {}
                    resultados.append({
                        "id": pago.get("id"),
                        "estado": pago.get("status"),
                        "monto": pago.get("transaction_amount"),
                        "fecha": pago.get("date_created"),
                        "descripcion": pago.get("description") or "Sin descripción",
                        # Campos para distinguir transferencias y su dirección
                        "operation_type": pago.get("operation_type"),
                        "collector_id": pago.get("collector_id"),
                        "payer_id": payer.get("id"),
                        "payer_email": payer.get("email"),
                        "payment_method_id": pago.get("payment_method_id"),
                    })

                return resultados

        except ErrorTransitorioMP:
            raise
        except httpx.RequestError as e:
            raise ErrorTransitorioMP(f"Error de red al conectar con Mercado Pago: {type(e).__name__}") from e
        except Exception as e:
            raise ErrorTransitorioMP(f"Error inesperado en Mercado Pago Service: {type(e).__name__}") from e

    def clasificar_movimiento(self, pago: dict) -> str:
        """Clasifica un pago según su naturaleza económica, usando operation_type
        y la dirección (collector/payer) respecto de tu cuenta.

        Devuelve uno de:
        - "recibida": transferencia que te mandó un tercero (posible ingreso)
        - "enviada":  transferencia que le hiciste a un tercero (posible gasto)
        - "gasto":    consumo con tarjeta / pago regular (lo de siempre)
        - "ignorar":  fondeo propio real (débito inmediato) o rendimientos/inversiones
        """
        op = pago.get("operation_type")
        collector = str(pago.get("collector_id") or "")
        payer = str(pago.get("payer_id") or "")

        if op == "money_transfer":
            # Recibida: vos cobrás (collector) y el que paga es OTRO
            if collector == self.mi_user_id and payer and payer != self.mi_user_id:
                return "recibida"
            # Entre tus cuentas: payer y collector sos vos
            if collector == self.mi_user_id and payer == self.mi_user_id:
                return "ignorar"
            # Enviada: la API no expone el tercero (todo null) cuando sos vos el que envía
            if not collector and not payer:
                return "enviada"
            # Cualquier otro money_transfer con un tercero como collector -> enviada
            return "enviada"

        if op == "account_fund":
            # Bug real (jul-30): "account_fund" agrupa DOS casos que la API no
            # distingue -- vos fondeando tu propia cuenta Y un tercero
            # transfiriéndote a tu alias/CVU (el campo payer siempre muestra
            # TUS propios datos en los dos casos, nunca los del remitente real,
            # confirmado contra un pago real de $250.000 recibido por CVU que
            # quedó silenciado). payment_method_id "cvu" es el caso ambiguo
            # (bank_transfer por alias) -- mejor preguntar (Cargar/Ignorar,
            # como "recibida") que perder en silencio un ingreso real.
            # "debin_transfer" (Débito Inmediato, vos mismo tirando de tu banco
            # dentro de la app) sigue siendo fondeo propio real -> ignorar.
            if pago.get("payment_method_id") == "cvu":
                return "recibida"
            return "ignorar"

        if op == "investment":
            return "ignorar"  # rendimientos: plata tuya

        # regular_payment, recurring_payment, etc. -> consumo
        return "gasto"

    @staticmethod
    def remitente_transferencia(pago: dict) -> str | None:
        """Email de quien mandó una transferencia "recibida" -- SOLO si la
        API realmente lo expone (money_transfer P2P con un payer_id distinto
        del tuyo). Para "recibida" por CVU/alias (operation_type account_fund)
        el payer_id SIEMPRE coincide con tu propio collector_id (ver
        clasificar_movimiento) -- ahí payer_email es tu propio mail, no el
        del remitente real, así que no hay que mostrarlo como si lo fuera."""
        payer_id = str(pago.get("payer_id") or "")
        collector_id = str(pago.get("collector_id") or "")
        if payer_id and payer_id != collector_id:
            return pago.get("payer_email") or None
        return None
