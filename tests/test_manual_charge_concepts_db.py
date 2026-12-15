import asyncio
from datetime import date
from unittest.mock import AsyncMock

import pytest

from services.manual_charge_concepts_db import (
    ConceptoDuplicadoError,
    ManualChargeConceptsStore,
    normalizar_concepto,
)


MARTIN_UID = "41bfbfa0-6f02-5c97-82b9-39c7f5a1de14"


def _store(fetchone_resultado=None, fetchall_resultado=None, rowcount=1):
    store = ManualChargeConceptsStore.__new__(ManualChargeConceptsStore)
    store._ensure_open = AsyncMock()
    cur = AsyncMock()
    cur.execute = AsyncMock()
    cur.fetchone = AsyncMock(return_value=fetchone_resultado)
    cur.fetchall = AsyncMock(return_value=fetchall_resultado or [])
    cur.rowcount = rowcount

    class Ctx:
        def __init__(self, value):
            self.value = value

        async def __aenter__(self):
            return self.value

        async def __aexit__(self, *args):
            return False

    class Conn:
        def transaction(self):
            return Ctx(self)

        def cursor(self):
            return Ctx(cur)

    class Pool:
        def connection(self):
            return Ctx(Conn())

    store._pool = Pool()
    return store, cur


def test_concepto_se_normaliza_sin_distinguir_mayusculas_ni_espacios():
    assert normalizar_concepto("  Reintegro Mati ") == "reintegro mati"


def test_concepto_vacio_es_invalido():
    with pytest.raises(ValueError):
        normalizar_concepto("   ")


def test_listar_activos_devuelve_lo_que_trae_la_query():
    store, cur = _store(fetchall_resultado=[
        {"concept": "sueldo", "label": "Sueldo", "bucket": "ingreso"},
    ])

    resultado = asyncio.run(store.listar_activos(MARTIN_UID))

    assert resultado == [{"concept": "sueldo", "label": "Sueldo", "bucket": "ingreso"}]
    sql = " ".join(cur.execute.call_args_list[1].args[0].lower().split())
    assert "archived_at is null" in sql


def test_crear_bucket_invalido_no_llega_a_la_db():
    store, cur = _store()

    with pytest.raises(ValueError):
        asyncio.run(store.crear(MARTIN_UID, "algo", "Algo", "familia"))
    cur.execute.assert_not_awaited()


def test_crear_concepto_duplicado_no_inserta():
    store, cur = _store(fetchone_resultado={"1": 1})

    with pytest.raises(ConceptoDuplicadoError):
        asyncio.run(store.crear(MARTIN_UID, "sueldo", "Sueldo", "ingreso"))
    assert cur.execute.await_count == 2  # set_request_context + SELECT de colisión, sin INSERT


def test_crear_concepto_nuevo_inserta():
    store, cur = _store()
    # SELECT de colisión (None = no hay duplicado) -> INSERT ... RETURNING id
    cur.fetchone.side_effect = [None, {"id": "concept-uuid-1"}]

    asyncio.run(store.crear(MARTIN_UID, " Reintegro Mati ", "Reintegro Mati", "ingreso"))

    # set_request_context + SELECT colisión + INSERT concepto + INSERT versión
    assert cur.execute.await_count == 4
    insert_sql, params = cur.execute.call_args_list[2].args
    assert "insert into fincheck.manual_charge_concepts" in insert_sql.lower()
    assert params == (MARTIN_UID, "reintegro mati", "Reintegro Mati", "ingreso", None, False)
    version_sql, version_params = cur.execute.call_args_list[3].args
    assert "insert into fincheck.manual_charge_concept_versions" in version_sql.lower()
    assert version_params == ("concept-uuid-1", "Reintegro Mati", "ingreso", None, False, date.today().replace(day=1))


def test_crear_due_day_fuera_de_rango_no_llega_a_la_db():
    store, cur = _store()

    with pytest.raises(ValueError):
        asyncio.run(store.crear(MARTIN_UID, "garage", "Garage", "fijo", due_day=32))
    cur.execute.assert_not_awaited()


