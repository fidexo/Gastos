"""Contrato del pool PostgreSQL compartido por proceso."""
import asyncio

import services.postgres_pool as postgres_pool


class _FakePhysicalPool:
    instances = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.closed = True
        self.open_calls = 0
        self.close_calls = 0
        self.connections = []
        self.__class__.instances.append(self)

    async def open(self):
        self.open_calls += 1
        self.closed = False

    async def close(self):
        self.close_calls += 1
        self.closed = True

    def connection(self, *args, **kwargs):
        token = (args, kwargs)
        self.connections.append(token)
        return token


def _reset(monkeypatch):
    postgres_pool._pools.clear()
    postgres_pool._open_locks.clear()
    _FakePhysicalPool.instances.clear()
    monkeypatch.setattr(postgres_pool, "_PsycopgAsyncConnectionPool", _FakePhysicalPool)


def test_dos_stores_comparten_un_pool_fisico_acotado(monkeypatch):
    _reset(monkeypatch)

    async def escenario():
        uno = postgres_pool.AsyncConnectionPool(conninfo="postgresql://test", max_size=5)
        dos = postgres_pool.AsyncConnectionPool(conninfo="postgresql://test", max_size=5)
        await asyncio.gather(uno.open(), dos.open())

        assert len(_FakePhysicalPool.instances) == 1
        fisico = _FakePhysicalPool.instances[0]
        assert fisico.kwargs["min_size"] == 0
        assert fisico.kwargs["max_size"] == 2
        assert fisico.open_calls == 1

        await uno.close()
        assert uno.closed is True
        assert dos.closed is False
        assert fisico.closed is False
        assert dos.connection() == ((), {})

    asyncio.run(escenario())


def test_close_all_cierra_el_pool_fisico(monkeypatch):
    _reset(monkeypatch)

    async def escenario():
        handle = postgres_pool.AsyncConnectionPool(conninfo="postgresql://test")
        await handle.open()
        fisico = _FakePhysicalPool.instances[0]

        await postgres_pool.close_all_pools()

        assert fisico.close_calls == 1
        assert postgres_pool._pools == {}

    asyncio.run(escenario())


def test_min_size_configurable_mantiene_conexiones_y_valida_al_entregar(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("POSTGRES_POOL_MAX_SIZE", "10")
    monkeypatch.setenv("POSTGRES_POOL_MIN_SIZE", "6")
    monkeypatch.setattr(postgres_pool._PsycopgAsyncConnectionPool, "check_connection", "chk", raising=False)

    postgres_pool.AsyncConnectionPool(conninfo="postgresql://test-min")

    fisico = _FakePhysicalPool.instances[0]
    assert fisico.kwargs["min_size"] == 6 and fisico.kwargs["max_size"] == 10
    assert fisico.kwargs["check"] == "chk"


def test_min_size_nunca_supera_el_maximo_ni_es_invalido(monkeypatch):
    _reset(monkeypatch)
    monkeypatch.setenv("POSTGRES_POOL_MAX_SIZE", "4")
    monkeypatch.setenv("POSTGRES_POOL_MIN_SIZE", "9")
    monkeypatch.setattr(postgres_pool._PsycopgAsyncConnectionPool, "check_connection", "chk", raising=False)
    postgres_pool.AsyncConnectionPool(conninfo="postgresql://a")
    assert _FakePhysicalPool.instances[0].kwargs["min_size"] == 4
    monkeypatch.setenv("POSTGRES_POOL_MIN_SIZE", "basura")
    postgres_pool.AsyncConnectionPool(conninfo="postgresql://b")
    assert _FakePhysicalPool.instances[1].kwargs["min_size"] == 0
