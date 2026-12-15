"""Acceso PostgreSQL a fincheck.family_payments -- Bloque 4 de la
migración completa a Postgres (ver artifact "Ruta a Postgres", 18-ago-26,
y Skills/fincheck-supabase-migration/SKILL.md). Mismo patrón que
services/personal_data_db.py: pool async, dict_row, set_request_context
antes de cada operación.

La API vigente identifica pagos por UUID/source_ref. El borrado legacy por
búsqueda de quien+monto+tipo+concepto fue retirado al quedar sin callers.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Optional

from psycopg.rows import dict_row
from services.postgres_pool import AsyncConnectionPool


@dataclass
class ResultadoUpsertPago:
    """Ver services/personal_data_db.py::ResultadoUpsertTransaccion -- mismo
    motivo: el caller necesita saber si upsert_pago insertó de cero o pisó
    una fila existente (reintento con la misma idempotency_key) para no
    empujar una segunda entrada de /deshacer sobre un pago que no cambió."""
    id: str
    insertado: bool


class FamilyPaymentsStore:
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

    async def upsert_pago(
        self, *, user_id: str, source_ref: str, occurred_on: date, period: str,
        quien: str, concepto: Optional[str], amount: float, tipo: str, nota: str = "",
    ) -> "ResultadoUpsertPago":
        # (xmax = 0) AS insertado -- mismo patrón que
        # services/personal_data_db.py::ResultadoUpsertTransaccion (14-sep-26,
        # revisión de Codex sobre el hallazgo cruzado: sin esto,
        # crear_pago_propio llamaba push_cambio en CADA reintento con la
        # misma idempotency_key, aunque el ON CONFLICT solo haya pisado la
        # fila existente -- duplicaba la entrada de /deshacer sin duplicar
        # el pago real).
        # deleted_at = NULL (11-dic-26): registrar de nuevo con la misma clave
        # (vincular -> reabrir -> vincular, `propio:vinculo:<id>`) pisaba la
        # fila de la papelera sin sacarla: la app decía "marcado pagado" y el
        # fijo seguía impago.
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """INSERT INTO fincheck.family_payments
                         (user_id, source_ref, occurred_on, period, quien, concepto, amount, tipo, nota)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                       ON CONFLICT (user_id, source_ref) DO UPDATE SET
                         occurred_on = EXCLUDED.occurred_on, period = EXCLUDED.period,
                         quien = EXCLUDED.quien, concepto = EXCLUDED.concepto,
                         amount = EXCLUDED.amount, tipo = EXCLUDED.tipo, nota = EXCLUDED.nota,
                         deleted_at = NULL, updated_at = now()
                       RETURNING id, (xmax = 0) AS insertado""",
                    (user_id, source_ref, occurred_on, period, quien, concepto, amount, tipo, nota),
                )
                fila = await cur.fetchone()
                return ResultadoUpsertPago(id=str(fila["id"]), insertado=bool(fila["insertado"]))

    async def importar_historico(
        self, *, user_id: str, source_ref: str, occurred_on: date, period: str,
        quien: str, concepto: Optional[str], amount: float, tipo: str, nota: str = "",
    ) -> bool:
        """Inserta una fila legacy sin modificar una importación previa."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """INSERT INTO fincheck.family_payments
                         (user_id, source_ref, occurred_on, period, quien, concepto, amount, tipo, nota)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                       ON CONFLICT (user_id, source_ref) DO NOTHING""",
                    (user_id, source_ref, occurred_on, period, quien, concepto, amount, tipo, nota),
                )
                return cur.rowcount == 1

    async def listar_pagos_propios(
        self, user_id: str, period: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT id, occurred_on, period, concepto, amount, nota, source_ref
                       FROM fincheck.family_payments
                       WHERE user_id = %s AND tipo = 'pago_propio'
                         AND (%s::text IS NULL OR period = %s)
                         AND deleted_at IS NULL
                       ORDER BY occurred_on, created_at, id""",
                    (user_id, period, period),
                )
                return [dict(fila) for fila in await cur.fetchall()]

    async def marcar_papelera_por_source_ref(self, user_id: str, source_ref: str) -> bool:
        """Para deshacer el pago que registró un vínculo (`propio:vinculo:<id>`)."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """UPDATE fincheck.family_payments
                       SET deleted_at = now(), updated_at = now()
                       WHERE user_id = %s AND source_ref = %s AND deleted_at IS NULL""",
                    (user_id, source_ref),
                )
                return cur.rowcount >= 1

    async def marcar_papelera_por_id(self, user_id: str, payment_id: str) -> bool:
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """UPDATE fincheck.family_payments
                       SET deleted_at = now(), updated_at = now()
                       WHERE user_id = %s AND id = %s AND deleted_at IS NULL""",
                    (user_id, payment_id),
                )
                return cur.rowcount == 1