@pytest.mark.parametrize("concept", [
    "visa", "AMEX", " Mp ", "mastercard", "american express", "tarjeta mp",
])
def test_crear_concepto_reservado_no_llega_a_la_db(concept):
    """services/resumen_db.py::conceptos_carga usa estos mismos slugs como
    pseudo-concepto de tarjeta -- un concepto propio con ese nombre entraría
    dos veces al cálculo de RESUMEN (auditoría 17-oct-26)."""
    store, cur = _store()

    with pytest.raises(ValueError):
        asyncio.run(store.crear(MARTIN_UID, concept, concept, "fijo"))
    cur.execute.assert_not_awaited()


def test_crear_con_due_day_y_ajustar_habil_los_persiste():
    store, cur = _store()
    cur.fetchone.side_effect = [None, {"id": "concept-uuid-2"}]

    asyncio.run(store.crear(MARTIN_UID, "garage", "Garage", "fijo", due_day=15, ajustar_habil=True))

    insert_sql, params = cur.execute.call_args_list[2].args
    assert params == (MARTIN_UID, "garage", "Garage", "fijo", 15, True)
    version_sql, version_params = cur.execute.call_args_list[3].args
    assert version_params == ("concept-uuid-2", "Garage", "fijo", 15, True, date.today().replace(day=1))


def test_renombrar_sin_cambios_no_toca_la_db():
    store, cur = _store()

    resultado = asyncio.run(store.renombrar(MARTIN_UID, "sueldo"))

    assert resultado is True
    cur.execute.assert_not_awaited()


def test_renombrar_bucket_invalido():
    store, cur = _store()

    with pytest.raises(ValueError):
        asyncio.run(store.renombrar(MARTIN_UID, "sueldo", bucket="familia"))


def test_renombrar_devuelve_false_si_no_existe():
    store, cur = _store(rowcount=0)

    resultado = asyncio.run(store.renombrar(MARTIN_UID, "no_existe", label="Nuevo"))

    assert resultado is False


def test_archivar_marca_archived_at():
    store, cur = _store()
    # UPDATE ... RETURNING id -> SELECT versión vigente (None = sin versión,
    # p.ej. un concepto sembrado antes de la migración 0054 sin backfill).
    cur.fetchone.side_effect = [{"id": "concept-1"}, None]

    resultado = asyncio.run(store.archivar(MARTIN_UID, "depto"))

    assert resultado is True
    sql = " ".join(cur.execute.call_args_list[1].args[0].lower().split())
    assert "archived_at = now()" in sql


def test_archivar_borra_version_nacida_este_mismo_periodo():
    store, cur = _store()
    periodo_actual = date.today().replace(day=1)
    cur.fetchone.side_effect = [
        {"id": "concept-1"},
        {"id": "version-1", "valid_from": periodo_actual},
    ]

    asyncio.run(store.archivar(MARTIN_UID, "depto"))

    delete_sql, delete_params = cur.execute.call_args_list[-1].args
    assert "delete from fincheck.manual_charge_concept_versions" in delete_sql.lower()
    assert delete_params == ("version-1",)


def test_archivar_cierra_version_nacida_en_periodo_anterior():
    store, cur = _store()
    periodo_anterior = date(2026, 8, 1)
    cur.fetchone.side_effect = [
        {"id": "concept-1"},
        {"id": "version-1", "valid_from": periodo_anterior},
    ]

    asyncio.run(store.archivar(MARTIN_UID, "depto"))

    update_sql, update_params = cur.execute.call_args_list[-1].args
    assert "set valid_until" in update_sql.lower()
    assert update_params == (date.today().replace(day=1), "version-1")


def test_renombrar_actualiza_version_del_mismo_periodo_en_el_lugar():
    store, cur = _store()
    periodo_actual = date.today().replace(day=1)
    cur.fetchone.side_effect = [
        {"id": "concept-1", "label": "Depto nuevo", "bucket": "fijo", "due_day": None, "ajustar_habil": False},
        {"id": "version-1", "valid_from": periodo_actual},
    ]

    asyncio.run(store.renombrar(MARTIN_UID, "depto", label="Depto nuevo"))

    ultima_sql, ultimos_params = cur.execute.call_args_list[-1].args
    assert "update fincheck.manual_charge_concept_versions" in ultima_sql.lower()
    assert "set label" in ultima_sql.lower()
    assert ultimos_params == ("Depto nuevo", "fijo", None, False, "version-1")
    # No abre una versión nueva -- 4 execute: set_request_context, UPDATE
    # concepto, SELECT versión vigente, UPDATE versión (sin INSERT extra).
    assert cur.execute.await_count == 4


