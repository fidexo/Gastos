# services/pending_changes_db.py
"""Pila de /deshacer contra fincheck.pending_changes -- reemplaza la hoja
CAMBIOS_PENDIENTES (ver services/cambios.py, que expone el contrato público
sin cambios, y migración 0043).

El "compare-and-swap" contra el tope (replace_top/pop) usa `SELECT ...
FOR UPDATE` dentro de una transacción real: la segunda llamada concurrente
(bot local + webapp, mismo usuario, procesos distintos) bloquea hasta que
la primera termina, y al retomar ve el tope YA actualizado -- detecta el
mismatch contra `esperado` sin la ventana de carrera que tenía Sheets
(leer, comparar y recién ahí escribir, sin ningún lock real de por medio).
"""
from __future__ import annotations

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from services.postgres_pool import AsyncConnectionPool

MAX_CAMBIOS = 5


class PendingChangesStore:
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

    async def cargar(self, user_id: str) -> list[dict]:
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT payload FROM fincheck.pending_changes
                       WHERE user_id = %s ORDER BY created_at ASC""",
                    (user_id,),
                )
                return [r["payload"] for r in await cur.fetchall()]

    async def push(self, user_id: str, cambio: dict, idempotency_key: str | None = None) -> list[dict]:
        """idempotency_key (migración 0060): si dos llamadas comparten
        user_id+clave, la segunda no inserta nada nuevo (ON CONFLICT DO
        NOTHING) -- usado por aceptar_movimiento para poder reintentar
        push_cambio sin duplicar la entrada de undo. None conserva la
        semántica histórica de siempre sumar una entrada."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """INSERT INTO fincheck.pending_changes (user_id, payload, idempotency_key)
                       VALUES (%s, %s, %s)
                       ON CONFLICT (user_id, idempotency_key) WHERE idempotency_key IS NOT NULL
                       DO NOTHING""",
                    (user_id, Jsonb(cambio), idempotency_key),
                )
                await cur.execute(
                    """DELETE FROM fincheck.pending_changes
                       WHERE user_id = %s AND id NOT IN (
                           SELECT id FROM fincheck.pending_changes
                           WHERE user_id = %s ORDER BY created_at DESC LIMIT %s
                       )""",
                    (user_id, user_id, MAX_CAMBIOS),
                )
                await cur.execute(
                    """SELECT payload FROM fincheck.pending_changes
                       WHERE user_id = %s ORDER BY created_at ASC""",
                    (user_id,),
                )
                return [r["payload"] for r in await cur.fetchall()]

    async def replace_top(self, user_id: str, esperado: dict | None, cambio: dict) -> tuple[list[dict], bool]:
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT id, payload FROM fincheck.pending_changes
                       WHERE user_id = %s ORDER BY created_at DESC LIMIT 1 FOR UPDATE""",
                    (user_id,),
                )
                tope = await cur.fetchone()
                actual = tope["payload"] if tope else None
                if actual != esperado:
                    return await self._todos(cur, user_id), False
                if tope:
                    await cur.execute(
                        "UPDATE fincheck.pending_changes SET payload = %s WHERE id = %s",
                        (Jsonb(cambio), tope["id"]),
                    )
                else:
                    await cur.execute(
                        "INSERT INTO fincheck.pending_changes (user_id, payload) VALUES (%s, %s)",
                        (user_id, Jsonb(cambio)),
                    )
                return await self._todos(cur, user_id), True

    async def pop(self, user_id: str, esperado: dict | None) -> tuple[list[dict], bool]:
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT id, payload FROM fincheck.pending_changes
                       WHERE user_id = %s ORDER BY created_at DESC LIMIT 1 FOR UPDATE""",
                    (user_id,),
                )
                tope = await cur.fetchone()
                actual = tope["payload"] if tope else None
                if actual != esperado:
                    return await self._todos(cur, user_id), False
                if tope:
                    await cur.execute("DELETE FROM fincheck.pending_changes WHERE id = %s", (tope["id"],))
                return await self._todos(cur, user_id), True

    @staticmethod
    async def _todos(cur, user_id: str) -> list[dict]:
        await cur.execute(
            """SELECT payload FROM fincheck.pending_changes
               WHERE user_id = %s ORDER BY created_at ASC""",
            (user_id,),
        )
        return [r["payload"] for r in await cur.fetchall()]


