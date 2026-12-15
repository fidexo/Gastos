import asyncio
from unittest.mock import AsyncMock

import pytest
from psycopg.errors import UniqueViolation

from services.personal_data_db import CategoriaBaseError, CategoriaDuplicadaError, PersonalDataStore

USER_ID = "41bfbfa0-6f02-5c97-82b9-39c7f5a1de14"


def _store(*, fetchone=None, fetchall=None, rowcount=1):
    store = PersonalDataStore.__new__(PersonalDataStore)
    store._ensure_open = AsyncMock()
    cur = AsyncMock()
    cur.execute = AsyncMock()
    cur.fetchone = AsyncMock(side_effect=fetchone if isinstance(fetchone, list) else None,
                             return_value=None if isinstance(fetchone, list) else fetchone)
    cur.fetchall = AsyncMock(return_value=fetchall or [])
    cur.rowcount = rowcount

    class Ctx:
        def __init__(self, value): self.value = value
        async def __aenter__(self): return self.value
        async def __aexit__(self, *_args): return False

    class Conn:
        def transaction(self): return Ctx(self)
        def cursor(self): return Ctx(cur)

    class Pool:
        def connection(self): return Ctx(Conn())

    store._pool = Pool()
    return store, cur


def test_listar_detalle_excluye_archivadas_y_expone_base():
    store, cur = _store(fetchall=[{"name": "Comida", "is_base": True}, {"name": "Mascotas", "is_base": False}])
    resultado = asyncio.run(store.listar_categorias_detalle(USER_ID))
    assert resultado == [{"name": "Comida", "is_base": True}, {"name": "Mascotas", "is_base": False}]
    sql = " ".join(cur.execute.call_args_list[1].args[0].lower().split())
    assert "archived_at is null" in sql


def test_resolver_categoria_excluye_archivadas():
    store, cur = _store(fetchone=None)
    assert asyncio.run(store.resolver_categoria(USER_ID, "Mascotas")) is None
    assert "archived_at is null" in " ".join(cur.execute.call_args_list[1].args[0].lower().split())


def test_crear_restaura_si_el_nombre_estaba_archivado():
    store, cur = _store()
    asyncio.run(store.agregar_categoria_propia(USER_ID, "Mascotas"))
    sql = " ".join(cur.execute.call_args_list[1].args[0].lower().split())
    assert "do update set archived_at = null" in sql


def test_renombrar_categoria_propia_activa():
    store, cur = _store(fetchone={"id": "cat-id"}, rowcount=1)
    assert asyncio.run(store.renombrar_categoria_propia(USER_ID, "Mascotas", "Animales")) is True
    sql, params = cur.execute.call_args_list[2].args
    assert "is_base = false" in sql
    assert "archived_at is null" in sql.lower()
    assert params == ("Animales", USER_ID, "Mascotas")


def test_renombrar_arrastra_el_texto_de_categoria_del_ledger_compartido():
    store, cur = _store(fetchone={"id": "cat-id"}, rowcount=1)
    assert asyncio.run(store.renombrar_categoria_propia(USER_ID, "Rocky", "Mascotas")) is True
    compartidas = [c.args for c in cur.execute.call_args_list[3:]]
    assert [" ".join(sql.split()) for sql, _ in compartidas] == [
        "UPDATE fincheck.shared_expenses SET category = %s WHERE created_by = %s AND lower(category) = lower(%s)",
        "UPDATE fincheck.shared_recurrences SET category = %s WHERE created_by = %s AND lower(category) = lower(%s)",
        "UPDATE fincheck.detected_movements SET suggested_category = %s WHERE user_id = %s AND lower(suggested_category) = lower(%s)",
    ]
    assert all(params == ("Mascotas", USER_ID, "Rocky") for _, params in compartidas)


def test_renombrar_categoria_duplicada_da_error_de_dominio():
    store, cur = _store(fetchone={"id": "cat-id"})
    cur.execute.side_effect = [None, None, UniqueViolation()]
    with pytest.raises(CategoriaDuplicadaError, match="Animales"):
        asyncio.run(store.renombrar_categoria_propia(USER_ID, "Mascotas", "Animales"))


def test_renombrar_categoria_base_se_rechaza():
    store, _cur = _store(fetchone=[None, {"1": 1}])
    with pytest.raises(CategoriaBaseError, match="base"):
        asyncio.run(store.renombrar_categoria_propia(USER_ID, "Comida", "Alimentos"))


def test_archivar_categoria_propia_es_soft_delete_sin_mirar_transacciones():
    store, cur = _store(rowcount=1)
    assert asyncio.run(store.archivar_categoria_propia(USER_ID, "Mascotas")) is True
    sql = " ".join(cur.execute.call_args_list[1].args[0].lower().split())
    assert "archived_at = now()" in sql
    assert "transactions" not in sql


def test_archivar_categoria_base_se_rechaza():
    store, _cur = _store(fetchone={"1": 1}, rowcount=0)
    with pytest.raises(CategoriaBaseError, match="base"):
        asyncio.run(store.archivar_categoria_propia(USER_ID, "Comida"))
