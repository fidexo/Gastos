"""Persistencia de conexiones OAuth en ``fincheck.oauth_connections``.

Esta capa nunca recibe tokens en texto plano: el borde de escritura los cifra
antes de llamar al store. La aplicación soporta una conexión activa por
proveedor y usuario; al conectar otra cuenta del mismo proveedor revoca la
anterior dentro de la misma transacción.
"""
from __future__ import annotations

from psycopg.rows import dict_row
from services.postgres_pool import AsyncConnectionPool


class OAuthConnectionsStore:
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

    async def upsert(
        self, *, user_id: str, provider: str, external_account_id: str,
        access_token_encrypted: str, refresh_token_encrypted: str,
        expires_at: str,
    ) -> None:
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                # Serializa callbacks del mismo owner/proveedor. El índice parcial
                # es el backstop; este mutex permite revocar la cuenta anterior y
                # activar la nueva sin que dos callbacks se intercalen.
                await cur.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                    (f"oauth:{user_id}:{provider}",),
                )
                await cur.execute(
                    """UPDATE fincheck.oauth_connections
                       SET status = 'revoked', updated_at = now()
                       WHERE user_id = %s AND provider = %s
                         AND external_account_id <> %s AND status = 'active'""",
                    (user_id, provider, external_account_id),
                )
                await cur.execute(
                    """INSERT INTO fincheck.oauth_connections
                         (user_id, provider, external_account_id,
                          access_token_encrypted, refresh_token_encrypted,
                          expires_at, status)
                       VALUES (%s, %s, %s, %s, %s, %s, 'active')
                       ON CONFLICT (user_id, provider, external_account_id)
                       DO UPDATE SET
                         access_token_encrypted = EXCLUDED.access_token_encrypted,
                         refresh_token_encrypted = EXCLUDED.refresh_token_encrypted,
                         expires_at = EXCLUDED.expires_at,
                         status = 'active', updated_at = now()""",
                    (user_id, provider, external_account_id,
                     access_token_encrypted, refresh_token_encrypted, expires_at),
                )

    async def obtener_activa(self, user_id: str, provider: str) -> dict | None:
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT provider, external_account_id,
                              access_token_encrypted, refresh_token_encrypted,
                              expires_at, status
                       FROM fincheck.oauth_connections
                       WHERE user_id = %s AND provider = %s AND status = 'active'
                       ORDER BY updated_at DESC
                       LIMIT 1""",
                    (user_id, provider),
                )
                return await cur.fetchone()

    async def listar_usuarios_activos(self, provider: str, admin_user_id: str) -> list[dict]:
        """Usuarios Fincheck activos con una conexión activa del proveedor.

        La enumeración es una operación interna del scheduler y, a diferencia
        de ``obtener_activa``, necesita atravesar owners. El contexto admin es
        explícito permite enumerar ``users``. La policy owner-only de
        ``oauth_connections`` no admite admin, por lo que cada conexión se
        comprueba después bajo el contexto de su propio owner.
        """
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute(
                    "SELECT fincheck.set_request_context(%s, true)",
                    (admin_user_id,),
                )
                await cur.execute(
                    """SELECT id AS user_id, email_normalized AS email
                       FROM fincheck.users
                       WHERE status = 'active'
                       ORDER BY id"""
                )
                usuarios = await cur.fetchall()
        resultado = []
        for usuario in usuarios:
            if await self.obtener_activa(str(usuario["user_id"]), provider):
                resultado.append(usuario)
        return resultado

    async def marcar_reauth_requerido(self, user_id: str, provider: str) -> bool:
        """El refresh_token murió (invalid_grant) -- no tiene sentido seguir
        reintentando. Deja de aparecer en obtener_activa(), así que el
        próximo tick del watcher la salta directo sin llamar de nuevo al
        proveedor, y estado_conexiones()/Ajustes reflejan "desconectado" en
        vez de mentir "conectado" para siempre (bug real, 1-sep-26).

        Devuelve True solo si esta llamada fue la que hizo la transición
        (había una fila 'active' y quedó 'reauth_required') -- el caller
        (services/scheduler.py) lo usa para avisar por Telegram UNA sola
        vez por corte, no en cada tick mientras siga rota (1-sep-26,
        corregido para instantáneo: el aviso sale de acá directo, Cloud
        Run YA puede mandar Telegram sin bot en memoria, ver
        services/alertas_conexion.py::avisar_standalone -- ya no hace
        falta esperar hasta 15 min al próximo tick del bot local)."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """UPDATE fincheck.oauth_connections
                       SET status = 'reauth_required', updated_at = now()
                       WHERE user_id = %s AND provider = %s AND status = 'active'""",
                    (user_id, provider),
                )
                return cur.rowcount > 0

    async def obtener_estado(self, user_id: str, provider: str) -> str | None:
        """Estado real más reciente, sin filtrar por 'active' -- a
        diferencia de obtener_activa(), esto sí puede devolver
        'reauth_required' (para que un job local pueda avisar que hace
        falta reconectar)."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT status FROM fincheck.oauth_connections
                       WHERE user_id = %s AND provider = %s
                       ORDER BY updated_at DESC
                       LIMIT 1""",
                    (user_id, provider),
                )
                fila = await cur.fetchone()
                return fila["status"] if fila else None
