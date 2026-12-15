"""Acceso PostgreSQL mínimo para identidad durante la migración desde Sheets.

No contiene lógica financiera. Todas las operaciones pasan por funciones SQL
con permisos acotados; el rol de Cloud Run no es ``postgres`` y no puede
saltear RLS.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from psycopg.rows import dict_row
from services.postgres_pool import AsyncConnectionPool


@dataclass(frozen=True)
class DatabaseUser:
    id: str
    email: str
    display_name: str
    status: str
    is_admin: bool


class DatabaseIdentityStore:
    def __init__(self, database_url: str):
        self._pool = AsyncConnectionPool(
            conninfo=database_url,
            min_size=0,
            max_size=5,
            open=False,
            kwargs={"row_factory": dict_row},
        )

    async def _ensure_open(self) -> None:
        if self._pool.closed:
            await self._pool.open()

    @staticmethod
    def _user(row: dict[str, Any] | None) -> DatabaseUser | None:
        if not row:
            return None
        return DatabaseUser(
            id=str(row["id"]),
            email=row["email"],
            display_name=row["display_name"],
            status=row["status"],
            is_admin=row["is_admin"],
        )

    async def lookup(self, google_subject: str, email: str) -> DatabaseUser | None:
        await self._ensure_open()
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "SELECT * FROM fincheck.lookup_user_identity(%s, %s)",
                    (google_subject, email),
                )
                return self._user(await cur.fetchone())

    async def activate(self, google_subject: str, email: str, display_name: str) -> DatabaseUser:
        await self._ensure_open()
        async with self._pool.connection() as conn:
            async with conn.transaction():
                async with conn.cursor() as cur:
                    await cur.execute(
                        "SELECT fincheck.activate_user(%s, %s, %s) AS user_id",
                        (google_subject, email, display_name),
                    )
                    row = await cur.fetchone()
                    await cur.execute(
                        "SELECT * FROM fincheck.lookup_user_identity(%s, %s)",
                        (google_subject, email),
                    )
                    user = self._user(await cur.fetchone())
                    if not row or not user:
                        raise RuntimeError("No se pudo activar el usuario en PostgreSQL")
                    from services.shared_ledger_db import cachear_actor_identidad
                    cachear_actor_identidad(user.email, user.id, user.display_name)
                    return user

    async def status_por_id(self, user_id: str) -> str | None:
        """Estado actual (`active`/`disabled`/`blocked`) de un usuario ya
        identificado por su propio id -- usado para revalidar la sesión en
        cada request (ver auth.py::_status_activo), no para login. `None`
        si el id no existe (usuario borrado)."""
        await self._ensure_open()
        async with self._pool.connection() as conn:
            async with conn.transaction():
                async with conn.cursor() as cur:
                    await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                    await cur.execute("SELECT status FROM fincheck.users WHERE id = %s", (user_id,))
                    row = await cur.fetchone()
                    return row["status"] if row else None

    async def is_admin_por_id(self, user_id: str) -> bool:
        """Sólo para gatear acciones sensibles (ej. reservar expected_email
        al agregar un integrante placeholder, ver auth.py::es_admin) --
        `False` si el id no existe."""
        await self._ensure_open()
        async with self._pool.connection() as conn:
            async with conn.transaction():
                async with conn.cursor() as cur:
                    await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                    await cur.execute("SELECT is_admin FROM fincheck.users WHERE id = %s", (user_id,))
                    row = await cur.fetchone()
                    return bool(row and row["is_admin"])

    async def id_por_email_admin(self, admin_user_id: str, email: str) -> str | None:
        """Resuelve el id de OTRO usuario por email -- sólo pensado para el
        "ver como" de solo lectura de un admin (ver auth.py::es_admin,
        webapp/backend/shared_ledger_pg.py::require_user_id_lectura).
        Usa el mismo bypass de RLS que la policy `users_self_read`
        (`current_is_admin()`, ver migración 0001) pasando is_admin=true al
        contexto -- el caller DEBE haber validado que admin_user_id es
        realmente admin antes de llamar, esto no lo revalida."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, true)", (admin_user_id,))
                await cur.execute(
                    "SELECT id FROM fincheck.users WHERE email_normalized = lower(trim(%s)) AND status = 'active'",
                    (email,),
                )
                row = await cur.fetchone()
                return str(row["id"]) if row else None

    async def activation_allowed(self, google_subject: str, ip_hash: str) -> bool:
        await self._ensure_open()
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "SELECT fincheck.activation_attempt_allowed(%s, %s) AS allowed",
                    (google_subject, ip_hash),
                )
                row = await cur.fetchone()
                return bool(row and row["allowed"])

    async def record_attempt(
        self, google_subject: str, email: str, ip_hash: str, succeeded: bool
    ) -> None:
        await self._ensure_open()
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "SELECT fincheck.record_access_attempt(%s, %s, %s, %s)",
                    (google_subject, email, ip_hash, succeeded),
                )

    async def close(self) -> None:
        if not self._pool.closed:
            await self._pool.close()