def test_renombrar_en_periodo_nuevo_cierra_la_vieja_y_abre_otra():
    store, cur = _store()
    periodo_anterior = date(2026, 8, 1)
    cur.fetchone.side_effect = [
        {"id": "concept-1", "label": "Depto nuevo", "bucket": "fijo", "due_day": None, "ajustar_habil": False},
        {"id": "version-1", "valid_from": periodo_anterior},
    ]

    asyncio.run(store.renombrar(MARTIN_UID, "depto", label="Depto nuevo"))

    cierre_sql, cierre_params = cur.execute.call_args_list[-2].args
    assert "set valid_until" in cierre_sql.lower()
    assert cierre_params == (date.today().replace(day=1), "version-1")
    apertura_sql, apertura_params = cur.execute.call_args_list[-1].args
    assert "insert into fincheck.manual_charge_concept_versions" in apertura_sql.lower()
    assert apertura_params == ("concept-1", "Depto nuevo", "fijo", None, False, date.today().replace(day=1))


def test_renombrar_bucket_invalido_con_due_day_no_llega_a_la_db():
    store, cur = _store()

    with pytest.raises(ValueError):
        asyncio.run(store.renombrar(MARTIN_UID, "depto", due_day=40))
    cur.execute.assert_not_awaited()


def test_renombrar_puede_asignar_due_day_sin_tocar_label_ni_bucket():
    store, cur = _store()
    periodo_actual = date.today().replace(day=1)
    cur.fetchone.side_effect = [
        {"id": "concept-1", "label": "Depto", "bucket": "fijo", "due_day": 10, "ajustar_habil": True},
        {"id": "version-1", "valid_from": periodo_actual},
    ]

    asyncio.run(store.renombrar(MARTIN_UID, "depto", due_day=10, ajustar_habil=True))

    update_sql, update_params = cur.execute.call_args_list[1].args
    assert "due_day = %s" in update_sql
    assert "ajustar_habil = %s" in update_sql
    # label/bucket via COALESCE(None,...) no cambian; due_day/ajustar_habil sí.
    assert update_params == (None, None, 10, True, MARTIN_UID, "depto")


def test_renombrar_puede_limpiar_due_day_seteandolo_a_none_explicitamente():
    store, cur = _store()
    periodo_actual = date.today().replace(day=1)
    cur.fetchone.side_effect = [
        {"id": "concept-1", "label": "Garage", "bucket": "fijo", "due_day": None, "ajustar_habil": False},
        {"id": "version-1", "valid_from": periodo_actual},
    ]

    # due_day=None (a diferencia de omitirlo) SÍ debe llegar a la UPDATE --
    # es la forma de sacarle el vencimiento a un concepto que ya tenía uno.
    asyncio.run(store.renombrar(MARTIN_UID, "garage", due_day=None))

    update_sql, update_params = cur.execute.call_args_list[1].args
    assert "due_day = %s" in update_sql
    assert update_params == (None, None, None, MARTIN_UID, "garage")


def test_archivar_devuelve_false_si_ya_estaba_archivado():
    store, cur = _store(rowcount=0)

    resultado = asyncio.run(store.archivar(MARTIN_UID, "depto"))

    assert resultado is False


def test_buckets_de_arma_mapa_concepto_bucket():
    store, cur = _store(fetchall_resultado=[
        {"concept": "sueldo", "label": "Sueldo", "bucket": "ingreso"},
        {"concept": "depto", "label": "Depto", "bucket": "fijo"},
    ])

    resultado = asyncio.run(store.buckets_de(MARTIN_UID))

    assert resultado == {"sueldo": "ingreso", "depto": "fijo"}
