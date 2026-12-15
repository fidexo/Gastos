"""Acceso PostgreSQL a fincheck.watcher_seen_items -- dedup durable de los
watchers MP/Gmail de usuarios secundarios (reemplaza la hoja "_VISTOS_WEBAPP"
en Sheets, ver services/scheduler.py::_detectar_con_vistos y migración
db/migrations/0050_watcher_seen_items.sql, B1 de la auditoría de
arquitectura, 8-sep-26). Sin auditoría a propósito (mismo criterio que
access_attempts/economic_indicators en 0040): es un checkpoint técnico
interno del watcher, no un dato de usuario.
"""
from __future__ import annotations

from psycopg.rows import dict_row
from services.postgres_pool import AsyncConnectionPool


class WatcherSeenStore:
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

    async def leer(self, user_id: str, servicio: str) -> set[str]:
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT external_id FROM fincheck.watcher_seen_items
                       WHERE user_id = %s AND service = %s""",
                    (user_id, servicio),
                )
                return {fila["external_id"] for fila in await cur.fetchall()}

    async def marcar(self, user_id: str, servicio: str, ids: list[str]) -> None:
        nuevos = list(dict.fromkeys(str(valor).strip() for valor in ids if str(valor).strip()))
        if not nuevos:
            return
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.executemany(
                    """INSERT INTO fincheck.watcher_seen_items (user_id, service, external_id)
                       VALUES (%s, %s, %s) ON CONFLICT DO NOTHING""",
                    [(user_id, servicio, valor) for valor in nuevos],
                )
