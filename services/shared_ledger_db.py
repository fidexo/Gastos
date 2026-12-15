"""Acceso PostgreSQL al ledger compartido (reemplazo de Splitwise).

Mismo patrón que webapp/backend/database.py::DatabaseIdentityStore (pool
async, dict_row, set_request_context antes de cada operación -- el rol de
Cloud Run nunca saltea RLS). Sin lógica financiera acá más allá de traducir
filas de Postgres a los dicts "movimiento" que ya esperan finance/split_ledger.py
y finance/ledger_periodos.py (motor puro, storage-agnóstico, no se toca).

Identidad: paid_by/participantes en Postgres son uuid (fincheck.users.id),
pero el motor de cálculo y el frontend ya esperan nombres visibles. El borde
de esta capa usa display_name de fincheck.users y conserva únicamente aliases
históricos por UUID.
"""
from __future__ import annotations

import calendar
import json
import logging
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime
from typing import Optional
from uuid import UUID
from zoneinfo import ZoneInfo

import psycopg
from psycopg.errors import LockNotAvailable, UniqueViolation
from psycopg.rows import dict_row
import config
from services.postgres_pool import AsyncConnectionPool
from services.identidad import presentar_fila_identidad, presentar_identidad

from finance.ledger_periodos import periodo_a_fecha, periodo_actual, periodo_movimiento, sumar_periodo
from finance.split_ledger import calc_balances_persona, compute_shares

logger = logging.getLogger(__name__)

# Toda fecha+hora visible en la webapp es hora de Argentina (ago-20, pedido
# de Martin) -- Postgres guarda timestamptz en UTC, esto es solo el borde de
# presentación. NUNCA usar para creado_en/actualizado_en (ledger_actividad
# los usa como clave de orden -- ver shared_ledger_pg.py::ledger_actividad,
# un string "dd/mm/aaaa" no ordena cronológicamente).
_TZ_AR = ZoneInfo("America/Argentina/Buenos_Aires")


def _fmt_ar(dt: Optional[datetime]) -> Optional[str]:
    return dt.astimezone(_TZ_AR).strftime("%d/%m/%Y %H:%M") if dt else None

# Identidad y nombre salen siempre de fincheck.users (ver
# resolver_actor_user_id/_nombre_persona): display_name es la única fuente de
# nombre y el owner del bot viene de BOT_OWNER_USER_ID. Los textos históricos
# ya persistidos no se reescriben.

_IDENTITY_CACHE_TTL_SECONDS = 60.0
_identity_cache: dict[str, tuple[str, str, float]] = {}
_identity_cache_lock = threading.Lock()


def cachear_actor_identidad(email: str, user_id: str, display_name: str = "") -> None:
    """Actualiza el caché tras un alta/login ya resuelto por Postgres."""
    email_normalized = (email or "").strip().lower()
    if not email_normalized or not user_id:
        return
    with _identity_cache_lock:
        _identity_cache[email_normalized] = (
            str(user_id), (display_name or "").strip(), time.monotonic())


def _query_identidad_por_email(email: str) -> tuple[str, str] | None:
    """Borde sync reemplazable que consulta una identidad activa."""
    database_url = config.DATABASE_URL
    owner_user_id = config.BOT_OWNER_USER_ID
    if not database_url:
        raise ValueError(
            f"actor_email '{email}' no se puede resolver: falta DATABASE_URL")
    if not owner_user_id:
        raise ValueError(
            f"actor_email '{email}' no se puede resolver: falta BOT_OWNER_USER_ID")
    with psycopg.connect(database_url, row_factory=dict_row) as conn, conn.transaction():
        with conn.cursor() as cur:
            cur.execute(
                "SELECT fincheck.set_request_context(%s, true)",
                (owner_user_id,),
            )
            cur.execute(
                """SELECT id, display_name FROM fincheck.users
                   WHERE email_normalized = lower(trim(%s)) AND status = 'active'""",
                (email,),
            )
            fila = cur.fetchone()
    if not fila:
        return None
    return str(fila["id"]), str(fila.get("display_name") or "")


def source_ref_ledger_para_transaccion(source_ref: str) -> str:
    """Resuelve una sola vez la identidad personal -> ledger.

    Las altas manuales historicas persisten ``gasto_manual:<source_ref>``.
    Los movimientos aceptados desde Registros ya existen en el ledger como
    ``movimiento:<id>`` aunque su transaccion personal use ``detected:<id>``.

    Movida acá (11-oct-26, hallazgo Alta de auditoría) desde
    webapp/backend/shared_ledger_pg.py -- services/pdf_estado_cuenta.py
    necesita la MISMA función para migrar la identidad de una deuda del
    ledger cuando la conciliación PDF reemplaza la transacción de mail que
    la originó (ver SharedLedgerStore.migrar_source_ref); services/ no
    puede importar de webapp/backend/, así que vive en la capa de abajo y
    webapp/backend/shared_ledger_pg.py la reusa en vez de duplicarla -- dos
    copias de este mapeo que se desincronicen reabren el mismo bug."""
    if source_ref.startswith("detected:"):
        return f"movimiento:{source_ref.removeprefix('detected:')}"
    if source_ref.startswith("movimiento:"):
        return source_ref
    return f"gasto_manual:{source_ref}"


def resolver_actor_user_id(actor_email: Optional[str]) -> str:
    """None (bot/local, o webapp con AUTH_ENABLED=False) usa el owner
    configurado. Un email real se resuelve contra fincheck.users activo y
    nunca cae en el owner por default. Lanza ValueError para que el caller
    decida cómo reaccionar (403 o skip+log según el flujo)."""
    email = (actor_email or "").strip().lower()
    if not email:
        if not config.BOT_OWNER_USER_ID:
            raise ValueError("BOT_OWNER_USER_ID no está configurado")
        return config.BOT_OWNER_USER_ID

    ahora = time.monotonic()
    with _identity_cache_lock:
        cacheado = _identity_cache.get(email)
        if cacheado and ahora - cacheado[2] < _IDENTITY_CACHE_TTL_SECONDS:
            return cacheado[0]

    identidad = _query_identidad_por_email(email)
    if not identidad:
        raise ValueError(f"actor_email '{email}' no corresponde a un usuario activo")
    user_id, display_name = identidad
    cachear_actor_identidad(email, user_id, display_name)
    return user_id

_MODO_PG_A_MOTOR = {"equal": "igual", "exact": "exacto", "percentage": "porcentaje"}
_MODO_MOTOR_A_PG = {v: k for k, v in _MODO_PG_A_MOTOR.items()}
_GROUP_LOCK_TIMEOUT = "5s"


class BloqueoGrupoTimeout(Exception):
    """El mutex transaccional del grupo no se pudo adquirir a tiempo."""


class SinGastosParaCerrar(Exception):
    """El snapshot transaccional no contiene gastos cerrables."""

# Mismo criterio que _es_movimiento_oficial_ledger (del webapp/backend/ledger.py
# de Sheets, ya retirado): el histórico de Splitwise se backfilleó a Postgres (origen='sync'
# en el migrador histórico, ya borrado) para no perder el
# dato crudo, pero MUCHAS de esas filas duplican una entrada oficial
# posterior del mismo gasto real -- confirmado en vivo el 19-ago-26 (ej.
# "Coto" $110.743 origen=sync vs "MERPAGOCOT" $110.743 origen=registros,
# mismo día, mismo monto). Sheets nunca las cuenta ni las muestra; acá se
# filtran en el único lugar por el que pasan todos los lectores
# (listar_movimientos) para que ningún endpoint tenga que acordarse de
# repetir el filtro. shared_settlements no tiene columna `origen` (nunca
# existió sync de pagos aparte de Splitwise) -- ahí el mismo criterio se
# aplica por `source_ref` empezando con "sw-", igual que el chequeo
# `identificador.startswith("sw-")` de _es_movimiento_oficial_ledger.
_ORIGENES_NO_OFICIALES = {"import", "sync", "splitwise"}


def _nombre_persona(fila: dict) -> str:
    """Clave legacy del motor: el full_name canonico de la persona."""
    return presentar_fila_identidad(fila)["full_name"]


@dataclass(frozen=True)
class ConflictoVersion(Exception):
    """Igual criterio que PUT /api/ledger/gastos/{id} en Sheets: 409, no 500."""
    expense_id: str
    version_esperada: int
    version_actual: int


class ConflictoIdempotencia(Exception):
    """La misma clave de pago se intento reutilizar con otros datos."""


class CierreActivoExistente(Exception):
    """El indice parcial rechazo un segundo cierre activo del mismo par."""


class CierrePeriodoSiguienteCerrado(Exception):
    """El carry de este cierre cae en un período que ya tiene su propio
    cierre activo (cerrar fuera de orden cronológico) -- insertarlo ahí
    dejaría ese cierre ya persistido con un net_amount que no refleja la
    plata trasladada, sin ningún aviso (hallazgo de auditoría, 17-sep-26)."""


@dataclass(frozen=True)
class PeriodoCerradoConcurrente(Exception):
    """El período se cerró ENTRE que el caller chequeó existe_cierre_activo
    y que esta escritura llegó a confirmarse -- mismo espíritu que
    ConflictoVersion (1-sep-26, bug real de concurrencia encontrado por
    Codex, ver Skills/ledger-recurrencias): el chequeo de "¿está cerrado?"
    ahora es parte de la MISMA transacción que la escritura (WHERE NOT
    EXISTS contra shared_period_closures), no una consulta separada de
    antes -- si alguien cerró el período en el medio, esta escritura se
    aborta en vez de aplicarse sobre un período que ya no está abierto."""
    row_id: str


class EmailIntegranteEnUso(Exception):
    """expected_email ya pertenece a otro placeholder no fusionable."""


@dataclass(frozen=True)
class ConexionIntegranteError(Exception):
    """La solicitud no se pudo resolver sin comprometer la atomicidad."""
    motivo: str


