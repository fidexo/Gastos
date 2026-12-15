"""Pool PostgreSQL compartido por proceso.

Los stores de Fincheck son objetos livianos y muchos se crean por request.
Crear un ``AsyncConnectionPool`` real en cada uno multiplica las conexiones
contra el mismo rol de Supabase. Este adaptador conserva la interfaz mínima
que usan los stores, pero todos los handles con el mismo ``conninfo`` delegan
en un único pool físico acotado.
"""
from __future__ import annotations

import asyncio
import os
from typing import Any

from psycopg_pool import AsyncConnectionPool as _PsycopgAsyncConnectionPool


_DEFAULT_MAX_SIZE = 2
_pools: dict[str, _PsycopgAsyncConnectionPool] = {}
_open_locks: dict[str, asyncio.Lock] = {}


def _max_size() -> int:
    try:
        return max(1, int(os.getenv("POSTGRES_POOL_MAX_SIZE", _DEFAULT_MAX_SIZE)))
    except (TypeError, ValueError):
        return _DEFAULT_MAX_SIZE


def _min_size(max_size: int) -> int:
    """Conexiones mantenidas abiertas (0 = el pool arranca vacío).

    Abrir una conexión nueva Cloud Run (EEUU) -> Supabase (Sudamérica) cuesta
    más de 1 s y el pool las abre de a pocas: una ráfaga de pedidos (carga de
    Compartido) hacía cola esperando conexiones recién creadas (medido
    9-oct-26). Con un mínimo, la ráfaga encuentra conexiones ya abiertas."""
    try:
        return min(max(0, int(os.getenv("POSTGRES_POOL_MIN_SIZE", 0))), max_size)
    except (TypeError, ValueError):
        return 0


class AsyncConnectionPool:
    """Handle compatible que reutiliza un pool físico por ``conninfo``."""

    def __init__(
        self, *, conninfo: str, min_size: int = 0, max_size: int = 5,
        open: bool = False, kwargs: dict[str, Any] | None = None, **pool_kwargs: Any,
    ) -> None:
        del min_size, max_size  # el límite es único por proceso, no por store
        self._key = conninfo
        self._closed = True
        if conninfo not in _pools:
            max_size_fisico = _max_size()
            min_size_fisico = _min_size(max_size_fisico)
            if min_size_fisico:
                # Una conexión inactiva puede haber muerto (pooler/red): se
                # valida al entregarla en vez de fallarle al pedido.
                pool_kwargs.setdefault("check", _PsycopgAsyncConnectionPool.check_connection)
            _pools[conninfo] = _PsycopgAsyncConnectionPool(
                conninfo=conninfo,
                min_size=min_size_fisico,
                max_size=max_size_fisico,
                open=False,
                kwargs=kwargs,
                **pool_kwargs,
            )
        self._pool = _pools[conninfo]
        if open:
            raise ValueError("Fincheck abre los pools async explícitamente con await open().")

    @property
    def closed(self) -> bool:
        return self._closed

    async def open(self) -> None:
        lock = _open_locks.setdefault(self._key, asyncio.Lock())
        async with lock:
            if self._pool.closed:
                await self._pool.open()
            self._closed = False

    async def close(self) -> None:
        # El pool físico pertenece al proceso, no a este store temporal.
        self._closed = True

    def get_stats(self) -> dict[str, int]:
        """Contadores del pool físico compartido (acumulados desde el inicio)."""
        return self._pool.get_stats()

    def connection(self, *args: Any, **kwargs: Any):
        if self._closed:
            raise RuntimeError("El store debe abrir el pool antes de pedir una conexión.")
        return self._pool.connection(*args, **kwargs)


async def close_all_pools() -> None:
    """Cierre explícito para shutdown/tests del proceso."""
    for pool in list(_pools.values()):
        if not pool.closed:
            await pool.close()
    _pools.clear()
    _open_locks.clear()
