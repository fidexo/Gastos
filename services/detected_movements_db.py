"""Persistencia Postgres de MOVIMIENTOS DETECTADOS.

La capa conserva el shape histórico que consumen webapp, watchers y ledger;
Sheets queda únicamente como espejo best-effort en ``SheetsService``.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Optional

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from zoneinfo import ZoneInfo

from finance.utils import norm, parse_fecha
from services.postgres_pool import AsyncConnectionPool


def _numero_sheets(valor: Any) -> str:
    if valor is None:
        return ""
    numero = Decimal(str(valor))
    texto = format(numero, "f")
    return texto.rstrip("0").rstrip(".") if "." in texto else texto


def _fecha_sheets(valor: Optional[date]) -> str:
    return valor.strftime("%d/%m/%Y") if valor else ""


def _fecha_hora_sheets(valor: Optional[datetime]) -> str:
    return valor.astimezone(ZoneInfo("America/Argentina/Buenos_Aires")).strftime(
        "%d/%m/%Y %H:%M:%S") if valor else ""


def _es_duplicado_cross_fuente(candidatos: list[dict], detalle: str, ultimos4: str) -> bool:
    """H3 de la auditoría 7-sep-26: antes de esto, el dedup cross-fuente
    (mismo movimiento visto por dos watchers -- ej. mail BNA y MP) solo
    exigía mismo user_id+monto+occurred_on, sin comparar comercio ni
    tarjeta. Dos compras legítimas y DISTINTAS con el mismo monto el mismo
    día (nada raro: dos cafés de $500) colisionaban y la segunda se perdía
    en silencio -- nunca llegaba a "Movimientos pendientes" para que Martin
    la viera. Ahora, además de monto+fecha (ya filtrado por el caller antes
    de llamar acá), exige que compartan tarjeta (últimos4) cuando ambos
    lados la tienen. Si solo un lado tiene últimos4, no asume duplicado:
    la ausencia del dato en el otro lado no habilita el fallback textual.
    El detalle se compara (normalizado, subcadena en cualquier sentido)
    únicamente cuando ninguno de los dos lados tiene últimos4 -- los tres
    watchers formatean el comercio distinto, pero un texto real solapa con
    su propia variante, dos comercios distintos no. Si ninguna señal
    coincide, se prefiere registrar los dos
    y dejar que el usuario ignore uno a mano en vez de perder un consumo
    real -- mismo criterio que el resto del proyecto ("mejor no perder que
    sobre-suponer")."""
    ultimos4 = (ultimos4 or "").strip()
    detalle_norm = norm(detalle or "")
    for candidato in candidatos:
        last4_candidato = (candidato.get("last4") or "").strip()
        if ultimos4 or last4_candidato:
            if ultimos4 and last4_candidato and ultimos4 == last4_candidato:
                return True
            # Tarjetas distintas, o last4 conocido de un solo lado.
            continue
        detalle_candidato_norm = norm(candidato.get("detail") or "")
        if detalle_norm and detalle_candidato_norm and (
            detalle_norm in detalle_candidato_norm or detalle_candidato_norm in detalle_norm
        ):
            return True
    return False


class DetectedMovementsStore:
    def __init__(self, database_url: str):
        self._pool = AsyncConnectionPool(
            conninfo=database_url, min_size=0, max_size=5, open=False,
            kwargs={"row_factory": dict_row},
        )

    async def _ensure_open(self) -> None:
        if self._pool.closed:
            await self._pool.open()

    async def close(self) -> None:
        if not self._pool.closed:
            await self._pool.close()

    async def registrar(
        self, *, user_id: str, fuente: str, external_id: str, tipo: str,
        detalle: str, monto: float, fecha_real: str = "", mes_sugerido: str = "",
        categoria_sugerida: str = "", tarjeta: str = "", ultimos4: str = "",
        cuotas: int = 1, avisar_telegram: bool = False, monto_total: Any = None,
        cuota_actual: int = 1, reconciliation_transaction_id: Optional[str] = None,
    ) -> bool:
        occurred_on = parse_fecha(fecha_real) if fecha_real else None
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                if tipo == "gasto" and occurred_on:
                    await cur.execute(
                        """SELECT detail, last4 FROM fincheck.detected_movements
                           WHERE user_id = %s AND source <> %s AND amount = %s
                             AND occurred_on = %s""",
                        (user_id, fuente, monto, occurred_on),
                    )
                    candidatos = await cur.fetchall()
                    if candidatos and _es_duplicado_cross_fuente(candidatos, detalle, ultimos4):
                        return False
                await cur.execute(
                    """INSERT INTO fincheck.detected_movements (
                           user_id, external_id, source, movement_type, detail, amount,
                           occurred_on, suggested_period, suggested_category, card,
                           last4, installments, installment_number, telegram_notice_status, total_amount,
                           reconciliation_transaction_id)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, NULLIF(%s, ''),
                               NULLIF(%s, ''), NULLIF(%s, ''), NULLIF(%s, ''), %s,
                               %s, %s, %s, %s)
                       ON CONFLICT (user_id, external_id) DO UPDATE SET
                           detected_at = now(), source = EXCLUDED.source,
                           movement_type = EXCLUDED.movement_type,
                           detail = EXCLUDED.detail, amount = EXCLUDED.amount,
                           occurred_on = COALESCE(EXCLUDED.occurred_on, fincheck.detected_movements.occurred_on),
                           suggested_period = COALESCE(EXCLUDED.suggested_period, fincheck.detected_movements.suggested_period),
                           suggested_category = COALESCE(EXCLUDED.suggested_category, fincheck.detected_movements.suggested_category),
                           card = COALESCE(EXCLUDED.card, fincheck.detected_movements.card),
                           last4 = COALESCE(EXCLUDED.last4, fincheck.detected_movements.last4),
                           installments = EXCLUDED.installments,
                           installment_number = EXCLUDED.installment_number,
                           telegram_notice_status = CASE WHEN EXCLUDED.telegram_notice_status = 'PENDIENTE'
                               THEN 'PENDIENTE' ELSE fincheck.detected_movements.telegram_notice_status END,
                           total_amount = COALESCE(EXCLUDED.total_amount, fincheck.detected_movements.total_amount),
                           reconciliation_transaction_id = COALESCE(
                               EXCLUDED.reconciliation_transaction_id,
                               fincheck.detected_movements.reconciliation_transaction_id),
                           updated_at = now()
                       WHERE fincheck.detected_movements.status = 'PENDIENTE'""",
                    (user_id, str(external_id), fuente, tipo, detalle, monto, occurred_on,
                     mes_sugerido, categoria_sugerida, tarjeta, ultimos4, max(int(cuotas or 1), 1),
                     max(1, min(int(cuota_actual or 1), max(int(cuotas or 1), 1))),
                     "PENDIENTE" if avisar_telegram else None, monto_total,
                     reconciliation_transaction_id),
                )
                return cur.rowcount > 0

    async def importar_historico(self, *, user_id: str, fila: dict[str, Any]) -> bool:
        """Inserta una fila legacy sin pisar una detección ya creada en vivo."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """INSERT INTO fincheck.detected_movements (
                           user_id, external_id, source, movement_type, detail, amount,
                           status, detected_at, resolved_at, occurred_on, suggested_period,
                           suggested_category, ledger_pending, card, last4, installments,
                           installment_number, telegram_notice_status, telegram_notified_at, total_amount)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NULLIF(%s, ''),
                               NULLIF(%s, ''), %s, NULLIF(%s, ''), NULLIF(%s, ''), %s,
                               %s, %s, %s, %s)
                       ON CONFLICT (user_id, external_id) DO NOTHING""",
                    (user_id, fila["external_id"], fila["source"], fila["movement_type"],
                     fila["detail"], fila["amount"], fila["status"], fila["detected_at"],
                     fila.get("resolved_at"), fila.get("occurred_on"),
                     fila.get("suggested_period", ""), fila.get("suggested_category", ""),
                     Jsonb(fila["ledger_pending"]) if fila.get("ledger_pending") else None,
                     fila.get("card", ""), fila.get("last4", ""),
                     max(int(fila.get("installments") or 1), 1),
                     max(1, int(fila.get("installment_number") or 1)),
                     fila.get("telegram_notice_status"), fila.get("telegram_notified_at"),
                     fila.get("total_amount")),
                )
                return cur.rowcount == 1

    async def actualizar_estado(
        self, user_id: str, external_id: str, nuevo_estado: str,
        ledger_pendiente: Optional[dict] = None,
    ) -> bool:
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """UPDATE fincheck.detected_movements
                       SET status = %s, resolved_at = now(), ledger_pending = %s,
                           linked_concept = NULL, linked_period = NULL,
                           updated_at = now()
                       WHERE user_id = %s AND external_id = %s""",
                    (nuevo_estado, Jsonb(ledger_pendiente) if ledger_pendiente else None,
                     user_id, str(external_id)),
                )
                return cur.rowcount == 1

    async def vincular(
        self, user_id: str, external_id: str, concepto: str, periodo: str,
    ) -> bool:
        """PENDIENTE -> VINCULADO con un gasto fijo de Mis Pagos (migración
        0071). Antes quedaba IGNORADO y el historial lo mostraba como
        "Rechazado". False si ya no estaba pendiente."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """UPDATE fincheck.detected_movements
                       SET status = 'VINCULADO', resolved_at = now(),
                           linked_concept = %s, linked_period = %s, updated_at = now()
                       WHERE user_id = %s AND external_id = %s AND status = 'PENDIENTE'""",
                    (concepto, periodo, user_id, str(external_id)),
                )
                return cur.rowcount == 1

    async def cancelar_pendiente(
        self, user_id: str, fuente: str, detalle: str, monto: float,
        tarjeta: str = "", ultimos4: str = "",
    ) -> bool:
        """`tarjeta`/`ultimos4` (18-sep-26, auditoría cruzada, bug real):
        antes matcheaba solo por (fuente, comercio, monto) -- si había dos
        compras PENDIENTE del mismo comercio/importe en tarjetas distintas
        (ej. Visa y Mastercard), una reversa podía cancelar la equivocada.
        Opcionales y tolerantes: si el candidato no tiene esa columna
        cargada (card/last4 vacíos) no se descarta -- solo desambigua
        cuando AMBOS lados tienen el dato y no coinciden."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """UPDATE fincheck.detected_movements SET status = 'IGNORADO',
                           resolved_at = now(), updated_at = now()
                       WHERE id = (SELECT id FROM fincheck.detected_movements
                           WHERE user_id = %s AND upper(source) = upper(%s)
                             AND upper(detail) = upper(%s) AND amount = %s
                             AND status = 'PENDIENTE'
                             AND (%s = '' OR card = '' OR card IS NULL OR upper(card) = upper(%s))
                             AND (%s = '' OR last4 = '' OR last4 IS NULL OR last4 = %s)
                           ORDER BY detected_at DESC LIMIT 1)""",
                    (user_id, fuente, detalle, monto, tarjeta, tarjeta, ultimos4, ultimos4),
                )
                return cur.rowcount == 1

    async def transferencia_reciente(
        self, user_id: str, fuente: str, tipo: str, monto: float, minutos_ventana: int = 10,
    ) -> bool:
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT 1 FROM fincheck.detected_movements
                       WHERE user_id = %s AND upper(source) = upper(%s)
                         AND lower(movement_type) = lower(%s) AND amount = %s
                         AND detected_at >= %s LIMIT 1""",
                    (user_id, fuente, tipo, monto, datetime.now().astimezone() - timedelta(minutes=minutos_ventana)),
                )
                return await cur.fetchone() is not None

    async def leer(self, user_id: str, external_id: str) -> Optional[dict[str, Any]]:
        filas = await self._listar(user_id, external_id=external_id, limite=1)
        return self._shape_detalle(filas[0]) if filas else None

    async def estado(self, user_id: str, external_id: str) -> Optional[str]:
        fila = await self.leer(user_id, external_id)
        return fila["estado"] if fila else None

    async def pendientes(self, user_id: str) -> list[dict[str, Any]]:
        return [self._shape_pendiente(f) for f in await self._listar(user_id, status="PENDIENTE")]

    async def resumen_operativo(self, user_id: str) -> dict[str, int]:
        """Contadores agregados para diagnóstico, sin exponer movimientos."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT
                         count(*) FILTER (WHERE status = 'PENDIENTE') AS pendientes,
                         count(*) FILTER (
                           WHERE status = 'PENDIENTE'
                             AND detected_at < now() - interval '48 hours'
                         ) AS pendientes_antiguos,
                         count(*) FILTER (WHERE status = 'CARGADO_SIN_LEDGER') AS sin_ledger
                       FROM fincheck.detected_movements
                       WHERE user_id = %s""",
                    (user_id,),
                )
                fila = await cur.fetchone() or {}
                return {
                    "pendientes": int(fila.get("pendientes") or 0),
                    "pendientes_antiguos": int(fila.get("pendientes_antiguos") or 0),
                    "sin_ledger": int(fila.get("sin_ledger") or 0),
                }

    async def historial(self, user_id: str, limite: int = 100) -> list[dict[str, Any]]:
        return [self._shape_historial(f) for f in await self._listar(user_id, limite=limite)]

    async def cargado_sin_ledger(self, user_id: str) -> list[dict[str, Any]]:
        return [
            {
                "id": f["external_id"],
                "detalle": f["detail"],
                "monto": _numero_sheets(f["amount"]),
            }
            for f in await self._listar(user_id, status="CARGADO_SIN_LEDGER")
            if f["ledger_pending"]
        ]

    async def avisos_telegram_pendientes(self, user_id: str) -> list[dict[str, Any]]:
        filas = await self._listar(user_id, notice_pending=True)
        return [{"id": f["external_id"], "fuente": f["source"],
                 "tipo": f["movement_type"], "detalle": f["detail"],
                 "monto": _numero_sheets(f["amount"]), "fecha_real": _fecha_sheets(f["occurred_on"]),
                 "tarjeta": f["card"] or "", "ultimos4": f["last4"] or "",
                 "cuotas": f["installments"]} for f in filas]

    async def marcar_aviso_telegram(self, user_id: str, external_id: str) -> bool:
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """UPDATE fincheck.detected_movements
                       SET telegram_notice_status = 'ENVIADO', telegram_notified_at = now(), updated_at = now()
                       WHERE user_id = %s AND external_id = %s""",
                    (user_id, str(external_id)),
                )
                return cur.rowcount == 1

    async def existe_monto_fecha(
        self, user_id: str, monto: float, fecha_real: str, comercio: str = "",
    ) -> bool:
        """¿Ya se detectó este consumo (mismo monto y día)? Lo usa el
        importador de PDF para no cargar dos veces lo que trajo un mail o el
        watcher. Un movimiento IGNORADO no cuenta: no se cargó (10-dic-26,
        Tienda La Rosa, Gráfica y MELI+ de MP: Martin los ignoró esperando el
        resumen y el resumen los salteaba). Lo peor que puede pasar así es un
        pendiente de más en Registros, nunca una carga automática."""
        occurred_on = parse_fecha(fecha_real) if fecha_real else None
        if not occurred_on:
            return False
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT occurred_on, detail FROM fincheck.detected_movements
                       WHERE user_id = %s AND amount = %s
                         AND status <> 'IGNORADO'""", (user_id, monto))
                comercio_norm = norm(comercio).strip() if comercio else ""
                for fila in await cur.fetchall():
                    if fila["occurred_on"] == occurred_on:
                        return True
                    if fila["occurred_on"] is None and comercio_norm and comercio_norm in norm(fila["detail"]):
                        return True
                return False

    async def _listar(self, user_id: str, *, status: Optional[str] = None,
                      external_id: Optional[str] = None, limite: Optional[int] = None,
                      notice_pending: bool = False) -> list[dict[str, Any]]:
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT * FROM fincheck.detected_movements
                       WHERE user_id = %s AND (%s::text IS NULL OR status = %s)
                         AND (%s::text IS NULL OR external_id = %s)
                         AND (NOT %s OR telegram_notice_status = 'PENDIENTE')
                       ORDER BY detected_at DESC
                       LIMIT COALESCE(%s, 2147483647)""",
                    (user_id, status, status, external_id, external_id, notice_pending, limite),
                )
                return [dict(f) for f in await cur.fetchall()]

    @staticmethod
    def _shape_pendiente(f: dict[str, Any]) -> dict[str, Any]:
        return {"fuente": f["source"], "id": f["external_id"], "tipo": f["movement_type"],
                "detalle": f["detail"], "monto": _numero_sheets(f["amount"]),
                "fecha_real": _fecha_sheets(f["occurred_on"]),
                "mes_sugerido": f["suggested_period"] or "",
                "categoria_sugerida": f["suggested_category"] or "",
                "cuotas": f["installments"], "monto_total": _numero_sheets(f["total_amount"])}

    @staticmethod
    def _shape_historial(f: dict[str, Any]) -> dict[str, Any]:
        return {"fecha_deteccion": _fecha_hora_sheets(f["detected_at"]), "fuente": f["source"],
                "id": f["external_id"], "tipo": f["movement_type"], "detalle": f["detail"],
                "monto": _numero_sheets(f["amount"]), "estado": f["status"],
                "fecha_resolucion": _fecha_hora_sheets(f["resolved_at"]),
                "vinculo": ({"concepto": f["linked_concept"], "mes": f.get("linked_period") or ""}
                            if f.get("linked_concept") else None)}

    @classmethod
    def _shape_detalle(cls, f: dict[str, Any]) -> dict[str, Any]:
        out = cls._shape_pendiente(f)
        out.update({"estado": f["status"], "tarjeta": f["card"] or "",
                    "ultimos4": f["last4"] or "", "cuotas": str(f["installments"]),
                    "cuota_actual": f["installment_number"],
                    "ledger_pendiente": f["ledger_pending"],
                    "reconciliation_transaction_id": (
                        str(f["reconciliation_transaction_id"])
                        if f.get("reconciliation_transaction_id") else None)})
        return out
