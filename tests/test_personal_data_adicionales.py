import asyncio
from datetime import date
from unittest.mock import AsyncMock

from services.personal_data_db import PersonalDataStore


def _store_con_filas(filas):
    store = PersonalDataStore.__new__(PersonalDataStore)
    store._ensure_open = AsyncMock()
    cur = AsyncMock()
    cur.fetchall.return_value = filas

    class _Ctx:
        def __init__(self, value):
            self.value = value

        async def __aenter__(self):
            return self.value

        async def __aexit__(self, *_args):
            return False

    class _Conn:
        def transaction(self):
            return _Ctx(self)

        def cursor(self):
            return _Ctx(cur)

    class _Pool:
        def connection(self):
            return _Ctx(_Conn())

    store._pool = _Pool()
    return store, cur


def test_montos_adicionales_usa_lump_aunque_categoria_y_tarjeta_sean_null():
    store, cur = _store_con_filas([
        {"description": "Ramiro (MC)", "network": "MC", "total": 69000},
        {"description": "Bea (VISA)", "network": "VISA", "total": 28111},
    ])

    resultado = asyncio.run(store.montos_adicionales(
        "titular", date(2026, 9, 1), ["Ramiro", "Patricia", "Bea"],
    ))

    assert resultado == {
        "Ramiro": {"MC": 69000.0},
        "Patricia": {},
        "Bea": {"VISA": 28111.0},
    }
    sql = cur.execute.call_args_list[1].args[0]
    assert "t.external_ref LIKE 'lump-%%'" in sql
    assert "split_part(t.external_ref" in sql
    assert "ORDER BY t.created_at DESC" in sql


def test_montos_adicionales_compara_nombre_sin_depender_de_mayusculas():
    store, _ = _store_con_filas([
        {"description": "Bea (Visa)", "network": "visa", "total": 31222},
    ])

    resultado = asyncio.run(store.montos_adicionales(
        "titular", date(2026, 8, 1), ["Bea"],
    ))

    assert resultado == {"Bea": {"VISA": 31222.0}}


def test_montos_adicionales_prioriza_uuid_sobre_nombre_historico():
    papa_id = "2b4bae40-0888-5685-bbd7-0d56454d2e2e"
    store, _ = _store_con_filas([
        {"description": "Ramiro (MC)", "shared_with_user_id": papa_id,
         "network": "MC", "total": 69000},
    ])

    resultado = asyncio.run(store.montos_adicionales(
        "titular", date(2026, 9, 1), ["Papá"], {"Papá": papa_id},
    ))

    assert resultado == {"Papá": {"MC": 69000.0}}


def test_montos_adicionales_no_duplica_espejo_y_fila_nativa():
    bea_id = "963c3b41-620d-5837-a52f-f588a23edf48"
    store, _ = _store_con_filas([
        {"description": "Bea (VISA)", "shared_with_user_id": bea_id,
         "network": "VISA", "total": 28111, "source": "gastos_tc",
         "external_ref": "lump-visa-bea-ago26"},
        {"description": "Bea (VISA)", "shared_with_user_id": None,
         "network": "VISA", "total": 28111, "source": "sheets_gastos_tc",
         "external_ref": "lump-visa-bea-ago26"},
    ])

    resultado = asyncio.run(store.montos_adicionales(
        "titular", date(2026, 9, 1), ["Bea"], {"Bea": bea_id},
    ))

    assert resultado == {"Bea": {"VISA": 28111.0}}


def test_montos_adicionales_suma_lumps_distintos_de_misma_persona_y_red():
    bea_id = "963c3b41-620d-5837-a52f-f588a23edf48"
    store, _ = _store_con_filas([
        {"description": "Bea (VISA)", "shared_with_user_id": bea_id,
         "network": "VISA", "total": 28111, "source": "gastos_tc",
         "external_ref": "lump-visa-bea-tarjeta-1-ago26"},
        {"description": "Bea (VISA)", "shared_with_user_id": bea_id,
         "network": "VISA", "total": 31222, "source": "gastos_tc",
         "external_ref": "lump-visa-bea-tarjeta-2-ago26"},
    ])

    resultado = asyncio.run(store.montos_adicionales(
        "titular", date(2026, 8, 1), ["Bea"], {"Bea": bea_id},
    ))

    assert resultado == {"Bea": {"VISA": 59333.0}}


def test_migrar_external_ref_renombra_fila_activa():
    """Bug real, ago-26: reprocesar el PDF de Mastercard tras resolverse
    resumen_nro (antes "0") duplicaba la compra en vez de renombrar la
    fila vieja -- ver services/pdf_estado_cuenta.py::procesar_pdf_bna_master."""
    store, cur = _store_con_filas([])
    cur.rowcount = 1

    migrado = asyncio.run(store.migrar_external_ref(
        "titular", "gastos_tc", "pdf-bna-master-0-09127",
        "pdf-bna-master-099000000136-09127",
        "pdf:pdf-bna-master-099000000136-09127",
    ))

    assert migrado is True
    sql, params = cur.execute.call_args_list[1].args
    assert "UPDATE fincheck.transactions" in sql
    assert "deleted_at IS NULL" in sql
    assert params == (
        "pdf-bna-master-099000000136-09127",
        "pdf:pdf-bna-master-099000000136-09127",
        "titular", "gastos_tc", "pdf-bna-master-0-09127",
    )


def test_migrar_external_ref_sin_fila_legada_no_migra():
    store, cur = _store_con_filas([])
    cur.rowcount = 0

    migrado = asyncio.run(store.migrar_external_ref(
        "titular", "gastos_tc", "pdf-bna-master-0-99999",
        "pdf-bna-master-1-99999", "pdf:pdf-bna-master-1-99999",
    ))

    assert migrado is False
