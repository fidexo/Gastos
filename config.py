import json
import os
import re
import sys
from urllib.parse import urlsplit
from dotenv import load_dotenv

# Cargamos el archivo .env
load_dotenv()

# --- Variables de Entorno Obligatorias ---
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
GOOGLE_CREDENTIALS = os.getenv("GOOGLE_CREDENTIALS")
SHEET_ID = os.getenv("SHEET_ID")
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")

# --- Variables Opcionales o con Fallback ---
ALLOWED_USER_ID = int(os.getenv("ALLOWED_USER_ID", "0"))
# UUID de fincheck.users del único dueño del bot de Telegram. Es obligatorio
# para los procesos que usan la identidad local/sin email; no se deriva del
# chat_id ni cae a una cuenta hardcodeada.
BOT_OWNER_USER_ID = os.getenv("BOT_OWNER_USER_ID", "").strip()
MP_ACCESS_TOKEN = os.getenv("MP_ACCESS_TOKEN")  # MercadoPago (opcional según el flujo)

# --- Mercado Pago Connect (OAuth, jul-30) ---
# Para que un usuario secundario de la webapp (ej. Dani) conecte SU PROPIA
# cuenta de MP sin que Martin tenga que generarle un access_token a mano --
# UNA sola Aplicación registrada en el panel de MP Developers (de la cuenta
# de Martin) sirve para cualquier cantidad de usuarios que la autoricen.
# MP_ACCESS_TOKEN de arriba sigue siendo el de Martin, sin cambios -- esto es
# aparte, solo lo usan los endpoints /api/mp/conectar y /api/mp/callback.
MP_OAUTH_CLIENT_ID = os.getenv("MP_OAUTH_CLIENT_ID")
MP_OAUTH_CLIENT_SECRET = os.getenv("MP_OAUTH_CLIENT_SECRET")
ADMIN_CHAT_ID = os.getenv("ADMIN_CHAT_ID")  # chat para el aviso de arranque (opcional)

# --- Webapp: login con Google (opcional, no usado por el bot) ---
# El bot no necesita nada de esto -- solo webapp/backend/main.py. Se deja
# sin gate acá porque mientras no estén las 4 juntas, la webapp corre igual
# que hoy (sin login, ver AUTH_ENABLED en webapp/backend/auth.py); el chequeo
# de que estén las 4 completas o ninguna vive en ese módulo, no acá.
GOOGLE_OAUTH_CLIENT_ID = os.getenv("GOOGLE_OAUTH_CLIENT_ID")
GOOGLE_OAUTH_CLIENT_SECRET = os.getenv("GOOGLE_OAUTH_CLIENT_SECRET")
ALLOWED_GOOGLE_EMAIL = os.getenv("ALLOWED_GOOGLE_EMAIL")
SESSION_SECRET_KEY = os.getenv("SESSION_SECRET_KEY")
# Gate de AUTH, no de datos financieros -- estos ya son Postgres-primero en
# casi todos los módulos (ver Skills/fincheck-supabase-migration/SKILL.md)
# sin importar este flag. Con DATABASE_AUTH_ENABLED en True (activo en
# producción desde 18-ago-26), un usuario nuevo puede autoactivarse vía
# palabra de invitación (fincheck.activate_user); en False, solo entran los
# emails ya en USUARIOS_WEBAPP.
DATABASE_AUTH_ENABLED = os.getenv("DATABASE_AUTH_ENABLED", "").strip().lower() in {"1", "true", "yes", "on"}
DATABASE_URL = os.getenv("DATABASE_URL")
PDF_IMPORT_BUCKET = os.getenv("PDF_IMPORT_BUCKET", "").strip()
PDF_IMPORT_TASK_QUEUE = os.getenv("PDF_IMPORT_TASK_QUEUE", "").strip()
PDF_IMPORT_TASK_LOCATION = os.getenv("PDF_IMPORT_TASK_LOCATION", "us-central1").strip()
PDF_IMPORT_TASK_PROJECT = os.getenv("PDF_IMPORT_TASK_PROJECT", "").strip()
PDF_IMPORT_WORKER_URL = os.getenv("PDF_IMPORT_WORKER_URL", "").strip()
PDF_IMPORT_TASK_SECRET = os.getenv("PDF_IMPORT_TASK_SECRET", "")
ACCESS_INVITE_SECRET_HASH = os.getenv("ACCESS_INVITE_SECRET_HASH")
WEBAPP_FRONTEND_URL = os.getenv("WEBAPP_FRONTEND_URL", "http://localhost:5173")
# Clave(s) Fernet (base64 URL-safe de 32 bytes) para cifrar tokens OAuth
# antes de guardarlos en fincheck.oauth_connections. Admite varias separadas
# por coma para rotar: cifra con la primera y descifra con cualquiera (ver
# services/sheets.py::_token_cipher). Va como secreto del deploy; perder
# todas exige reconectar las cuentas, no hay recuperación segura.
OAUTH_TOKEN_ENCRYPTION_KEY = os.getenv("OAUTH_TOKEN_ENCRYPTION_KEY")
# Solo se aceptan X-Forwarded-Host de estos hosts públicos. Evita que un
# cliente directo convierta los redirects OAuth en open redirects.
_host_default = urlsplit(WEBAPP_FRONTEND_URL).netloc
WEBAPP_TRUSTED_HOSTS = {
    h.lower()
    for h in re.split(r"[\s,]+", os.getenv("WEBAPP_TRUSTED_HOSTS", _host_default).strip())
    if h
}
# Límite de requests por IP/ventana en el proceso de la webapp.
WEBAPP_RATE_LIMIT_PER_MINUTE = int(os.getenv("WEBAPP_RATE_LIMIT_PER_MINUTE", "120"))

