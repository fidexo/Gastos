# services/gmail_oauth.py
"""OAuth 2.0 de Google para que un usuario secundario de la webapp (ej.
Dani, jul-31) conecte SU PROPIO Gmail y deje que Fincheck le lea los mails
de tarjeta de crédito -- mismo patrón que Mercado Pago Connect
(services/mercadopago.py::intercambiar_code/refrescar_token), pero contra
los endpoints de Google en vez de los de MP.

Reusa GOOGLE_OAUTH_CLIENT_ID/GOOGLE_OAUTH_CLIENT_SECRET (config.py) -- el
MISMO client "Web application" que ya usa el login de la webapp
(webapp/backend/auth.py) -- no hace falta un client nuevo, es el mismo
proyecto de Google Cloud, solo se le pide un scope adicional de forma
incremental. El client tiene que tener registrado el redirect URI de
/api/gmail/callback en Google Cloud Console (mismo paso manual que ya se
hizo para /api/auth/callback y /api/mp/callback).

Gotcha real (documentado antes de que pase, ver skill bna-gmail-watcher):
mientras la app esté en modo "Testing" en la Pantalla de consentimiento de
OAuth (no verificada por Google -- gmail.readonly es un scope restringido,
verificarla cuesta una auditoría CASA paga), el refresh_token que se
recibe acá SOLO dura ~7 días, sin importar qué tan seguido se use. No hay
forma de evitarlo desde el código: cuando refrescar_token falle con
invalid_grant, hay que volver a mandar al usuario por todo el flujo de
intercambiar_code (un refresh no alcanza, hace falta un nuevo consentimiento)."""

import httpx
from config import GOOGLE_OAUTH_CLIENT_ID, GOOGLE_OAUTH_CLIENT_SECRET

API_TOKEN = "https://oauth2.googleapis.com/token"
HTTP_TIMEOUT = httpx.Timeout(15.0, connect=5.0)

# gmail.readonly (no gmail.modify, que sí usa el bot para Martin): el
# usuario secundario nunca necesita que Fincheck marque/mueva sus mails,
# solo leerlos -- mínimo privilegio posible.
SCOPE_GMAIL_READONLY = "https://www.googleapis.com/auth/gmail.readonly"


class GmailOAuthService:

    @staticmethod
    async def intercambiar_code(code: str, redirect_uri: str) -> dict:
        """Primer intercambio del flujo OAuth -- 'code' es lo que Google le
        agrega al redirect_uri cuando el usuario acepta. Devuelve el dict
        crudo de Google (incluye access_token, refresh_token si es la
        primera vez o se forzó prompt=consent, expires_in, scope)."""
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            r = await client.post(API_TOKEN, data={
                "grant_type": "authorization_code",
                "client_id": GOOGLE_OAUTH_CLIENT_ID,
                "client_secret": GOOGLE_OAUTH_CLIENT_SECRET,
                "code": code,
                "redirect_uri": redirect_uri,
            })
        r.raise_for_status()
        return r.json()

    @staticmethod
    async def refrescar_token(refresh_token: str) -> dict:
        """El access_token de Gmail dura ~1 hora (mucho menos que el de MP,
        180 días) -- hay que llamar esto en CADA chequeo, no solo cuando
        está por vencer. Si el refresh_token en sí ya venció (7 días en
        modo Testing), esto tira un error HTTP 400 (invalid_grant) -- el
        caller lo trata como "conexión rota, hace falta reconectar"."""
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            r = await client.post(API_TOKEN, data={
                "grant_type": "refresh_token",
                "client_id": GOOGLE_OAUTH_CLIENT_ID,
                "client_secret": GOOGLE_OAUTH_CLIENT_SECRET,
                "refresh_token": refresh_token,
            })
        r.raise_for_status()
        return r.json()