class SharedLedgerStore:
    def __init__(self, database_url: str):
        self._pool = AsyncConnectionPool(
            conninfo=database_url, min_size=0, max_size=5, open=False,
            kwargs={"row_factory": dict_row},
        )

    def pool_stats(self) -> dict:
        """Contadores del pool para correlacionar demoras con espera de
        conexión (instrumentación 8-oct-26, carga lenta de Compartido):
        ``requests_wait_ms``/``requests_num`` son acumulados desde el inicio
        del proceso, ``requests_waiting`` es instantáneo."""
        stats = self._pool.get_stats()
        return {k: stats.get(k, 0) for k in (
            "pool_size", "pool_available", "requests_waiting", "requests_num", "requests_wait_ms")}

    async def _ensure_open(self) -> None:
        if self._pool.closed:
            await self._pool.open()

    async def close(self) -> None:
        if not self._pool.closed:
            await self._pool.close()

    @staticmethod
    async def _bloquear_grupo(cur, group_id: str, user_id: str) -> None:
        """Configura RLS y toma el mutex del grupo, antes de cualquier
        lectura o escritura del ledger.

        Bug real (21-sep-26): la versión original mezclaba el
        set_request_context (side-effect de sesión) con la lectura de
        fincheck.groups -- protegida por RLS via is_group_member(), que
        depende de ESE mismo side-effect -- en un único statement con CTEs
        materializados. En producción (rol fincheck_app, no superuser) el
        INSERT posterior en shared_expenses/shared_recurrences fallaba
        siempre con "new row violates row-level security policy": ningún
        gasto compartido se pudo crear desde el 18-sep (commit del mutex)
        hasta hoy. Separar el set_request_context en su propio statement,
        que termina y confirma su side-effect ANTES de que el segundo
        statement lea la tabla protegida por RLS, elimina cualquier duda
        de orden de evaluación dentro de un mismo plan de Postgres.
        """
        await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
        try:
            await cur.execute(
                """WITH timeout AS MATERIALIZED (
                         SELECT set_config('lock_timeout', %s, true)
                       )
                       SELECT g.id
                       FROM fincheck.groups g, timeout
                       WHERE g.id = %s
                       FOR UPDATE OF g""",
                (_GROUP_LOCK_TIMEOUT, group_id),
            )
        except LockNotAvailable as exc:
            raise BloqueoGrupoTimeout(group_id) from exc

    @staticmethod
    async def _bloquear_grupo_de_gasto(cur, expense_id: str, user_id: str) -> None:
        """Como _bloquear_grupo, pero resolviendo el grupo desde el gasto en el
        mismo statement del FOR UPDATE (set_request_context va antes, aparte)."""
        await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
        try:
            await cur.execute(
                """WITH timeout AS MATERIALIZED (
                         SELECT set_config('lock_timeout', %s, true)
                       )
                       SELECT g.id
                       FROM fincheck.groups g, timeout
                       WHERE g.id = (SELECT group_id FROM fincheck.shared_expenses WHERE id = %s)
                       FOR UPDATE OF g""",
                (_GROUP_LOCK_TIMEOUT, expense_id),
            )
        except LockNotAvailable as exc:
            raise BloqueoGrupoTimeout(expense_id) from exc

    @staticmethod
    async def _bloquear_grupos_con_recurrencias(cur, user_id: str) -> None:
        """Toma en orden estable los mutex de grupos que el job materializará.

        Mismo fix que _bloquear_grupo: set_request_context en su propio
        statement, antes del que lee fincheck.groups bajo RLS."""
        await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
        try:
            await cur.execute(
                """WITH timeout AS MATERIALIZED (
                         SELECT set_config('lock_timeout', %s, true)
                       )
                       SELECT g.id
                       FROM fincheck.groups g, timeout
                       WHERE EXISTS (
                           SELECT 1
                           FROM fincheck.shared_recurrences r
                           JOIN fincheck.group_members gm ON gm.group_id=r.group_id
                           WHERE r.group_id=g.id AND gm.user_id=%s
                             AND gm.status='active' AND r.archived_at IS NULL
                       )
                       ORDER BY g.id
                       FOR UPDATE OF g""",
                (_GROUP_LOCK_TIMEOUT, user_id),
            )
        except LockNotAvailable as exc:
            raise BloqueoGrupoTimeout("recurrencias") from exc

    # ── Identidad / grupo ────────────────────────────────────────────────

    async def listar_relaciones(self, user_id: str) -> list[dict]:
        """Devuelve todos los grupos bilaterales activos del usuario."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                return await self._listar_relaciones_con_cursor(cur, user_id)

    @staticmethod
    async def _listar_relaciones_con_cursor(cur, user_id: str) -> list[dict]:
        await cur.execute(
            """SELECT g.id AS group_id, otra.id, otra.email, otra.display_name
               FROM fincheck.group_members propia
               JOIN fincheck.groups g ON g.id = propia.group_id
               JOIN fincheck.group_members otra_membresia
                 ON otra_membresia.group_id = propia.group_id
                AND otra_membresia.user_id <> propia.user_id
               JOIN fincheck.users otra ON otra.id = otra_membresia.user_id
               WHERE propia.user_id = %s AND propia.status = 'active'
                 AND otra.status <> 'merged'
                 AND g.archived_at IS NULL
               ORDER BY g.created_at, g.id, otra.display_name, otra.id""",
            (user_id,),
        )
        filas = await cur.fetchall()
        return [
            {**(identidad := presentar_fila_identidad(f)),
             "id": identidad["user_id"], "nombre": identidad["full_name"],
             "group_id": str(f["group_id"])}
            for f in filas
        ]

    async def cargar_compartido_completo(self, user_id: str) -> dict:
        """Snapshot de todas las relaciones usando una conexión/transacción."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                relaciones = await self._listar_relaciones_con_cursor(cur, user_id)
                group_ids = [r["group_id"] for r in relaciones]
                group_ids_pg = [UUID(group_id) for group_id in group_ids]
                datos = {
                    group_id: {"persona_por_user_id": {}, "movimientos": [], "cierres": [], "recurrencias": []}
                    for group_id in group_ids
                }
                if not group_ids:
                    return {"relaciones": relaciones, "por_group_id": datos}

                await cur.execute(
                    """SELECT gm.group_id, u.id, u.email, u.display_name
                       FROM fincheck.group_members gm
                       JOIN fincheck.users u ON u.id = gm.user_id
                       WHERE gm.group_id = ANY(%s) AND u.status <> 'merged'""",
                    (group_ids_pg,),
                )
                for fila in await cur.fetchall():
                    datos[str(fila["group_id"])]["persona_por_user_id"][str(fila["id"])] = _nombre_persona(fila)

                movimientos = await self._listar_movimientos_grupos_con_cursor(cur, group_ids)
                for group_id, filas in movimientos.items():
                    datos[group_id]["movimientos"] = filas

                await cur.execute(
                    "SELECT * FROM fincheck.shared_period_closures WHERE group_id = ANY(%s)",
                    (group_ids_pg,),
                )
                for fila in await cur.fetchall():
                    datos[str(fila["group_id"])]["cierres"].append(fila)

                await cur.execute(
                    """SELECT * FROM fincheck.shared_recurrences
                       WHERE group_id = ANY(%s) AND archived_at IS NULL""",
                    (group_ids_pg,),
                )
                for fila in await cur.fetchall():
                    datos[str(fila["group_id"])]["recurrencias"].append(fila)
                return {"relaciones": relaciones, "por_group_id": datos}

    async def group_y_personas(
        self, user_id: str, contraparte_user_id: Optional[str] = None,
    ) -> tuple[Optional[str], dict[str, str], dict[str, str]]:
        """Resuelve el grupo de la contraparte o el historico por default."""
        relaciones = await self.listar_relaciones(user_id)
        if contraparte_user_id and contraparte_user_id.strip():
            buscada = contraparte_user_id.strip()
            relacion = next((r for r in relaciones if r["user_id"] == buscada), None)
        else:
            # El grupo Martin-Daniela es el mas antiguo; 0019 crea los
            # nuevos bilaterales despues y por eso quedan siempre opt-in.
            relacion = relaciones[0] if relaciones else None
        if not relacion:
            return None, {}, {}

        group_id = relacion["group_id"]
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT u.id, u.email, u.display_name FROM fincheck.group_members gm
                       JOIN fincheck.users u ON u.id = gm.user_id
                       WHERE gm.group_id = %s AND u.status <> 'merged'""",
                    (group_id,),
                )
                filas = await cur.fetchall()
        persona_por_user_id = {str(f["id"]): _nombre_persona(f) for f in filas}
        user_id_por_persona = {v: k for k, v in persona_por_user_id.items()}
        return group_id, persona_por_user_id, user_id_por_persona

    async def crear_persona_bilateral(
        self, actor_user_id: str, display_name: str, expected_email: Optional[str] = None,
    ) -> tuple[str, str]:
        """Invoca la funcion atomica creada por la migracion 0019."""
        await self._ensure_open()
        try:
            async with self._pool.connection() as conn, conn.transaction():
                async with conn.cursor() as cur:
                    await cur.execute("SELECT fincheck.set_request_context(%s, false)", (actor_user_id,))
                    await cur.execute(
                        """SELECT persona_id, group_id
                           FROM fincheck.crear_persona_bilateral(%s, %s, %s)""",
                        (actor_user_id, display_name, expected_email),
                    )
                    fila = await cur.fetchone()
        except UniqueViolation as exc:
            raise EmailIntegranteEnUso() from exc
        return str(fila["persona_id"]), str(fila["group_id"])

    # ── Tarjetas propias/adicionales (card_signatures, 0024) ────────────
    # Reusa este store (no uno nuevo) porque necesita el mismo pool/patron
    # de RLS y las mismas personas que ya administra Compartido -- "Tomas"
    # de la tarjeta y "Tomas" del ledger son la misma fila de fincheck.users.

    async def resolver_card_signature(
        self, titular_user_id: str, banco: str, identificador: str,
    ) -> Optional[str]:
        """persona_user_id ya tageado para ese identificador, o None si el
        titular todavia no lo clasifico (el caller debe pedirselo)."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (titular_user_id,))
                await cur.execute(
                    """SELECT persona_user_id FROM fincheck.card_signatures
                       WHERE titular_user_id = %s AND banco = %s AND identificador = %s""",
                    (titular_user_id, banco, identificador),
                )
                fila = await cur.fetchone()
        return str(fila["persona_user_id"]) if fila else None

    async def tagear_card_signature(
        self, titular_user_id: str, banco: str, identificador: str, persona_user_id: str,
    ) -> Optional[dict]:
        """Guarda/actualiza a quien pertenece ese identificador -- upsert
        por (titular_user_id, banco, identificador), nunca duplica. Borra
        también la fila de card_pending (si había una) y la devuelve
        ({nombre_pdf, monto_texto, mes_str}) -- el caller (webapp/backend/
        main.py) la usa para escribir el lump-sum de GASTOS TC en
        RETROACTIVO si la tarjeta se tageó DESPUÉS del import (bug real,
        26-ago-26: tagear a Bea tarde no le escribía el monto a ningún
        lado, "Tarjeta compartida" en /pagos seguía en $0). None si no
        había ninguna fila pendiente (ya estaba tageada, o se re-tagea)."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (titular_user_id,))
                # `banco` conserva el nombre historico del contrato, pero en
                # card_signatures contiene la red canonica (VISA/MC/AMEX).
                # El tageo ensena el alias generico sin un seed separado.
                await cur.execute(
                    """INSERT INTO fincheck.card_aliases
                           (titular_user_id, alias_normalized, network, bank)
                       VALUES (%s, lower(btrim(%s)), upper(btrim(%s)), NULL)
                       ON CONFLICT (alias_normalized, bank)
                       DO UPDATE SET network = EXCLUDED.network,
                                     active = true, updated_at = now()""",
                    (titular_user_id, banco, banco),
                )
                await cur.execute(
                    """INSERT INTO fincheck.card_signatures
                           (titular_user_id, banco, identificador, persona_user_id)
                       VALUES (%s, %s, %s, %s)
                       ON CONFLICT (titular_user_id, banco, identificador)
                       DO UPDATE SET persona_user_id = EXCLUDED.persona_user_id, updated_at = now()""",
                    (titular_user_id, banco, identificador, persona_user_id),
                )
                await cur.execute(
                    """DELETE FROM fincheck.card_pending
                       WHERE titular_user_id = %s AND banco = %s AND identificador = %s
                       RETURNING nombre_pdf, monto_texto, mes_str""",
                    (titular_user_id, banco, identificador),
                )
                fila = await cur.fetchone()
        return dict(fila) if fila else None

    async def marcar_card_pendiente(
        self, titular_user_id: str, banco: str, identificador: str, nombre_pdf: str, monto_texto: str, mes_str: str,
    ) -> None:
        """Registra (o refresca nombre/monto/mes de) un identificador visto
        en un PDF que todavía no tiene card_signature -- así `listar_card_
        pendientes` puede repoblar la pantalla de clasificación aunque el
        usuario haya salido de Registros desde que subió el PDF (bug real
        reportado por Martin, 26-ago-26: `pendientes_clasificar` solo vivía
        en la respuesta de ESE upload, en memoria del frontend). `mes_str`
        (mismo bucket "ago-26" que ya usa GASTOS TC) permite escribir el
        lump-sum retroactivo al tagear -- ver `tagear_card_signature`."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (titular_user_id,))
                await cur.execute(
                    """INSERT INTO fincheck.card_pending
                           (titular_user_id, banco, identificador, nombre_pdf, monto_texto, mes_str)
                       VALUES (%s, %s, %s, %s, %s, %s)
                       ON CONFLICT (titular_user_id, banco, identificador)
                       DO UPDATE SET nombre_pdf = EXCLUDED.nombre_pdf, monto_texto = EXCLUDED.monto_texto,
                                     mes_str = EXCLUDED.mes_str, detectado_en = now()""",
                    (titular_user_id, banco, identificador, nombre_pdf, monto_texto, mes_str),
                )

    async def listar_card_pendientes(self, titular_user_id: str) -> list[dict]:
        """[{banco, identificador, nombre_pdf, monto_texto}, ...] -- mismo
        shape que `pendientes_clasificar` en el resultado del import, para
        que el frontend pueda tratarlas igual (ver SubirResumenCards)."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (titular_user_id,))
                await cur.execute(
                    """SELECT banco, identificador, nombre_pdf, monto_texto FROM fincheck.card_pending
                       WHERE titular_user_id = %s ORDER BY detectado_en""",
                    (titular_user_id,),
                )
                return [dict(f) for f in await cur.fetchall()]

    async def listar_card_signatures(self, titular_user_id: str) -> list[dict]:
        """[{banco, identificador, user_id, full_name, first_name}, ...] --
        TODAS las tarjetas ya tageadas (incluidas las propias) para poder
        corregirlas después (pedido de Martin, 26-ago-26: "si hoy me
        confundo no hay vuelta atrás" -- toda función debe poder
        modificarse, no solo cargarse una vez). Reasignar reusa el mismo
        POST /api/tarjetas/clasificar (tagear_card_signature ya hace
        upsert, no hace falta un endpoint de edición aparte)."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (titular_user_id,))
                await cur.execute(
                    """SELECT cs.banco, cs.identificador, cs.persona_user_id, u.display_name
                       FROM fincheck.card_signatures cs
                       JOIN fincheck.users u ON u.id = cs.persona_user_id
                       WHERE cs.titular_user_id = %s
                       ORDER BY cs.banco, cs.identificador""",
                    (titular_user_id,),
                )
                filas = await cur.fetchall()
        return [
            {"banco": f["banco"], "identificador": f["identificador"],
             **(identidad := presentar_identidad(f["persona_user_id"], f["display_name"])),
             "persona_user_id": identidad["user_id"], "persona_nombre": identidad["full_name"]}
            for f in filas
        ]

    async def listar_adicionales(self, titular_user_id: str) -> list[dict]:
        """[{user_id, full_name, first_name}, ...] -- personas distintas
        del titular que ya tienen al menos una tarjeta tageada (para
        mostrarlas siempre en "Tarjeta compartida", incluso con $0 el mes
        que no gastaron -- ver services/adicionales.py::montos_por_adicional)."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (titular_user_id,))
                await cur.execute(
                    """SELECT DISTINCT cs.persona_user_id, u.display_name
                       FROM fincheck.card_signatures cs
                       JOIN fincheck.users u ON u.id = cs.persona_user_id
                       WHERE cs.titular_user_id = %s AND cs.persona_user_id <> %s
                       ORDER BY u.display_name""",
                    (titular_user_id, titular_user_id),
                )
                filas = await cur.fetchall()
        return [
            {**(identidad := presentar_identidad(f["persona_user_id"], f["display_name"])),
             "persona_user_id": identidad["user_id"], "nombre": identidad["full_name"]}
            for f in filas
        ]

    # ── Patrones de PDF aprendidos (pdf_line_patterns, 0025) ─────────────
    # Etapa 2 del checklist de completitud (ver services/pdf_estado_cuenta.py)
    # -- cuando un campo de header no se pudo leer con los regex conocidos,
    # se resuelve con Claude UNA vez y, si el regex que propone se
    # autovalida, queda guardado acá -- dato, no hardcodeo (mismo criterio
    # que card_signatures arriba).

    async def resolver_patron_aprendido(self, titular_user_id: str, banco: str, campo: str) -> Optional[str]:
        """El regex ya aprendido para ese campo, o None si todavía no se
        vio este formato (el caller debe intentar con Claude)."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (titular_user_id,))
                await cur.execute(
                    """SELECT patron_regex FROM fincheck.pdf_line_patterns
                       WHERE titular_user_id = %s AND banco = %s AND campo = %s""",
                    (titular_user_id, banco, campo),
                )
                fila = await cur.fetchone()
        return fila["patron_regex"] if fila else None

    async def guardar_patron_aprendido(self, titular_user_id: str, banco: str, campo: str, patron_regex: str) -> None:
        """Upsert por (titular_user_id, banco, campo) -- si el mismo campo
        vuelve a fallar con un formato distinto, el regex nuevo (ya
        validado por el caller) reemplaza al viejo."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (titular_user_id,))
                await cur.execute(
                    """INSERT INTO fincheck.pdf_line_patterns (titular_user_id, banco, campo, patron_regex)
                       VALUES (%s, %s, %s, %s)
                       ON CONFLICT (titular_user_id, banco, campo)
                       DO UPDATE SET patron_regex = EXCLUDED.patron_regex, updated_at = now()""",
                    (titular_user_id, banco, campo, patron_regex),
                )

    # ── resumen_nro canónico de Mastercard (pdf_master_resumen_identity, 0038) ──
    # Generaliza external_ref_legado_fn (services/pdf_estado_cuenta.py::
    # procesar_pdf_bna_master): resumen_nro se re-extrae en cada lectura del
    # PDF y el fallback a Claude no es 100% determinístico, así que dos
    # lecturas del MISMO PDF pueden armar un external_ref distinto. La huella
    # es un hash del TEXTO completo (no campos de header sueltos, que además
    # de poder fallar su propia extracción, dos resúmenes DISTINTOS podrían
    # compartir por casualidad) -- identifica que es literalmente el mismo
    # archivo. A diferencia de existe_instalment_cubierto (que a propósito no
    # compara por contenido de un consumo suelto, riesgo de fusionar dos
    # compras reales distintas), acá el fingerprint es del PDF entero.

    async def resolver_resumen_nro_canonico(self, titular_user_id: str, texto_hash: str) -> Optional[str]:
        """El resumen_nro ya fijado para este PDF, o None si todavía no se
        fijó ninguno (ni esta lectura resolvió uno real para intentarlo)."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (titular_user_id,))
                await cur.execute(
                    """SELECT resumen_nro FROM fincheck.pdf_master_resumen_identity
                       WHERE titular_user_id = %s AND texto_hash = %s""",
                    (titular_user_id, texto_hash),
                )
                fila = await cur.fetchone()
        return fila["resumen_nro"] if fila else None

    async def fijar_resumen_nro_canonico(self, titular_user_id: str, texto_hash: str, candidato: str) -> str:
        """Upsert atómico: el primer resumen_nro que gana la carrera por
        este hash queda fijo para siempre -- ON CONFLICT DO UPDATE (no DO
        NOTHING) para que RETURNING siempre traiga el ganador real, incluso
        con dos lecturas concurrentes del mismo PDF resolviendo valores
        distintos al mismo tiempo (una sola query, sin ventana entre leer
        y escribir)."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (titular_user_id,))
                await cur.execute(
                    """INSERT INTO fincheck.pdf_master_resumen_identity (titular_user_id, texto_hash, resumen_nro)
                       VALUES (%s, %s, %s)
                       ON CONFLICT (titular_user_id, texto_hash)
                       DO UPDATE SET resumen_nro = fincheck.pdf_master_resumen_identity.resumen_nro
                       RETURNING resumen_nro""",
                    (titular_user_id, texto_hash, candidato),
                )
                fila = await cur.fetchone()
        return fila["resumen_nro"]

    async def nombre_persona(self, actor_user_id: str, persona_user_id: str) -> Optional[str]:
        """display_name de una persona ya vinculada (co-miembro de algun
        grupo bilateral con actor_user_id, o el propio actor) -- para armar
        el "nombre_corto" del lump-sum de GASTOS TC sin depender de
        listar_relaciones (evita reconstruir el mapa completo por una sola
        consulta)."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (actor_user_id,))
                await cur.execute(
                    "SELECT display_name FROM fincheck.users WHERE id = %s", (persona_user_id,),
                )
                fila = await cur.fetchone()
        return presentar_identidad(persona_user_id, fila["display_name"])["full_name"] if fila else None

    async def miembros(self, group_id: str, user_id: str) -> list[dict]:
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT u.id, u.email, u.display_name, u.claimed_at, u.expected_email, gm.status
                       FROM fincheck.group_members gm
                       JOIN fincheck.users u ON u.id = gm.user_id
                       WHERE gm.group_id = %s AND u.status <> 'merged'
                       ORDER BY u.display_name, u.email""",
                    (group_id,),
                )
                filas = await cur.fetchall()
        return [
            {**presentar_fila_identidad(f),
             "estado": f["status"], "claimed": f["claimed_at"] is not None,
             "expected_email": f["expected_email"]}
            for f in filas
        ]

    async def asignar_email_integrante(
        self, actor_user_id: str, persona_user_id: str, expected_email: Optional[str],
        confirmar_conexion: bool = False,
    ) -> dict:
        """Completa o cambia el expected_email de un integrante placeholder
        ya creado (0019 lo declaraba opcional "se puede completar después"
        pero nunca hubo una función para hacerlo -- ver migración 0029 y
        crear_persona_bilateral, mismas reglas de seguridad). `None`/string
        vacío limpia el mail reservado."""
        await self._ensure_open()
        try:
            async with self._pool.connection() as conn, conn.transaction():
                async with conn.cursor() as cur:
                    await cur.execute("SELECT fincheck.set_request_context(%s, false)", (actor_user_id,))
                    await cur.execute(
                        """SELECT resultado, real_user_id, real_display_name, connection_request_id
                           FROM fincheck.asignar_email_integrante(%s, %s, %s, %s)""",
                        (actor_user_id, persona_user_id, expected_email, confirmar_conexion),
                    )
                    fila = await cur.fetchone()
        except UniqueViolation as exc:
            raise EmailIntegranteEnUso() from exc
        except psycopg.Error as exc:
            diagnostico = getattr(exc, "diag", None)
            mensaje = getattr(diagnostico, "message_primary", None) or str(exc)
            raise ConexionIntegranteError(mensaje) from exc
        return {
            "resultado": fila["resultado"],
            "real_user_id": str(fila["real_user_id"]) if fila["real_user_id"] else None,
            "real_display_name": fila["real_display_name"],
            "connection_request_id": (
                str(fila["connection_request_id"]) if fila["connection_request_id"] else None
            ),
        }

    async def listar_conexiones(self, user_id: str) -> list[dict]:
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute("SELECT * FROM fincheck.listar_conexiones(%s)", (user_id,))
                filas = await cur.fetchall()
        return [
            {
                "id": str(f["id"]),
                "rol": "recibido" if str(f["real_user_id"]) == user_id else "enviado",
                "placeholder_name": f["placeholder_name"],
                "real_name": f["real_name"],
                "actor_name": f["actor_name"] or f["initiator_name"],
                "status": f["status"],
                "created_at": f["created_at"].isoformat(),
                "resolved_at": f["resolved_at"].isoformat() if f["resolved_at"] else None,
            }
            for f in filas
        ]

    async def aceptar_conexion(self, request_id: str, user_id: str) -> None:
        await self._resolver_conexion("fusionar_integrante", request_id, user_id)

    async def rechazar_conexion(self, request_id: str, user_id: str) -> None:
        await self._resolver_conexion("rechazar_conexion", request_id, user_id)

    async def _resolver_conexion(self, funcion: str, request_id: str, user_id: str) -> None:
        await self._ensure_open()
        try:
            async with self._pool.connection() as conn, conn.transaction():
                async with conn.cursor() as cur:
                    await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                    await cur.execute(
                        f"SELECT fincheck.{funcion}(%s, %s)",
                        (request_id, user_id),
                    )
        except psycopg.Error as exc:
            diagnostico = getattr(exc, "diag", None)
            mensaje = getattr(diagnostico, "message_primary", None) or str(exc)
            raise ConexionIntegranteError(mensaje) from exc

    async def archivar_integrante(self, group_id: str, target_user_id: str, actor_user_id: str) -> None:
        """`status='left'` (mismo CHECK que ya define group_members) --
        equivalente a "archivado" en LEDGER_INTEGRANTES. El caller ya
        valida que no sea el propio actor y que no tenga saldo pendiente
        (webapp/backend/shared_ledger_pg.py), acá solo se persiste."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (actor_user_id,))
                await cur.execute(
                    "UPDATE fincheck.group_members SET status='left' WHERE group_id=%s AND user_id=%s",
                    (group_id, target_user_id),
                )

    async def reactivar_integrante(self, group_id: str, target_user_id: str, actor_user_id: str) -> None:
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (actor_user_id,))
                await cur.execute(
                    "UPDATE fincheck.group_members SET status='active' WHERE group_id=%s AND user_id=%s",
                    (group_id, target_user_id),
                )

    # ── Lectura: gastos + participantes -> dicts "movimiento" ───────────

    @staticmethod
    def _fila_a_movimiento(fila: dict, participantes: list[dict]) -> dict:
        pagado_por = str(fila["paid_by"])
        participantes_user_ids = [str(p["user_id"]) for p in participantes]
        modo = _MODO_PG_A_MOTOR.get(fila["split_mode"], fila["split_mode"])
        if modo == "exacto":
            splits = {
                str(p["user_id"]): float(p["share_amount"])
                for p in participantes
            }
        elif modo == "porcentaje":
            splits = {
                str(p["user_id"]): float(p["share_percentage"] or 0)
                for p in participantes
            }
        else:
            splits = {}
        mov = {
            "id": str(fila["id"]),
            "fecha_serial": fila["occurred_on"].toordinal(),
            "fecha": fila["occurred_on"].isoformat(),
            "descripcion": fila["description"],
            "categoria": fila["category"],
            "moneda": fila["currency"],
            "monto": float(fila["amount"]),
            "pagado_por": pagado_por,
            "participantes": participantes_user_ids,
            "modo": modo,
            "splits": splits,
            "es_pago": False,
            "estado": "activo" if fila["deleted_at"] is None else "papelera",
            "periodo": fila.get("period"),
            "serie_id": str(fila["recurrence_id"]) if fila.get("recurrence_id") else None,
            "ocurrencia_n": fila.get("occurrence_n"),
            "ocurrencias_total": fila.get("occurrences_total"),
            "origen": fila.get("origen"),
            "creado_por": str(fila["created_by"]),
            "version": fila["version"],
            "actualizado_en": fila["updated_at"].isoformat() if fila.get("updated_at") else None,
            "creado_en": fila["created_at"].isoformat() if fila.get("created_at") else None,
            "eliminado_en": _fmt_ar(fila.get("deleted_at")),
        }
        # "partes" (1-sep-26, pedido de Martin: "que en GC no diga solo el
        # total de cada gasto, sino cuánto corresponde a cada uno") -- monto
        # real por persona SIEMPRE, incluso en modo "igual" (donde `splits`
        # queda vacío arriba, solo se llena para exacto/porcentaje porque
        # ahí GastoLedgerForm lo necesita tal cual para reconstruir el
        # formulario de edición). compute_shares es el MISMO motor que ya
        # usa calc_balances_persona para los saldos reales -- nunca
        # reimplementar el reparto en el frontend, evita que la UI muestre
        # un número distinto del que de verdad mueve el saldo.
        mov["partes"] = compute_shares(mov)
        return mov

    @staticmethod
    def _fila_a_movimiento_pago(fila: dict) -> dict:
        pagado_por = str(fila["paid_by"])
        receptor = str(fila["paid_to"])
        return {
            "id": str(fila["id"]),
            "fecha_serial": fila["occurred_on"].toordinal(),
            "fecha": fila["occurred_on"].isoformat(),
            "descripcion": "Pago",
            "categoria": "",
            "moneda": fila["currency"],
            "monto": float(fila["amount"]),
            "pagado_por": pagado_por,
            "participantes": [receptor],
            "modo": "igual",
            "splits": {},
            "es_pago": True,
            "estado": "activo" if fila["deleted_at"] is None else "papelera",
            "periodo": fila.get("period"),
            "creado_por": str(fila["created_by"]),
            "creado_en": fila["created_at"].isoformat() if fila.get("created_at") else None,
            "eliminado_en": _fmt_ar(fila.get("deleted_at")),
        }

    async def listar_movimientos(self, group_id: str, user_id: str, incluir_papelera: bool = True) -> list[dict]:
        """Gastos + settlements del grupo, ya traducidos a dicts "movimiento"
        (mismo shape que consumían finance/split_ledger.py y
        finance/ledger_periodos.py contra LEDGER_COMPARTIDO)."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                movimientos = await self._listar_movimientos_con_cursor(cur, group_id)

        if not incluir_papelera:
            movimientos = [m for m in movimientos if m["estado"] == "activo"]
        return movimientos

    async def _listar_movimientos_con_cursor(self, cur, group_id: str) -> list[dict]:
        """Lee el snapshot del ledger usando el cursor transaccional recibido."""
        return (await self._listar_movimientos_grupos_con_cursor(cur, [group_id]))[group_id]

    async def _listar_movimientos_grupos_con_cursor(self, cur, group_ids: list[str]) -> dict[str, list[dict]]:
        """Lee y traduce movimientos de varios grupos con consultas batcheadas."""
        group_ids_pg = [UUID(str(group_id)) for group_id in group_ids]
        await cur.execute("SELECT * FROM fincheck.shared_expenses WHERE group_id = ANY(%s)", (group_ids_pg,))
        gastos = await cur.fetchall()
        await cur.execute(
            """SELECT * FROM fincheck.shared_expense_participants
               WHERE expense_id = ANY(%s)""",
            ([g["id"] for g in gastos],),
        )
        participantes_por_gasto: dict[str, list[dict]] = {}
        for p in await cur.fetchall():
            participantes_por_gasto.setdefault(str(p["expense_id"]), []).append(p)
        await cur.execute("SELECT * FROM fincheck.shared_settlements WHERE group_id = ANY(%s)", (group_ids_pg,))
        pagos = await cur.fetchall()

        movimientos = {str(group_id): [] for group_id in group_ids}
        for gasto in gastos:
            if (gasto.get("origen") or "") not in _ORIGENES_NO_OFICIALES:
                group_id = str(gasto.get("group_id") or group_ids[0])
                movimientos[group_id].append(
                    self._fila_a_movimiento(gasto, participantes_por_gasto.get(str(gasto["id"]), []))
                )
        for pago in pagos:
            if not str(pago.get("source_ref") or "").startswith("sw-"):
                group_id = str(pago.get("group_id") or group_ids[0])
                movimientos[group_id].append(self._fila_a_movimiento_pago(pago))
        return movimientos

    async def obtener_gasto(self, expense_id: str, user_id: str) -> Optional[dict]:
        """Fila cruda (no traducida a movimiento) -- para editar con control
        de versión, donde hace falta el `version`/`group_id` reales."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute("SELECT * FROM fincheck.shared_expenses WHERE id = %s", (expense_id,))
                return await cur.fetchone()

    async def obtener_settlement(self, settlement_id: str, user_id: str) -> Optional[dict]:
        """Fila cruda de un pago, para papelera/restauracion recuperables."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    "SELECT * FROM fincheck.shared_settlements WHERE id = %s", (settlement_id,)
                )
                return await cur.fetchone()

    async def obtener_versiones_gastos_futuros(self, expense_id: str, user_id: str) -> dict[str, int]:
        """Snapshot optimista de la ocurrencia indicada y sus hermanas futuras."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT objetivo.id, objetivo.version
                       FROM fincheck.shared_expenses actual
                       JOIN fincheck.shared_expenses objetivo
                         ON objetivo.recurrence_id=actual.recurrence_id
                        AND objetivo.occurrence_n >= actual.occurrence_n
                       WHERE actual.id=%s AND actual.recurrence_id IS NOT NULL
                         AND objetivo.deleted_at IS NULL
                       ORDER BY objetivo.occurrence_n""",
                    (expense_id,),
                )
                return {str(fila["id"]): fila["version"] for fila in await cur.fetchall()}

    # ── Escritura: gastos ────────────────────────────────────────────────

    async def crear_gasto(
        self, *, group_id: str, user_id: str, descripcion: str, categoria: str, moneda: str,
        monto: float, occurred_on: date, pagado_por_user_id: str, participantes_user_ids: list[str],
        modo: str, splits_por_user_id: dict[str, dict[str, Optional[float]]], periodo: Optional[str] = None,
        origen: Optional[str] = None, recurrence_id: Optional[str] = None,
        occurrence_n: Optional[int] = None, occurrences_total: Optional[int] = None,
        source_ref: Optional[str] = None, retornar_insertado: bool = False,
        liberar_inactivo: bool = False,
    ) -> str | tuple[str, bool]:
        """`modo` en el vocabulario del motor (igual/exacto/porcentaje), se
        traduce acá a `split_mode` en inglés (vocabulario de la tabla).
        `splits_por_user_id` YA viene keyed por user_id, forma
        `{user_id: {"amount": float, "percentage": float|None}}`.
        `share_amount` es NOT NULL en la tabla incluso en modo igual/
        porcentaje: el caller ya precalculó el monto resultante con
        `compute_shares` -- acá solo se persiste, no se recalcula.

        `source_ref` (id de LEDGER_COMPARTIDO, ej. "lg-xxxx"): idempotente
        vía el índice único parcial `(group_id, source_ref)` -- reintentar
        el espejo con el mismo id de Sheets nunca duplica, devuelve la fila
        ya existente en vez de insertar de nuevo (mismo patrón que
        transactions_user_source_ref_uq, migración 0008).

        `retornar_insertado` (13-sep-26, punto que este mismo método ya
        dejaba anotado el 9-sep-26 en shared_ledger_pg.py::
        compartir_movimiento_pendiente: "si se vuelve un problema real,
        sumarle a crear_gasto el mismo flag creado_ahora que ya tiene el
        recurrente"): False por default para no romper al otro caller
        (ledger_crear, webapp/backend/shared_ledger_pg.py, que nunca manda
        source_ref y siempre inserta). Con True, devuelve
        (expense_id, insertado) -- insertado=False cuando el ON CONFLICT
        devolvió una fila ya existente, para que el caller no reporte un
        alta que en los hechos fue un no-op idempotente."""
        modo_pg = _MODO_MOTOR_A_PG[modo]
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await self._bloquear_grupo(cur, group_id, user_id)
                if liberar_inactivo and source_ref:
                    await self._liberar_source_ref_inactivo_con_cursor(cur, group_id, source_ref)
                await cur.execute(
                    """INSERT INTO fincheck.shared_expenses
                       (group_id, description, category, occurred_on, amount, currency,
                        paid_by, split_mode, created_by, period, origen,
                        recurrence_id, occurrence_n, occurrences_total, source_ref)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                       ON CONFLICT (group_id, source_ref) WHERE source_ref IS NOT NULL DO NOTHING
                       RETURNING id""",
                    (group_id, descripcion, categoria, occurred_on, monto, moneda,
                     pagado_por_user_id, modo_pg, user_id, periodo, origen,
                     recurrence_id, occurrence_n, occurrences_total, source_ref),
                )
                fila = await cur.fetchone()
                if not fila:
                    await cur.execute(
                        "SELECT id FROM fincheck.shared_expenses WHERE group_id=%s AND source_ref=%s",
                        (group_id, source_ref),
                    )
                    expense_id = str((await cur.fetchone())["id"])
                    return (expense_id, False) if retornar_insertado else expense_id
                expense_id = fila["id"]
                await cur.executemany(
                    """INSERT INTO fincheck.shared_expense_participants
                       (expense_id, user_id, share_amount, share_percentage)
                       VALUES (%s,%s,%s,%s)""",
                    [
                        (expense_id, uid, splits_por_user_id.get(uid, {}).get("amount"),
                         splits_por_user_id.get(uid, {}).get("percentage"))
                        for uid in participantes_user_ids
                    ],
                )
        return (str(expense_id), True) if retornar_insertado else str(expense_id)

    async def editar_gasto(
        self, *, expense_id: str, user_id: str, version_esperada: int, descripcion: str,
        categoria: str, moneda: str, monto: float, occurred_on: date, pagado_por_user_id: str,
        participantes_user_ids: list[str], modo: str, splits_por_user_id: dict[str, dict],
        periodo: Optional[str],
    ) -> None:
        """Mismo vocabulario que crear_gasto: `splits_por_user_id` ya viene
        keyed por user_id, el caller la arma con compute_shares."""
        modo_pg = _MODO_MOTOR_A_PG[modo]
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """UPDATE fincheck.shared_expenses e SET
                         description=%s, category=%s, occurred_on=%s, amount=%s, currency=%s,
                         paid_by=%s, split_mode=%s, period=%s, version=version+1, updated_at=now()
                       WHERE id=%s AND version=%s
                         AND NOT EXISTS (
                             SELECT 1 FROM fincheck.shared_period_closures c
                             WHERE c.group_id=e.group_id AND c.period=e.period
                               AND c.currency=e.currency AND c.reverted_at IS NULL
                         )
                         AND NOT EXISTS (
                             -- Guarda el período DESTINO, no solo el actual -- una edición
                             -- puede mover el gasto a un período ya cerrado (ej. corregir la
                             -- fecha), no solo quedarse en uno que se cierra mientras edita
                             -- (bug real, 1-sep-26, hallazgo de Codex en la revisión).
                             SELECT 1 FROM fincheck.shared_period_closures c
                             WHERE c.group_id=e.group_id AND c.period=%s
                               AND c.currency=%s AND c.reverted_at IS NULL
                         )
                       RETURNING version""",
                    (descripcion, categoria, occurred_on, monto, moneda, pagado_por_user_id,
                     modo_pg, periodo, expense_id, version_esperada, periodo, moneda),
                )
                fila = await cur.fetchone()
                if not fila:
                    await self._lanzar_si_periodo_cerro_gasto(cur, expense_id, periodo, moneda)
                    await cur.execute("SELECT version FROM fincheck.shared_expenses WHERE id=%s", (expense_id,))
                    actual = await cur.fetchone()
                    raise ConflictoVersion(
                        expense_id=expense_id, version_esperada=version_esperada,
                        version_actual=actual["version"] if actual else -1,
                    )
                await cur.execute(
                    "DELETE FROM fincheck.shared_expense_participants WHERE expense_id=%s", (expense_id,)
                )
                await cur.executemany(
                    """INSERT INTO fincheck.shared_expense_participants
                       (expense_id, user_id, share_amount, share_percentage)
                       VALUES (%s,%s,%s,%s)""",
                    [
                        (expense_id, uid, splits_por_user_id.get(uid, {}).get("amount"),
                         splits_por_user_id.get(uid, {}).get("percentage"))
                        for uid in participantes_user_ids
                    ],
                )

    async def editar_gastos_futuros(
        self, *, expense_id: str, user_id: str, versiones_esperadas: dict[str, int], descripcion_base: str,
        categoria: str, moneda: str, monto: float, occurred_on: date, pagado_por_user_id: str,
        participantes_user_ids: list[str], modo: str, splits_por_user_id: dict[str, dict],
        splits_persona: Optional[dict],
    ) -> int:
        """Edita una ocurrencia y las siguientes, preservando su separación mensual."""
        modo_pg = _MODO_MOTOR_A_PG[modo]
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                # Mismo orden que materializar_proximas_recurrencias: mutex de
                # grupo ANTES de lockear filas. Sin esto el materializador podía
                # leer la plantilla vieja, insertar una ocurrencia que esta
                # edición no vio y dejarla con el payload anterior.
                await self._bloquear_grupo_de_gasto(cur, expense_id, user_id)
                await cur.execute(
                    """SELECT objetivo.id, objetivo.occurred_on, objetivo.occurrence_n,
                               objetivo.occurrences_total, actual.occurred_on AS actual_occurred_on,
                               objetivo.version, actual.recurrence_id, objetivo.group_id,
                               EXISTS (
                                   SELECT 1 FROM fincheck.shared_period_closures c
                                   WHERE c.group_id=objetivo.group_id AND c.period=objetivo.period
                                     AND c.currency=objetivo.currency AND c.reverted_at IS NULL
                               ) AS periodo_cerrado
                       FROM fincheck.shared_expenses actual
                       JOIN fincheck.shared_expenses objetivo
                         ON objetivo.recurrence_id=actual.recurrence_id
                        AND objetivo.occurrence_n >= actual.occurrence_n
                       WHERE actual.id=%s AND actual.recurrence_id IS NOT NULL
                         AND objetivo.deleted_at IS NULL
                       ORDER BY objetivo.occurrence_n FOR UPDATE""",
                    (expense_id,),
                )
                filas = await cur.fetchall()
                versiones_actuales = {str(fila["id"]): fila["version"] for fila in filas}
                ids_afectados = set(versiones_actuales) | set(versiones_esperadas)
                for id_afectado in ids_afectados:
                    esperada = versiones_esperadas.get(id_afectado, -1)
                    actual = versiones_actuales.get(id_afectado, -1)
                    if actual != esperada:
                        raise ConflictoVersion(id_afectado, esperada, actual)
                # SELECT ... FOR UPDATE ya lockeó estas filas -- si alguna
                # pertenece a un período que se cerró justo antes de este
                # lock, se aborta el lote entero (mismo bug real de
                # concurrencia que marcar_papelera_gasto, 1-sep-26, Codex).
                for fila in filas:
                    if fila["periodo_cerrado"]:
                        raise PeriodoCerradoConcurrente(str(fila["id"]))
                delta_meses = ((occurred_on.year - filas[0]["actual_occurred_on"].year) * 12
                               + occurred_on.month - filas[0]["actual_occurred_on"].month)
                meses = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")
                # Precalcula TODOS los destinos antes de escribir nada -- un
                # editar_gastos_futuros que edita fechas puede mover cada
                # ocurrencia a un período DISTINTO del actual (ej. correr la
                # serie un mes), así que el chequeo de arriba (período de
                # ORIGEN) no alcanza -- hay que validar el período DESTINO de
                # cada una antes de tocar la primera fila del lote (bug real,
                # 1-sep-26, hallazgo de Codex en la revisión).
                planificadas = []
                for fila in filas:
                    base = fila["occurred_on"]
                    total_meses = base.year * 12 + base.month - 1 + delta_meses
                    anio, mes_cero = divmod(total_meses, 12)
                    nueva_fecha = date(anio, mes_cero + 1, min(base.day, calendar.monthrange(anio, mes_cero + 1)[1]))
                    numero, total = fila["occurrence_n"], fila["occurrences_total"]
                    descripcion = f"{descripcion_base} ({numero}/{total})" if total else f"{descripcion_base} {meses[mes_cero]}-{str(anio)[-2:]}"
                    periodo = f"{meses[mes_cero]}-{str(anio)[-2:]}"
                    planificadas.append((fila, nueva_fecha, periodo, descripcion))
                for fila, _nueva_fecha, periodo, _descripcion in planificadas:
                    await cur.execute(
                        """SELECT 1 FROM fincheck.shared_period_closures
                           WHERE group_id=%s AND period=%s AND currency=%s AND reverted_at IS NULL""",
                        (fila["group_id"], periodo, moneda),
                    )
                    if await cur.fetchone():
                        raise PeriodoCerradoConcurrente(str(fila["id"]))
                for fila, nueva_fecha, periodo, descripcion in planificadas:
                    await cur.execute(
                        """UPDATE fincheck.shared_expenses SET description=%s, category=%s,
                             occurred_on=%s, amount=%s, currency=%s, paid_by=%s, split_mode=%s,
                             period=%s, version=version+1, updated_at=now() WHERE id=%s""",
                        (descripcion, categoria, nueva_fecha, monto, moneda, pagado_por_user_id,
                         modo_pg, periodo, fila["id"]),
                    )
                    await cur.execute("DELETE FROM fincheck.shared_expense_participants WHERE expense_id=%s", (fila["id"],))
                    await cur.executemany(
                        """INSERT INTO fincheck.shared_expense_participants
                           (expense_id, user_id, share_amount, share_percentage) VALUES (%s,%s,%s,%s)""",
                        [(fila["id"], uid, splits_por_user_id.get(uid, {}).get("amount"),
                          splits_por_user_id.get(uid, {}).get("percentage")) for uid in participantes_user_ids],
                    )
                # La plantilla alimenta al materializador de series mensuales:
                # debe cambiar en la misma transaccion que sus ocurrencias.
                recurrence_id = filas[0]["recurrence_id"]
                await cur.execute(
                    """UPDATE fincheck.shared_recurrences SET
                         description=%s, category=%s,
                         amount=CASE
                           WHEN recurrence_type='fija' AND amount_type='total'
                             AND total_occurrences IS NOT NULL
                           THEN %s * total_occurrences
                           ELSE %s
                         END,
                         split_mode=%s, splits=%s,
                         currency=%s, paid_by=%s, participant_ids=%s
                       WHERE id=%s""",
                    (descripcion_base, categoria, monto, monto, modo_pg,
                     json.dumps(splits_persona) if splits_persona else None,
                     moneda, pagado_por_user_id, participantes_user_ids, recurrence_id),
                )
                # El materializador calcula start_period + (n_ultima - 1): se
                # reancla desde la última ocurrencia afectada para respetar
                # huecos previos y que la próxima = período de la última + 1 mes.
                # Anclar desde la primera editada puede duplicar el último período.
                # Solo 'mensual' (la única que materializa); 'fija' desde n>1 conserva
                # su start_period (período de su primera fila, no de una cuota 1 hipotética).
                await cur.execute(
                    """UPDATE fincheck.shared_recurrences SET start_period=%s
                       WHERE id=%s AND (recurrence_type='mensual' OR %s=1)""",
                    (sumar_periodo(planificadas[-1][2], -(int(filas[-1]["occurrence_n"]) - 1)), recurrence_id,
                     int(filas[0]["occurrence_n"])),
                )
                return len(filas)

    async def migrar_source_ref(
        self, group_id: str, source_ref_viejo: str, source_ref_nuevo: str, user_id: str,
        *, detalle: bool = False,
    ) -> bool | Optional[str]:
        """Reasigna la deuda de ``source_ref_viejo`` a ``source_ref_nuevo``
        dentro del mismo grupo, sin tocar monto/descripcion/deleted_at.

        Hallazgo Alta de auditoría (11-oct-26): cuando la conciliación PDF
        (services/pdf_estado_cuenta.py::_resolver_contra_mails_bna) archiva
        una transacción de mail ya compartida y la reemplaza por la
        transacción real del PDF, la transacción personal cambia de
        identidad (``detected:<id>`` -> ``pdf:<external_ref>``) pero la
        deuda del ledger seguía con la identidad vieja -- un edit posterior
        de la fila del PDF (`sincronizar_gasto_manual`) buscaba la deuda por
        la identidad NUEVA, no la encontraba, y creaba una segunda deuda
        para el mismo gasto real. Llamar a esto ANTES de archivar la
        transacción vieja corrige la correlación en el mismo momento en que
        cambia, para que no haya una ventana en la que ninguna edición
        futura la encuentre bien.

        Migra tanto un gasto único como la plantilla de una recurrencia. Las
        ocurrencias no se renombran: su identidad es estructural
        (recurrence_id, occurrence_n) y las materializadas por el cron usan
        su propio source_ref ``recurrence:<id>:<n>``.

        Devuelve ``True`` si migró ahora o si la identidad destino ya existe
        (reintento idempotente). ``False`` confirma que no existe ni la
        identidad vieja ni la nueva en gastos o recurrencias.

        ``detalle=True`` (auditoría 12-dic-26) devuelve ``"migrado"`` (la movió
        esta llamada), ``"ya_existia"`` o ``None``: solo en el primer caso el
        caller puede revertirla si falla lo que viene después (el índice único
        por (group_id, source_ref) garantiza que el destino estaba libre).
        """
        if source_ref_viejo == source_ref_nuevo:
            return None if detalle else False
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await self._bloquear_grupo(cur, group_id, user_id)
                await cur.execute(
                    """UPDATE fincheck.shared_expenses SET source_ref=%s, version=version+1, updated_at=now()
                       WHERE group_id=%s AND source_ref=%s
                       RETURNING id""",
                    (source_ref_nuevo, group_id, source_ref_viejo),
                )
                gasto_migrado = bool(await cur.fetchone())
                await cur.execute(
                    """UPDATE fincheck.shared_recurrences SET source_ref=%s
                       WHERE group_id=%s AND source_ref=%s
                       RETURNING id""",
                    (source_ref_nuevo, group_id, source_ref_viejo),
                )
                recurrencia_migrada = bool(await cur.fetchone())
                if gasto_migrado or recurrencia_migrada:
                    return "migrado" if detalle else True
                await cur.execute(
                    """SELECT id FROM fincheck.shared_expenses
                       WHERE group_id=%s AND source_ref=%s
                       UNION ALL
                       SELECT id FROM fincheck.shared_recurrences
                       WHERE group_id=%s AND source_ref=%s
                       LIMIT 1""",
                    (group_id, source_ref_nuevo, group_id, source_ref_nuevo),
                )
                existe = bool(await cur.fetchone())
                if detalle:
                    return "ya_existia" if existe else None
                return existe

    async def editar_gasto_por_source_ref(
        self, *, group_id: str, source_ref: str, user_id: str, descripcion: str, categoria: str,
        moneda: str, monto: float, occurred_on: Optional[date], pagado_por_user_id: str,
        participantes_user_ids: list[str], modo: str, splits_por_user_id: dict[str, dict],
        periodo: Optional[str],
    ) -> bool:
        """`occurred_on`/`periodo` None conservan los de la fila existente
        (gasto de tarjeta cuyo período del ledger no sigue al mes del resumen).
        Sobrescribe la fila del ledger correlacionada por source_ref, sin
        el control de versión optimista de editar_gasto -- el caller
        (sincronizar_gasto_manual) es la única fuente de verdad para ese
        source_ref, no hay dos ediciones concurrentes del mismo lado a
        reconciliar. Toma el mutex de grupo (23-sep-26) porque es una
        escritura real de shared_expenses: sin esto reabre la misma carrera
        que revertir_cierre tenía hasta hoy. Devuelve False si no encontró
        la fila (source_ref todavía no llegó por algún motivo -- el caller
        decide si eso amerita loguear o reintentar)."""
        modo_pg = _MODO_MOTOR_A_PG[modo]
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await self._bloquear_grupo(cur, group_id, user_id)
                expense_id = await self._gasto_abierto_por_source_ref(
                    cur, group_id, source_ref, periodo, moneda)
                if not expense_id:
                    return False
                await cur.execute(
                    """UPDATE fincheck.shared_expenses SET
                         description=%s, category=%s, occurred_on=COALESCE(%s, occurred_on),
                         amount=%s, currency=%s,
                         paid_by=%s, split_mode=%s, period=COALESCE(%s, period), deleted_at=NULL,
                         version=version+1, updated_at=now()
                       WHERE id=%s
                       RETURNING id""",
                    (descripcion, categoria, occurred_on, monto, moneda, pagado_por_user_id,
                     modo_pg, periodo, expense_id),
                )
                fila = await cur.fetchone()
                if not fila:
                    return False
                expense_id = fila["id"]
                await cur.execute(
                    "DELETE FROM fincheck.shared_expense_participants WHERE expense_id=%s", (expense_id,)
                )
                await cur.executemany(
                    """INSERT INTO fincheck.shared_expense_participants
                       (expense_id, user_id, share_amount, share_percentage)
                       VALUES (%s,%s,%s,%s)""",
                    [
                        (expense_id, uid, splits_por_user_id.get(uid, {}).get("amount"),
                         splits_por_user_id.get(uid, {}).get("percentage"))
                        for uid in participantes_user_ids
                    ],
                )
        return True

    async def fecha_de_gasto_por_source_ref(
        self, group_id: str, source_ref: str, user_id: str,
    ) -> Optional[tuple[date, Optional[str]]]:
        """(occurred_on real, period) de la fila (aunque esté en papelera), o
        None. Lectura sin mutex: la usa sincronizar_gasto_manual para llevar
        fecha y período al grupo nuevo al cambiar de contraparte (el período
        de un consumo de tarjeta es el mes de cierre, no el de la fecha)."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    "SELECT occurred_on, period FROM fincheck.shared_expenses WHERE group_id=%s AND source_ref=%s",
                    (group_id, source_ref),
                )
                fila = await cur.fetchone()
                return (fila["occurred_on"], fila.get("period")) if fila else None

    @staticmethod
    async def _liberar_source_ref_inactivo_con_cursor(cur, group_id: str, source_ref: str) -> None:
        """Antes de volver a compartir un movimiento aceptado (11-dic-26): un
        /deshacer viejo dejó su deuda en la papelera (o su serie archivada)
        con el MISMO source_ref, y el ON CONFLICT de crear_gasto/
        crear_recurrencia_con_gastos devolvía esa fila vieja en vez de crear
        la nueva -- la deuda quedaba borrada. Las filas inactivas de meses
        abiertos se borran del todo; las de meses cerrados se conservan con
        la identidad renombrada. Una deuda ACTIVA no se toca (reintento
        idempotente normal). Corre en la MISMA transacción que el alta (Codex):
        si el alta falla, nada de esto queda aplicado."""
        cerrado = """EXISTS (SELECT 1 FROM fincheck.shared_period_closures c
            WHERE c.group_id=e.group_id AND c.period=e.period
              AND c.currency=e.currency AND c.reverted_at IS NULL)"""
        await cur.execute(
            f"""DELETE FROM fincheck.shared_expenses e
                WHERE e.group_id=%s AND e.source_ref=%s AND e.deleted_at IS NOT NULL
                  AND NOT {cerrado}""",
            (group_id, source_ref),
        )
        await cur.execute(
            """UPDATE fincheck.shared_expenses
               SET source_ref = source_ref || ':deshecho:' || id::text
               WHERE group_id=%s AND source_ref=%s AND deleted_at IS NOT NULL""",
            (group_id, source_ref),
        )
        await cur.execute(
            """SELECT id FROM fincheck.shared_recurrences
               WHERE group_id=%s AND source_ref=%s AND archived_at IS NOT NULL
               FOR UPDATE""",
            (group_id, source_ref),
        )
        for fila in await cur.fetchall():
            await cur.execute(
                f"""DELETE FROM fincheck.shared_expenses e
                    WHERE e.recurrence_id=%s AND e.deleted_at IS NOT NULL AND NOT {cerrado}""",
                (fila["id"],),
            )
            await cur.execute(
                "SELECT 1 FROM fincheck.shared_expenses WHERE recurrence_id=%s LIMIT 1",
                (fila["id"],),
            )
            if await cur.fetchone():
                await cur.execute(
                    """UPDATE fincheck.shared_recurrences
                       SET source_ref = source_ref || ':deshecho:' || id::text WHERE id=%s""",
                    (fila["id"],),
                )
            else:
                await cur.execute(
                    "DELETE FROM fincheck.shared_recurrences WHERE id=%s", (fila["id"],))

    async def periodos_cerrados(self, group_id: str, currency: str, user_id: str) -> list[str]:
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT period FROM fincheck.shared_period_closures
                       WHERE group_id=%s AND currency=%s AND reverted_at IS NULL""",
                    (group_id, currency),
                )
                return [f["period"] for f in await cur.fetchall()]

    async def serie_por_source_ref(self, group_id: str, source_ref: str, user_id: str) -> Optional[dict]:
        """Serie compartida creada al aceptar un movimiento en cuotas
        (Registros), o None. Sus ocurrencias no llevan el source_ref -- lo
        lleva solo la plantilla -- así que editar_gasto_por_source_ref no
        las encuentra (8-dic-26).

        Devuelve {amount, splits, primera_activa, primera_borrada}, contando
        solo cuotas de períodos ABIERTOS (las cerradas no se tocan nunca):
        `primera_activa` es la ocurrencia activa más temprana (dict con id,
        occurred_on, description, category, currency); `primera_borrada` es
        la más temprana del último lote mandado a la papelera junto (mismo
        deleted_at, ver restaurar_gastos_futuros). `group_id` None busca en
        todos los grupos visibles para el usuario."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT r.amount, r.splits, e.id, e.occurrence_n, e.deleted_at,
                              e.occurred_on, e.description, e.category, e.currency
                       FROM fincheck.shared_recurrences r
                       LEFT JOIN fincheck.shared_expenses e
                         ON e.recurrence_id = r.id
                        AND NOT EXISTS (
                            SELECT 1 FROM fincheck.shared_period_closures c
                            WHERE c.group_id=e.group_id AND c.period=e.period
                              AND c.currency=e.currency AND c.reverted_at IS NULL)
                       WHERE (%s::uuid IS NULL OR r.group_id=%s::uuid) AND r.source_ref=%s
                       ORDER BY e.occurrence_n""",
                    (group_id, group_id, source_ref),
                )
                filas = await cur.fetchall()
        if not filas:
            return None
        abiertas = [f for f in filas if f["id"] is not None]
        activas = [f for f in abiertas if f["deleted_at"] is None]
        borradas = [f for f in abiertas if f["deleted_at"] is not None]
        ultimo_lote = max((f["deleted_at"] for f in borradas), default=None)
        return {
            "amount": filas[0]["amount"], "splits": filas[0]["splits"],
            "primera_activa": dict(activas[0]) if activas else None,
            "primera_borrada": next(
                (dict(f) for f in borradas if f["deleted_at"] == ultimo_lote), None),
        }

    async def marcar_papelera_gasto_por_source_ref(self, group_id: str, source_ref: str, user_id: str) -> bool:
        """Toma el mutex de grupo (23-sep-26, mismo motivo que
        editar_gasto_por_source_ref): es una escritura real de
        shared_expenses vía sincronizar_gasto_manual, no un mirror
        histórico sin callers."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await self._bloquear_grupo(cur, group_id, user_id)
                expense_id = await self._gasto_abierto_por_source_ref(cur, group_id, source_ref)
                if not expense_id:
                    return False
                await cur.execute(
                    """UPDATE fincheck.shared_expenses SET deleted_at=now()
                       WHERE id=%s RETURNING id""",
                    (expense_id,),
                )
                return bool(await cur.fetchone())

    async def restaurar_gasto_por_source_ref(self, group_id: str, source_ref: str, user_id: str) -> bool:
        """Toma el mutex de grupo (23-sep-26), mismo motivo que
        marcar_papelera_gasto_por_source_ref."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await self._bloquear_grupo(cur, group_id, user_id)
                expense_id = await self._gasto_abierto_por_source_ref(cur, group_id, source_ref)
                if not expense_id:
                    return False
                await cur.execute(
                    """UPDATE fincheck.shared_expenses SET deleted_at=NULL
                       WHERE id=%s RETURNING id""",
                    (expense_id,),
                )
                return bool(await cur.fetchone())

    @staticmethod
    async def _gasto_abierto_por_source_ref(
        cur, group_id: str, source_ref: str,
        periodo_destino: Optional[str] = None, moneda_destino: Optional[str] = None,
    ) -> Optional[str]:
        """Busca la fila y revalida cierres con el mutex de grupo ya tomado."""
        await cur.execute(
            """SELECT e.id,
                      EXISTS (
                        SELECT 1 FROM fincheck.shared_period_closures c
                        WHERE c.group_id=e.group_id AND c.period=e.period
                          AND c.currency=e.currency AND c.reverted_at IS NULL
                      ) OR (%s::text IS NOT NULL AND EXISTS (
                        SELECT 1 FROM fincheck.shared_period_closures c
                        WHERE c.group_id=e.group_id AND c.period=%s
                          AND c.currency=%s AND c.reverted_at IS NULL
                      )) AS periodo_cerrado
                 FROM fincheck.shared_expenses e
                WHERE e.group_id=%s AND e.source_ref=%s""",
            (periodo_destino, periodo_destino, moneda_destino, group_id, source_ref),
        )
        fila = await cur.fetchone()
        if not fila:
            return None
        if fila["periodo_cerrado"]:
            raise PeriodoCerradoConcurrente(str(fila["id"]))
        return str(fila["id"])

    @staticmethod
    async def _lanzar_si_periodo_cerro_gasto(
        cur, expense_id: str, periodo_destino: Optional[str] = None, moneda_destino: Optional[str] = None,
    ) -> None:
        """Distingue, DESPUÉS de que un UPDATE guardado con "AND NOT EXISTS
        (cierre)" afectó 0 filas, si fue porque el período (el actual de la
        fila, O el destino de una edición que la mueve) está cerrado
        (levanta PeriodoCerradoConcurrente) o por otro motivo (fila
        inexistente, versión desactualizada) -- ahí el caller sigue con su
        propio manejo (ej. ConflictoVersion)."""
        await cur.execute(
            """SELECT 1 FROM fincheck.shared_expenses e
               WHERE e.id=%s AND (
                   EXISTS (
                       SELECT 1 FROM fincheck.shared_period_closures c
                       WHERE c.group_id=e.group_id AND c.period=e.period
                         AND c.currency=e.currency AND c.reverted_at IS NULL
                   )
                   OR (%s::text IS NOT NULL AND EXISTS (
                       SELECT 1 FROM fincheck.shared_period_closures c
                       WHERE c.group_id=e.group_id AND c.period=%s
                         AND c.currency=%s AND c.reverted_at IS NULL
                   ))
               )""",
            (expense_id, periodo_destino, periodo_destino, moneda_destino),
        )
        if await cur.fetchone():
            raise PeriodoCerradoConcurrente(expense_id)

    @staticmethod
    async def _lanzar_si_periodo_cerro_settlement(cur, settlement_id: str) -> None:
        await cur.execute(
            """SELECT 1 FROM fincheck.shared_settlements e
               JOIN fincheck.shared_period_closures c
                 ON c.group_id=e.group_id AND c.period=e.period
                AND c.currency=e.currency AND c.reverted_at IS NULL
               WHERE e.id=%s""",
            (settlement_id,),
        )
        if await cur.fetchone():
            raise PeriodoCerradoConcurrente(settlement_id)

    async def marcar_papelera_gasto(self, expense_id: str, user_id: str) -> None:
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """UPDATE fincheck.shared_expenses e SET deleted_at=now()
                       WHERE id=%s AND NOT EXISTS (
                           SELECT 1 FROM fincheck.shared_period_closures c
                           WHERE c.group_id=e.group_id AND c.period=e.period
                             AND c.currency=e.currency AND c.reverted_at IS NULL
                       )
                       RETURNING id""",
                    (expense_id,),
                )
                if not await cur.fetchone():
                    await self._lanzar_si_periodo_cerro_gasto(cur, expense_id)

    async def marcar_papelera_gastos_futuros(self, expense_id: str, user_id: str) -> int:
        """Archiva la ocurrencia indicada y las posteriores de su serie."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """UPDATE fincheck.shared_expenses AS objetivo SET deleted_at=now()
                       FROM fincheck.shared_expenses AS actual
                       WHERE actual.id=%s
                         AND actual.recurrence_id IS NOT NULL
                         AND objetivo.recurrence_id=actual.recurrence_id
                         AND objetivo.occurrence_n >= actual.occurrence_n
                         AND objetivo.deleted_at IS NULL
                         AND NOT EXISTS (
                             SELECT 1 FROM fincheck.shared_period_closures c
                             WHERE c.group_id=objetivo.group_id AND c.period=objetivo.period
                               AND c.currency=objetivo.currency AND c.reverted_at IS NULL
                         )
                       RETURNING objetivo.id""",
                    (expense_id,),
                )
                # Igual que el borrado de una sola ocurrencia (marcar_papelera_
                # gasto): el NOT EXISTS de arriba excluye del lote cualquier
                # ocurrencia cuyo período ya esté cerrado (bug real de
                # concurrencia, 1-sep-26, Codex) -- acá no se distingue POR
                # QUÉ una ocurrencia quedó afuera (cerrada vs. ya en papelera),
                # el caller solo ve cuántas se archivaron de verdad.
                eliminados = len(await cur.fetchall())
                # Una serie mensual borrada desde esta ocurrencia queda
                # cancelada hacia adelante. Tambien se archiva cualquier
                # plantilla cuya serie completa ya no tenga ocurrencias
                # activas, para que ningun materializador la regenere.
                await cur.execute(
                    """UPDATE fincheck.shared_recurrences AS recurrencia
                       SET archived_at=now()
                       FROM fincheck.shared_expenses AS actual
                       WHERE actual.id=%s
                         AND recurrencia.id=actual.recurrence_id
                         AND recurrencia.archived_at IS NULL
                         AND (
                           recurrencia.recurrence_type='mensual'
                           OR NOT EXISTS (
                             SELECT 1 FROM fincheck.shared_expenses AS restante
                             WHERE restante.recurrence_id=recurrencia.id
                               AND restante.deleted_at IS NULL
                           )
                         )""",
                    (expense_id,),
                )
                return eliminados

    async def restaurar_gastos_futuros(self, expense_id: str, user_id: str) -> int:
        """Espejo de marcar_papelera_gastos_futuros (pedido real de Martin,
        26-ago-26: borró una cuota con alcance "futuras" -- 19 cuotas
        quedaron en papelera -- y no tenía forma de traerlas de vuelta
        juntas, solo una por una). `objetivo.deleted_at=actual.deleted_at`
        (no solo "posteriores de la serie") es la parte importante: todas
        las ocurrencias que se archivaron JUNTAS comparten el mismo
        timestamp exacto (un solo `now()` dentro de la misma transacción
        del delete) -- así esto restaura exactamente ese lote, sin tocar
        una ocurrencia archivada por separado en otro momento, antes o
        después. Reabre la plantilla de la recurrencia si esa misma
        cascada la había archivado."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """UPDATE fincheck.shared_expenses AS objetivo SET deleted_at=NULL
                       FROM fincheck.shared_expenses AS actual
                       WHERE actual.id=%s
                         AND actual.recurrence_id IS NOT NULL
                         AND actual.deleted_at IS NOT NULL
                         AND objetivo.recurrence_id=actual.recurrence_id
                         AND objetivo.occurrence_n >= actual.occurrence_n
                         AND objetivo.deleted_at = actual.deleted_at
                         AND NOT EXISTS (
                             SELECT 1 FROM fincheck.shared_period_closures c
                             WHERE c.group_id=objetivo.group_id AND c.period=objetivo.period
                               AND c.currency=objetivo.currency AND c.reverted_at IS NULL
                         )
                       RETURNING objetivo.id""",
                    (expense_id,),
                )
                restaurados = len(await cur.fetchall())
                if restaurados:
                    # Solo reabre la plantilla si algo del lote realmente
                    # volvió -- si TODAS las ocurrencias quedaron afuera por
                    # estar en períodos cerrados, restaurados=0 y la
                    # recurrencia se queda archivada (antes se reabría igual,
                    # bug real, 1-sep-26, hallazgo de Codex en la revisión).
                    await cur.execute(
                        """UPDATE fincheck.shared_recurrences AS recurrencia
                           SET archived_at=NULL
                           FROM fincheck.shared_expenses AS actual
                           WHERE actual.id=%s
                             AND recurrencia.id=actual.recurrence_id
                             AND recurrencia.archived_at IS NOT NULL""",
                        (expense_id,),
                    )
                return restaurados

    async def restaurar_gasto(self, expense_id: str, user_id: str) -> None:
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """UPDATE fincheck.shared_expenses e SET deleted_at=NULL
                       WHERE id=%s AND NOT EXISTS (
                           SELECT 1 FROM fincheck.shared_period_closures c
                           WHERE c.group_id=e.group_id AND c.period=e.period
                             AND c.currency=e.currency AND c.reverted_at IS NULL
                       )
                       RETURNING id""",
                    (expense_id,),
                )
                if not await cur.fetchone():
                    await self._lanzar_si_periodo_cerro_gasto(cur, expense_id)

    # ── Escritura: settlements (liquidaciones / "es_pago") ──────────────

    async def marcar_papelera_settlement(self, settlement_id: str, user_id: str) -> None:
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """UPDATE fincheck.shared_settlements e SET deleted_at=now()
                       WHERE id=%s AND NOT EXISTS (
                           SELECT 1 FROM fincheck.shared_period_closures c
                           WHERE c.group_id=e.group_id AND c.period=e.period
                             AND c.currency=e.currency AND c.reverted_at IS NULL
                       )
                       RETURNING id""",
                    (settlement_id,),
                )
                if not await cur.fetchone():
                    await self._lanzar_si_periodo_cerro_settlement(cur, settlement_id)

    async def restaurar_settlement(self, settlement_id: str, user_id: str) -> None:
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """UPDATE fincheck.shared_settlements e SET deleted_at=NULL
                       WHERE id=%s AND NOT EXISTS (
                           SELECT 1 FROM fincheck.shared_period_closures c
                           WHERE c.group_id=e.group_id AND c.period=e.period
                             AND c.currency=e.currency AND c.reverted_at IS NULL
                       )
                       RETURNING id""",
                    (settlement_id,),
                )
                if not await cur.fetchone():
                    await self._lanzar_si_periodo_cerro_settlement(cur, settlement_id)

    @staticmethod
    def _pagos_desde_filas(filas: list[dict]) -> list[dict]:
        return [
            {"id": str(f["id"]), "periodo": f.get("period"), "monto": float(f["amount"])}
            for f in filas
        ]

    @staticmethod
    def _validar_pago_idempotente(
        filas: list[dict], *, paid_by_user_id: str, paid_to_user_id: str,
        amount: float, currency: str, occurred_on: date, partes: Optional[list[dict]] = None,
    ) -> None:
        """Una clave identifica el pago logico completo, no solo sus partes.

        Si un cliente reutiliza accidentalmente una clave para otro importe,
        fecha, moneda o direccion, se rechaza en vez de devolver como exitoso
        un pago distinto. La secuencia contigua detecta tambien datos manuales
        o historicos que no formen una operacion completa.
        """
        indices = [f.get("idempotency_part") for f in filas]
        mismo_encabezado = all(
            str(f["paid_by"]) == paid_by_user_id
            and str(f["paid_to"]) == paid_to_user_id
            and str(f["currency"]).upper() == currency.upper()
            and f["occurred_on"] == occurred_on
            for f in filas
        )
        if (
            not mismo_encabezado
            or indices != list(range(len(filas)))
            or abs(sum(float(f["amount"]) for f in filas) - float(amount)) >= 0.005
        ):
            raise ConflictoIdempotencia()
        if partes is not None:
            if len(filas) != len(partes) or any(
                f.get("period") != parte["periodo"]
                or abs(float(f["amount"]) - float(parte["monto"])) >= 0.005
                for f, parte in zip(filas, partes)
            ):
                raise ConflictoIdempotencia()

    async def obtener_pago_idempotente(
        self, *, group_id: str, user_id: str, idempotency_key: str,
        paid_by_user_id: str, paid_to_user_id: str, amount: float,
        currency: str, occurred_on: date,
    ) -> list[dict]:
        """Devuelve el resultado original de un reintento exacto, si existe."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT id, paid_by, paid_to, amount, currency, occurred_on,
                              period, idempotency_part
                       FROM fincheck.shared_settlements
                       WHERE group_id=%s AND idempotency_key=%s
                       ORDER BY idempotency_part""",
                    (group_id, idempotency_key),
                )
                filas = await cur.fetchall()
        if filas:
            self._validar_pago_idempotente(
                filas, paid_by_user_id=paid_by_user_id, paid_to_user_id=paid_to_user_id,
                amount=amount, currency=currency, occurred_on=occurred_on,
            )
        return self._pagos_desde_filas(filas)

    async def crear_settlements(
        self, *, group_id: str, user_id: str, paid_by_user_id: str,
        paid_to_user_id: str, currency: str, occurred_on: date,
        partes: list[dict], idempotency_key: str,
    ) -> list[dict]:
        """Crea todas las partes de un pago en una unica transaccion.

        El indice por grupo, clave y parte hace que dos requests concurrentes
        converjan sobre las mismas filas. ON CONFLICT DO NOTHING permite
        releer el resultado ganador sin abortar la transaccion perdedora.
        """
        amount = sum(float(parte["monto"]) for parte in partes)
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await self._bloquear_grupo(cur, group_id, user_id)
                for indice, parte in enumerate(partes):
                    await cur.execute(
                        """INSERT INTO fincheck.shared_settlements
                           (group_id, paid_by, paid_to, amount, currency, occurred_on, period,
                            created_by, idempotency_key, idempotency_part)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                           ON CONFLICT (group_id, idempotency_key, idempotency_part)
                           WHERE idempotency_key IS NOT NULL DO NOTHING""",
                        (group_id, paid_by_user_id, paid_to_user_id, parte["monto"], currency,
                         occurred_on, parte["periodo"], user_id, idempotency_key, indice),
                    )
                await cur.execute(
                    """SELECT id, paid_by, paid_to, amount, currency, occurred_on,
                              period, idempotency_part
                       FROM fincheck.shared_settlements
                       WHERE group_id=%s AND idempotency_key=%s
                       ORDER BY idempotency_part""",
                    (group_id, idempotency_key),
                )
                filas = await cur.fetchall()
                # Chequeo atómico (18-sep-26, auditoría de Codex sobre el
                # guard del excedente): el prechequeo de existe_cierre_activo
                # en el handler HTTP corre ANTES de esta transacción -- si
                # alguien cierra el período justo en el medio, el INSERT de
                # arriba igual lo confirmaría sin este segundo chequeo DENTRO
                # de la misma transacción (mismo espíritu que
                # _lanzar_si_periodo_cerro_gasto/settlement, que ya protegen
                # ediciones de filas existentes).
                await cur.execute(
                    """SELECT 1 FROM fincheck.shared_settlements s
                       JOIN fincheck.shared_period_closures c
                         ON c.group_id = s.group_id AND c.period = s.period
                        AND c.currency = s.currency AND c.reverted_at IS NULL
                       WHERE s.group_id = %s AND s.idempotency_key = %s""",
                    (group_id, idempotency_key),
                )
                if await cur.fetchone():
                    raise PeriodoCerradoConcurrente(idempotency_key)
                self._validar_pago_idempotente(
                    filas, paid_by_user_id=paid_by_user_id, paid_to_user_id=paid_to_user_id,
                    amount=amount, currency=currency, occurred_on=occurred_on, partes=partes,
                )
                return self._pagos_desde_filas(filas)

    # ── Recurrencias ─────────────────────────────────────────────────────

    async def listar_recurrencias(self, group_id: str, user_id: str) -> list[dict]:
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT * FROM fincheck.shared_recurrences
                       WHERE group_id=%s AND archived_at IS NULL""",
                    (group_id,),
                )
                return await cur.fetchall()

    async def crear_recurrencia(
        self, *, group_id: str, user_id: str, descripcion: str, categoria: str, moneda: str,
        pagado_por_user_id: str, participantes_user_ids: list[str], modo: str,
        splits_persona: Optional[dict], recurrence_type: str, total_occurrences: Optional[int],
        amount: Optional[float] = None, amount_type: Optional[str] = None,
        start_period: Optional[str] = None, source_ref: Optional[str] = None,
    ) -> str:
        modo_pg = _MODO_MOTOR_A_PG[modo]
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """INSERT INTO fincheck.shared_recurrences
                       (group_id, description, category, currency, paid_by, participant_ids,
                        split_mode, splits, recurrence_type, total_occurrences, created_by,
                        amount, amount_type, start_period, source_ref)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                       ON CONFLICT (group_id, source_ref) WHERE source_ref IS NOT NULL DO NOTHING
                       RETURNING id""",
                    (group_id, descripcion, categoria, moneda, pagado_por_user_id,
                     participantes_user_ids, modo_pg,
                     json.dumps(splits_persona) if splits_persona else None,
                     recurrence_type, total_occurrences, user_id, amount, amount_type,
                     start_period, source_ref),
                )
                fila = await cur.fetchone()
                if fila:
                    return str(fila["id"])
                await cur.execute(
                    "SELECT id FROM fincheck.shared_recurrences WHERE group_id=%s AND source_ref=%s",
                    (group_id, source_ref),
                )
                return str((await cur.fetchone())["id"])

    async def crear_recurrencia_con_gastos(
        self, *, group_id: str, user_id: str, descripcion: str, categoria: str, moneda: str,
        pagado_por_user_id: str, participantes_user_ids: list[str], modo: str,
        splits_persona: Optional[dict], recurrence_type: str, total_occurrences: Optional[int],
        amount: float, amount_type: str, start_period: str, gastos: list[dict],
        source_ref: Optional[str] = None, liberar_inactivo: bool = False,
    ) -> dict:
        """Crea la definición y todas sus ocurrencias en una sola transacción.
        Devuelve {"recurrence_id", "primera_expense_id", "creado_ahora"} --
        `primera_expense_id` (la primera ocurrencia, None en un retry
        idempotente) es lo que necesita el caller para armar un cambio de
        /deshacer (`marcar_papelera_gastos_futuros` desde esa ocurrencia
        archiva ESA y todas las posteriores de la serie, ver
        webapp/backend/main.py::aceptar_movimiento).

        `source_ref` (25-ago-26, migración de "compartir al aceptar" en
        Registros): mismo patrón de idempotencia que `crear_gasto` (índice
        único parcial `(group_id, source_ref)`, migración 0008) --
        reintentar con el mismo id nunca duplica la definición NI sus
        ocurrencias. Sin `source_ref` (los callers de GC, que no lo
        necesitan porque el usuario confirma a mano) se comporta
        exactamente igual que antes."""
        modo_pg = _MODO_MOTOR_A_PG[modo]
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await self._bloquear_grupo(cur, group_id, user_id)
                if liberar_inactivo and source_ref:
                    await self._liberar_source_ref_inactivo_con_cursor(cur, group_id, source_ref)
                await cur.execute(
                    """INSERT INTO fincheck.shared_recurrences
                       (group_id, description, category, currency, paid_by, participant_ids,
                        split_mode, splits, recurrence_type, total_occurrences, created_by,
                        amount, amount_type, start_period, source_ref)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                       ON CONFLICT (group_id, source_ref) WHERE source_ref IS NOT NULL DO NOTHING
                       RETURNING id""",
                    (group_id, descripcion, categoria, moneda, pagado_por_user_id,
                     participantes_user_ids, modo_pg, json.dumps(splits_persona) if splits_persona else None,
                     recurrence_type, total_occurrences, user_id, amount, amount_type, start_period, source_ref),
                )
                fila = await cur.fetchone()
                if not fila:
                    await cur.execute(
                        "SELECT id FROM fincheck.shared_recurrences WHERE group_id=%s AND source_ref=%s",
                        (group_id, source_ref),
                    )
                    recurrence_id_existente = (await cur.fetchone())["id"]
                    return {"recurrence_id": str(recurrence_id_existente), "primera_expense_id": None,
                            "creado_ahora": False}
                recurrence_id = fila["id"]
                if not gastos:
                    return {"recurrence_id": str(recurrence_id), "primera_expense_id": None,
                            "creado_ahora": True}
                # Ocurrencias y participantes en dos tandas (executemany va en
                # pipeline: un solo ida y vuelta por tanda) en vez de dos
                # viajes por cuota (auditoría perf 19-28 nov-26: 12 cuotas
                # eran 24 viajes de ~0,7 s). returning=True conserva el orden
                # de `gastos`, así cada id se empareja con su ocurrencia.
                await cur.executemany(
                    """INSERT INTO fincheck.shared_expenses
                       (group_id, description, category, occurred_on, amount, currency, paid_by,
                        split_mode, created_by, period, origen, recurrence_id, occurrence_n, occurrences_total)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'recurrencia',%s,%s,%s) RETURNING id""",
                    [(group_id, gasto["descripcion"], categoria, gasto["occurred_on"], gasto["monto"],
                      moneda, pagado_por_user_id, modo_pg, user_id, gasto["periodo"], recurrence_id,
                      gasto.get("occurrence_n"), gasto.get("occurrences_total")) for gasto in gastos],
                    returning=True,
                )
                expense_ids = []
                while True:
                    expense_ids.append((await cur.fetchone())["id"])
                    if not cur.nextset():
                        break
                if len(expense_ids) != len(gastos):
                    raise RuntimeError("La serie no devolvió un id por ocurrencia.")
                primera_expense_id = expense_ids[0] if expense_ids else None
                participantes = []
                for expense_id, gasto in zip(expense_ids, gastos):
                    splits = gasto["splits_por_user_id"]
                    participantes.extend(
                        (expense_id, uid, splits.get(uid, {}).get("amount"), splits.get(uid, {}).get("percentage"))
                        for uid in participantes_user_ids)
                await cur.executemany(
                    """INSERT INTO fincheck.shared_expense_participants
                       (expense_id, user_id, share_amount, share_percentage) VALUES (%s,%s,%s,%s)""",
                    participantes,
                )
                return {"recurrence_id": str(recurrence_id),
                        "primera_expense_id": str(primera_expense_id) if primera_expense_id else None,
                        "creado_ahora": True}

    async def listar_recurrencias_bloqueadas(
        self, user_id: str, hasta_periodo: Optional[str] = None,
    ) -> list[dict]:
        """Series mensuales cuya próxima ocurrencia cae en un período cerrado.

        Solo lectura; mismo criterio que ``materializar_proximas_recurrencias``
        (que las omite sin avanzar): sirve para avisarle al usuario en Hoy que
        debe reabrir ese período. Cada serie aparece una vez.
        """
        horizonte_fecha = periodo_a_fecha(hasta_periodo or sumar_periodo(periodo_actual(), 1))
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT r.id, r.description, r.start_period, r.group_id, r.currency,
                              (SELECT max(e.occurrence_n) FROM fincheck.shared_expenses e
                                WHERE e.recurrence_id=r.id AND e.occurrence_n IS NOT NULL) AS ultima_n
                       FROM fincheck.shared_recurrences r
                       JOIN fincheck.group_members gm ON gm.group_id=r.group_id
                       WHERE gm.user_id=%s AND gm.status='active'
                         AND r.archived_at IS NULL AND r.recurrence_type='mensual'
                         AND r.amount IS NOT NULL AND r.start_period IS NOT NULL
                       ORDER BY r.created_at, r.id""",
                    (user_id,),
                )
                series = await cur.fetchall()
                bloqueadas = []
                for serie in series:
                    try:
                        periodo = sumar_periodo(
                            str(serie["start_period"]), int(serie["ultima_n"] or 0))
                    except (TypeError, ValueError):
                        continue
                    if periodo_a_fecha(periodo) > horizonte_fecha:
                        continue
                    await cur.execute(
                        """SELECT counterpart_user_id, closed_by FROM fincheck.shared_period_closures
                           WHERE group_id=%s AND period=%s AND currency=%s AND reverted_at IS NULL""",
                        (serie["group_id"], periodo, serie["currency"]),
                    )
                    cierre = await cur.fetchone()
                    if cierre:
                        # `persona`/`moneda`: lo que pide POST /cierres/revertir
                        # para reabrir desde Hoy, sin depender del saldo ni de
                        # la actividad reciente de Compartido. La contraparte
                        # es la otra punta del cierre, lo haya hecho quien lo haya hecho.
                        contraparte = str(cierre["counterpart_user_id"])
                        if contraparte == str(user_id):
                            contraparte = str(cierre["closed_by"])
                        bloqueadas.append({
                            "id": str(serie["id"]),
                            "descripcion": str(serie["description"]).strip(),
                            "periodo": periodo,
                            "persona": contraparte,
                            "moneda": str(serie["currency"]).strip(),
                        })
                return bloqueadas

    async def materializar_proximas_recurrencias(
        self, user_id: str, hasta_periodo: Optional[str] = None,
    ) -> list[dict]:
        """Crea como máximo una ocurrencia pendiente por serie mensual.

        El horizonte por defecto es el próximo mes calendario. El bloqueo de
        cada plantilla y la clave única ``(recurrence_id, occurrence_n)`` hacen
        que dos corridas simultáneas o consecutivas no dupliquen deuda. Si una
        serie quedó atrasada más de un mes, cada corrida recupera el siguiente
        número secuencial hasta alcanzar el horizonte.
        """
        horizonte = hasta_periodo or sumar_periodo(periodo_actual(), 1)
        horizonte_fecha = periodo_a_fecha(horizonte)
        await self._ensure_open()
        creadas: list[dict] = []
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await self._bloquear_grupos_con_recurrencias(cur, user_id)
                await cur.execute(
                    """SELECT r.*
                       FROM fincheck.shared_recurrences r
                       JOIN fincheck.group_members gm ON gm.group_id=r.group_id
                       WHERE gm.user_id=%s AND gm.status='active'
                         AND r.archived_at IS NULL
                       ORDER BY r.created_at, r.id
                       FOR UPDATE OF r""",
                    (user_id,),
                )
                recurrencias = await cur.fetchall()
                for serie in recurrencias:
                    if serie.get("archived_at") is not None or serie.get("recurrence_type") != "mensual":
                        continue
                    if serie.get("amount") is None or not serie.get("start_period"):
                        # Filas históricas quedan nullable hasta aplicar el backfill de Sheets.
                        continue
                    try:
                        periodo_a_fecha(str(serie["start_period"]))
                    except (TypeError, ValueError):
                        continue

                    await cur.execute(
                        """SELECT occurrence_n
                           FROM fincheck.shared_expenses
                           WHERE recurrence_id=%s AND occurrence_n IS NOT NULL
                           ORDER BY occurrence_n DESC LIMIT 1""",
                        (serie["id"],),
                    )
                    ultima = await cur.fetchone()
                    occurrence_n = int(ultima["occurrence_n"]) + 1 if ultima else 1
                    periodo = sumar_periodo(str(serie["start_period"]), occurrence_n - 1)
                    if periodo_a_fecha(periodo) > horizonte_fecha:
                        continue
                    await cur.execute(
                        """SELECT 1 FROM fincheck.shared_period_closures
                           WHERE group_id=%s AND period=%s AND currency=%s AND reverted_at IS NULL""",
                        (serie["group_id"], periodo, serie["currency"]),
                    )
                    if await cur.fetchone():
                        # La serie queda atrasada hasta revertir el cierre: crear la
                        # ocurrencia metería deuda que el cierre ya hecho no refleja.
                        logger.warning("recurrencia %s: periodo %s cerrado, no se materializa",
                                       serie["id"], periodo)
                        continue

                    participantes = [str(uid) for uid in serie["participant_ids"]]
                    pagado_por = str(serie["paid_by"])
                    splits = serie.get("splits") or {}
                    if isinstance(splits, str):
                        splits = json.loads(splits)
                    modo = _MODO_PG_A_MOTOR[serie["split_mode"]]
                    monto = float(serie["amount"])
                    shares = compute_shares({
                        "monto": monto, "modo": modo, "splits": splits,
                        "pagado_por": pagado_por, "participantes": participantes,
                    })
                    descripcion = f"{str(serie['description']).strip()} {periodo}"
                    source_ref = f"recurrence:{serie['id']}:{occurrence_n}"
                    await cur.execute(
                        """INSERT INTO fincheck.shared_expenses
                           (group_id, description, category, occurred_on, amount, currency,
                            paid_by, split_mode, created_by, period, origen, recurrence_id,
                            occurrence_n, occurrences_total, source_ref)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'recurrencia',%s,%s,NULL,%s)
                           ON CONFLICT DO NOTHING RETURNING id""",
                        (serie["group_id"], descripcion, serie["category"], periodo_a_fecha(periodo),
                         monto, serie["currency"], serie["paid_by"], serie["split_mode"],
                         serie["created_by"], periodo, serie["id"], occurrence_n, source_ref),
                    )
                    fila = await cur.fetchone()
                    if not fila:
                        continue
                    expense_id = fila["id"]
                    await cur.executemany(
                        """INSERT INTO fincheck.shared_expense_participants
                           (expense_id, user_id, share_amount, share_percentage)
                           VALUES (%s,%s,%s,%s)""",
                        [
                            (expense_id, uid, shares[str(uid)],
                             splits.get(str(uid)) if modo == "porcentaje" else None)
                            for uid in serie["participant_ids"]
                        ],
                    )
                    creadas.append({
                        "recurrence_id": str(serie["id"]), "expense_id": str(expense_id),
                        "occurrence_n": occurrence_n, "periodo": periodo,
                    })
        return creadas

    # ── Cierres de período ───────────────────────────────────────────────

    async def existe_cierre_activo(
        self, group_id: str, period: str | list[str], currency: str, user_id: str,
    ) -> bool:
        """`period` puede ser una lista: una serie en cuotas chequea todos sus
        períodos en un solo viaje (~0,7 s c/u cross-region, auditoría 21-nov-26)."""
        periodos = [period] if isinstance(period, str) else list(period)
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT EXISTS (
                           SELECT 1 FROM fincheck.shared_period_closures
                           WHERE group_id=%s AND period = ANY(%s) AND currency=%s
                             AND reverted_at IS NULL
                       ) AS existe""",
                    (group_id, periodos, currency),
                )
                fila = await cur.fetchone()
                return bool(fila and fila["existe"])

    async def listar_cierres(self, group_id: str, user_id: str) -> list[dict]:
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                return await self._listar_cierres_con_cursor(cur, group_id)

    @staticmethod
    async def _listar_cierres_con_cursor(cur, group_id: str) -> list[dict]:
        await cur.execute(
            "SELECT * FROM fincheck.shared_period_closures WHERE group_id=%s", (group_id,)
        )
        return await cur.fetchall()

    async def crear_cierre(
        self, *, group_id: str, user_id: str, currency: str, counterpart_user_id: str,
        period: str, net_amount: float, carried_forward_expense_id: Optional[str],
        source_ref: Optional[str] = None,
    ) -> str:
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await self._bloquear_grupo(cur, group_id, user_id)
                await cur.execute(
                    """INSERT INTO fincheck.shared_period_closures
                       (group_id, currency, counterpart_user_id, period, net_amount,
                        closed_by, carried_forward_expense_id, source_ref)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                       ON CONFLICT (group_id, source_ref) WHERE source_ref IS NOT NULL DO NOTHING
                       RETURNING id""",
                    (group_id, currency, counterpart_user_id, period, net_amount, user_id,
                     carried_forward_expense_id, source_ref),
                )
                fila = await cur.fetchone()
                if fila:
                    return str(fila["id"])
                await cur.execute(
                    "SELECT id FROM fincheck.shared_period_closures WHERE group_id=%s AND source_ref=%s",
                    (group_id, source_ref),
                )
                return str((await cur.fetchone())["id"])

    async def crear_cierre_con_carry(
        self, *, group_id: str, user_id: str, currency: str, counterpart_user_id: str,
        period: str,
    ) -> tuple[str, Optional[str], float]:
        """Recalcula el snapshot y crea carry+cierre bajo el mutex del grupo."""
        await self._ensure_open()
        try:
            async with self._pool.connection() as conn, conn.transaction():
                async with conn.cursor() as cur:
                    await self._bloquear_grupo(cur, group_id, user_id)
                    movimientos = await self._listar_movimientos_con_cursor(cur, group_id)
                    relevantes = [
                        mov for mov in movimientos
                        if mov["estado"] == "activo"
                        and periodo_movimiento(mov) == period
                        and str(mov.get("moneda") or "ARS").upper() == currency.upper()
                    ]
                    if not any(not mov.get("es_pago") for mov in relevantes):
                        raise SinGastosParaCerrar()
                    net_amount = float(
                        calc_balances_persona(relevantes, user_id)
                        .get(currency.upper(), {}).get(counterpart_user_id, 0)
                    )
                    saldo_favor = abs(net_amount) if abs(net_amount) >= 0.005 else 0.0
                    carry = None
                    if saldo_favor:
                        pagador, deudor = (
                            (user_id, counterpart_user_id)
                            if net_amount > 0 else (counterpart_user_id, user_id)
                        )
                        siguiente = sumar_periodo(period, 1)
                        carry = {
                            "descripcion": f"Saldo a favor trasladado desde {period}",
                            "categoria": "Ajustes",
                            "monto": saldo_favor,
                            "occurred_on": periodo_a_fecha(siguiente),
                            "pagado_por_user_id": pagador,
                            "participantes_user_ids": [pagador, deudor],
                            "modo": "exacto",
                            "splits_por_user_id": {
                                pagador: {"amount": 0, "percentage": None},
                                deudor: {"amount": saldo_favor, "percentage": None},
                            },
                            "periodo": siguiente,
                            "origen": "saldo_favor",
                        }
                    carry_id = None
                    if carry:
                        await cur.execute(
                            """SELECT 1 FROM fincheck.shared_period_closures
                               WHERE group_id=%s AND period=%s AND currency=%s
                                 AND reverted_at IS NULL""",
                            (group_id, carry["periodo"], currency),
                        )
                        if await cur.fetchone():
                            raise CierrePeriodoSiguienteCerrado()
                        modo_pg = _MODO_MOTOR_A_PG[carry["modo"]]
                        await cur.execute(
                            """INSERT INTO fincheck.shared_expenses
                               (group_id, description, category, occurred_on, amount, currency,
                                paid_by, split_mode, created_by, period, origen)
                               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                               RETURNING id""",
                            (group_id, carry["descripcion"], carry["categoria"], carry["occurred_on"],
                             carry["monto"], currency, carry["pagado_por_user_id"], modo_pg,
                             user_id, carry["periodo"], carry["origen"]),
                        )
                        carry_id = (await cur.fetchone())["id"]
                        await cur.executemany(
                            """INSERT INTO fincheck.shared_expense_participants
                               (expense_id, user_id, share_amount, share_percentage)
                               VALUES (%s,%s,%s,%s)""",
                            [
                                (carry_id, uid, carry["splits_por_user_id"].get(uid, {}).get("amount"),
                                 carry["splits_por_user_id"].get(uid, {}).get("percentage"))
                                for uid in carry["participantes_user_ids"]
                            ],
                        )
                    await cur.execute(
                        """INSERT INTO fincheck.shared_period_closures
                           (group_id, currency, counterpart_user_id, period, net_amount,
                            closed_by, carried_forward_expense_id)
                           VALUES (%s,%s,%s,%s,%s,%s,%s)
                           RETURNING id""",
                        (group_id, currency, counterpart_user_id, period, net_amount, user_id, carry_id),
                    )
                    closure_id = (await cur.fetchone())["id"]
            return str(closure_id), str(carry_id) if carry_id else None, net_amount
        except UniqueViolation as exc:
            if exc.diag.constraint_name == "shared_period_closures_active_pair_period_currency_uq":
                raise CierreActivoExistente() from exc
            raise

    async def revertir_cierre(self, closure_id: str, user_id: str, group_id: str) -> Optional[str]:
        """Devuelve el id del shared_expenses "saldo trasladado" generado por
        ese cierre (si había), y lo manda a papelera dentro de la misma
        transacción.

        Simétrico a CierrePeriodoSiguienteCerrado de crear_cierre_con_carry
        (auditoría 8-nov-26): si el carry vive en un período que ya tiene su
        propio cierre activo, mandarlo a papelera alteraría un período
        cerrado cuyo snapshot (y su carry al siguiente) ya lo incluye -- la
        deuda quedaría duplicada o perdida. Se rechaza y la transacción hace
        rollback del UPDATE del cierre."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await self._bloquear_grupo(cur, group_id, user_id)
                await cur.execute(
                    """UPDATE fincheck.shared_period_closures
                       SET reverted_at=now(), reverted_by=%s
                       WHERE id=%s AND reverted_at IS NULL
                       RETURNING carried_forward_expense_id, period, currency""",
                    (user_id, closure_id),
                )
                fila = await cur.fetchone()
                carry_id = fila["carried_forward_expense_id"] if fila else None
                if carry_id:
                    await cur.execute(
                        """SELECT 1 FROM fincheck.shared_period_closures
                           WHERE group_id=%s AND period=%s AND currency=%s
                             AND reverted_at IS NULL""",
                        (group_id, sumar_periodo(fila["period"], 1), fila["currency"]),
                    )
                    if await cur.fetchone():
                        raise CierrePeriodoSiguienteCerrado()
                    await cur.execute(
                        "UPDATE fincheck.shared_expenses SET deleted_at=now() WHERE id=%s",
                        (carry_id,),
                    )
                return str(carry_id) if carry_id else None