# --- Webapp: multi-usuario (jul-26) ---
# La separación real entre usuarios es Postgres (RLS por user_id, ver
# db/migrations/) -- este spreadsheet_id es el destino del espejo best-effort
# a Sheets que todavía tienen algunos módulos (Mis Pagos, Cargas Manuales,
# GASTOS BOT/TC, MAILS_BNA, etc.), no el mecanismo de aislamiento en sí.
# Cada usuario tiene su PROPIO Google Sheet (misma estructura de hojas que
# el de Martin: GASTOS BOT, GASTOS TC, CATEGORÍAS, CUOTAS, RESUMEN,
# PROYECCIÓN, VENCIMIENTOS, PAGOS, DICCIONARIO BOT), nada se mezcla entre
# usuarios. Formato en .env, JSON:
#   USUARIOS_WEBAPP={"email@gmail.com": {"spreadsheet_id": "...", "nombre": "..."}}
# El Sheet del otro usuario tiene que estar compartido (Editor) con el email
# de la service account (GOOGLE_CREDENTIALS) para que el backend pueda leerlo.
# El bot de Telegram NO usa nada de esto -- sigue siendo de un solo usuario
# (Martin), vía SHEET_ID/ALLOWED_USER_ID de arriba.
#
# Campos OPCIONALES por usuario (jul-26, agregados para el 2do usuario real,
# Dani -- ella no tiene adicionales/familia ni el modelo de RESUMEN de Martin,
# servicio de pagos de entonces, ya borrado):
#   "tiene_familia": bool -- default True si falta la clave (así Martin, que
#     entra por el merge de ALLOWED_GOOGLE_EMAIL de abajo y nunca tiene esta
#     clave, no cambia de comportamiento). En False, la webapp le oculta a
#     ese usuario "Total familia" y muestra su lado del ledger compartido en
#     vez del de tarjeta en Pagos.
#   "splitwise_persona": nombre de esta persona en el ledger compartido
#     (ej. "Daniela", ver services/shared_ledger_db.py) -- nombre heredado de
#     cuando esto vivía en Splitwise (retirado ago-25-26, API paga desde
#     sept-26); hoy solo identifica su relación bilateral en Postgres,
#     calculada en vivo, ya no hay ninguna copia por sync.
#   "actor_email": email TITULAR del espacio financiero. Permite que una
#     cuenta alternativa entre al mismo espacio para soporte/revisión sin
#     convertirse en otro titular ni duplicar watchers/OAuth.
try:
    USUARIOS_WEBAPP = {k.lower(): v for k, v in json.loads(os.getenv("USUARIOS_WEBAPP") or "{}").items()}
except json.JSONDecodeError:
    sys.exit("❌ USUARIOS_WEBAPP en .env no es JSON válido -- revisá el formato (ver config.py).")

# Retrocompatibilidad: ALLOWED_GOOGLE_EMAIL (variable vieja, de antes de
# multi-usuario) se suma sola a USUARIOS_WEBAPP apuntando a SHEET_ID (el Sheet
# de Martin) si todavía está seteada y no fue migrada -- así el .env/Secret
# Manager que ya existe en producción sigue funcionando sin tocarlo, y se
# puede migrar a USUARIOS_WEBAPP a su propio ritmo.
if ALLOWED_GOOGLE_EMAIL and ALLOWED_GOOGLE_EMAIL.lower() not in USUARIOS_WEBAPP:
    USUARIOS_WEBAPP[ALLOWED_GOOGLE_EMAIL.lower()] = {"spreadsheet_id": SHEET_ID, "nombre": ""}


def actor_email_webapp(login_email: str) -> str:
    """Identidad financiera efectiva para un email autenticado.

    El email de sesión sigue identificando quién inició sesión. Este valor
    sólo resuelve ownership de datos/OAuth/jobs cuando la entrada declara
    acceso delegado mediante ``actor_email``.
    """
    email = (login_email or "").strip().lower()
    cfg = USUARIOS_WEBAPP.get(email) or {}
    return str(cfg.get("actor_email") or email).strip().lower()
# Orígenes extra para CORS, separados por coma (ej. la URL real de Cloud Run
# cuando el frontend NO se sirve desde el mismo origen que la API). En
# producción con un solo servicio sirviendo todo, no hace falta agregar nada acá.
CORS_EXTRA_ORIGINS = [o.strip() for o in os.getenv("CORS_EXTRA_ORIGINS", "").split(",") if o.strip()]

# 🚀 Validación Temprana (Fail-Fast)
# Agrupamos las credenciales críticas que sí o sí necesitan estar definidas
VARIABLES_CRITICAS = {
    "TELEGRAM_TOKEN": TELEGRAM_TOKEN,
    "GOOGLE_CREDENTIALS": GOOGLE_CREDENTIALS,
    "SHEET_ID": SHEET_ID,
    "ANTHROPIC_API_KEY": ANTHROPIC_API_KEY,
}

faltantes = [var for var, valor in VARIABLES_CRITICAS.items() if not valor]

if faltantes:
    # Frenamos la ejecución del bot antes de que intente conectarse a nada
    sys.exit(
        f"❌ ERROR DE CONFIGURACIÓN:\n"
        f"Faltan las siguientes variables esenciales en tu archivo .env:\n"
        f"👉 {', '.join(faltantes)}\n"
        f"Revisá tu configuración y volvé a arrancar el bot."
    )
