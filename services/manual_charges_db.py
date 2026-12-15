"""Acceso PostgreSQL a fincheck.manual_charges -- Bloque 4 (segunda
mitad) de la migración completa a Postgres (ver artifact "Ruta a
Postgres", 18-ago-26, y Skills/fincheck-supabase-migration/SKILL.md).
Mismo patrón que services/personal_data_db.py: pool async, dict_row,
set_request_context antes de cada operación.

Clave natural (user_id, concept, period) -- CARGAS MANUALES en Sheets es
un valor único por celda (concepto x mes), pisado en cada edición, sin
historial ni id que preservar.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Iterable, Optional

from psycopg.rows import dict_row
from services.postgres_pool import AsyncConnectionPool


def normalizar_concepto(concept: str) -> str:
    normalizado = str(concept or "").strip().lower()
    if not normalizado:
        raise ValueError("concept es obligatorio")
    return normalizado


class ManualChargesStore:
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

    async def upsert_reemplazar(
        self, *, user_id: str, concept: str, period: str, amount: float, confirmed: bool = True,
    ) -> str:
        """Pisa el monto -- mismo criterio que actualizar_carga_manual en
        Sheets (no suma, reemplaza el valor de la celda)."""
        concept = normalizar_concepto(concept)
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """INSERT INTO fincheck.manual_charges (user_id, concept, period, amount, confirmed)
                       VALUES (%s, %s, %s, %s, %s)
                       ON CONFLICT (user_id, concept, period) DO UPDATE SET
                         amount = EXCLUDED.amount, confirmed = EXCLUDED.confirmed, updated_at = now()
                       RETURNING id""",
                    (user_id, concept, period, amount, confirmed),
                )
                fila = await cur.fetchone()
                return str(fila["id"])

    async def guardar_con_anterior(
        self, *, user_id: str, concept: str, period: str, amount: float,
        confirmed: bool = True, sumar: bool = False,
    ) -> tuple[float, float]:
        """Upsert atómico que devuelve (monto anterior, monto guardado).
        `sumar` suma en la propia sentencia: antes "Sumar" leía, sumaba en
        Python y pisaba, y dos cargas a la vez perdían una (auditoría
        29-nov-26). El FOR UPDATE hace esperar a la segunda y que vea el
        monto ya sumado por la primera."""
        concept = normalizar_concepto(concept)
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                # Dos sentencias: en un CTE la lectura corre después del
                # INSERT y no ve la fila (probado contra Postgres).
                await cur.execute(
                    """SELECT amount FROM fincheck.manual_charges
                       WHERE user_id = %s AND concept = %s AND period = %s
                       FOR UPDATE""",
                    (user_id, concept, period),
                )
                previo = await cur.fetchone()
                await cur.execute(
                    """INSERT INTO fincheck.manual_charges (user_id, concept, period, amount, confirmed)
                       VALUES (%s, %s, %s, %s, %s)
                       ON CONFLICT (user_id, concept, period) DO UPDATE SET
                         amount = CASE WHEN %s THEN fincheck.manual_charges.amount + EXCLUDED.amount
                                       ELSE EXCLUDED.amount END,
                         confirmed = EXCLUDED.confirmed, updated_at = now()
                       RETURNING amount""",
                    (user_id, concept, period, amount, confirmed, sumar),
                )
                fila = await cur.fetchone()
                return float(previo["amount"]) if previo else 0.0, float(fila["amount"])

    async def leer_estado(
        self, *, user_id: str, concept: str, period: str,
    ) -> Optional[dict[str, Any]]:
        """Lee una carga por su clave natural; ``None`` significa no cargada."""
        concept = normalizar_concepto(concept)
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT concept, period, amount, confirmed
                       FROM fincheck.manual_charges
                       WHERE user_id = %s AND concept = %s AND period = %s""",
                    (user_id, concept, period),
                )
                return await cur.fetchone()

    async def leer_estados(
        self, *, user_id: str, concepts: Iterable[str], period: str,
    ) -> dict[str, dict[str, Any]]:
        """Lee varios conceptos del mismo período en una única query."""
        conceptos = list(dict.fromkeys(normalizar_concepto(c) for c in concepts))
        if not conceptos:
            return {}
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT concept, period, amount, confirmed
                       FROM fincheck.manual_charges
                       WHERE user_id = %s AND period = %s AND concept = ANY(%s)
                       ORDER BY concept""",
                    (user_id, period, conceptos),
                )
                filas = await cur.fetchall()
        return {normalizar_concepto(fila["concept"]): fila for fila in filas}


def monto_como_sheets(amount: Decimal | float | int | str) -> int:
    """Mantiene el contrato histórico de Sheets: monto entero redondeado."""
    return int(round(float(amount)))
