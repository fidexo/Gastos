"""
tests/test_personal_data_db_integration.py — integration test REAL contra
Postgres para PersonalDataStore._upsert_transaccion_con_cursor
(RETURNING (xmax = 0) AS inserted).

Gap señalado en la auditoría de arquitectura del 8-sep-26 (memoria
auditoria_arquitectura_completa_7sep26.md, sección A2): el flag `insertado`
que usa aceptar_movimiento (webapp/backend/main.py) para no duplicar la
entrada de /deshacer se había validado solo a mano contra Supabase, sin
quedar como test repetible. Un cursor mockeado (como el resto de la suite)
no prueba nada acá -- lo que hay que confirmar es que Postgres de verdad
distingue un INSERT de un ON CONFLICT DO UPDATE en el mismo statement.

Opt-in a propósito, doble gate -- NO corre en la suite normal ni en CI:
    DATABASE_URL=<postgres real>
    FINCHECK_ALLOW_PROD_DB_TEST=I_UNDERSTAND
Todo el test corre dentro de UNA sola transacción con ROLLBACK explícito en
el finally (nunca COMMIT) -- crea sus propias transacciones de prueba
(source="test_integration") sobre un usuario EXISTENTE real (mismo UUID de
Martin que ya usa el resto de la suite, ver MARTIN en
tests/test_shared_ledger_db.py y config.BOT_OWNER_USER_ID en conftest.py),
nunca crea usuarios ni pisa filas reales de fincheck.transactions. Se evitó
a propósito crear un usuario descartable con fincheck.activate_user(): el
rol de runtime no tiene INSERT directo sobre fincheck.users (confirmado en
vivo), y el trigger de auditoría de esa tabla usa fincheck.current_user_id()
para actor_user_id -- en una conexión sin set_request_context previo, esa
llamada devolvió un UUID cero que no existe como fila real (comportamiento
de producción no relacionado con este test, no investigado más a fondo acá).
Para correrlo:
    DATABASE_URL=... FINCHECK_ALLOW_PROD_DB_TEST=I_UNDERSTAND \
        python -m pytest tests/test_personal_data_db_integration.py -v
"""
import asyncio
import os
import selectors
import sys
import uuid
from datetime import date

import pytest

from contextlib import asynccontextmanager

MARTIN_USER_ID = "41bfbfa0-6f02-5c97-82b9-39c7f5a1de14"

pytestmark = pytest.mark.skipif(
    not (os.getenv("DATABASE_URL") and os.getenv("FINCHECK_ALLOW_PROD_DB_TEST") == "I_UNDERSTAND"),
    reason="Opt-in: requiere DATABASE_URL real + FINCHECK_ALLOW_PROD_DB_TEST=I_UNDERSTAND",
)



class _PoolDeUnaConexion:
    """Hace que los metodos reales del store usen la transaccion del test."""
    closed = False

    def __init__(self, conn):
        self._conn = conn

    @asynccontextmanager
    async def connection(self):
        yield self._conn


async def _ejercitar_xmax():
    import psycopg
    from psycopg.rows import dict_row

    from services.personal_data_db import PersonalDataStore

    conn = await psycopg.AsyncConnection.connect(
        os.environ["DATABASE_URL"], row_factory=dict_row, autocommit=False,
    )
    try:
        async with conn.cursor() as cur:
            user_id = MARTIN_USER_ID
            await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))

            external_ref = f"ext-{uuid.uuid4()}"

            # 1) Insert nuevo -> insertado=True
            r1 = await PersonalDataStore._upsert_transaccion_con_cursor(
                cur, user_id=user_id, source="test_integration", source_ref="ref-1",
                occurred_on=date(2026, 9, 1), description="original",
                monto_con_signo=100.0, external_ref=external_ref,
            )
            assert r1.insertado is True

            # 2) Mismo external_ref, payload distinto -> pisa el conflicto, insertado=False
            r2 = await PersonalDataStore._upsert_transaccion_con_cursor(
                cur, user_id=user_id, source="test_integration", source_ref="ref-1-actualizada",
                occurred_on=date(2026, 9, 2), description="actualizada",
                monto_con_signo=250.0, external_ref=external_ref,
            )
            assert r2.insertado is False
            assert r2.transaction_id == r1.transaction_id

            await cur.execute(
                "SELECT description, amount, source_ref FROM fincheck.transactions WHERE id = %s",
                (r1.transaction_id,),
            )
            fila = await cur.fetchone()
            assert fila["description"] == "actualizada"
            assert float(fila["amount"]) == 250.0
            assert fila["source_ref"] == "ref-1-actualizada"

            # 3) Reintento IDÉNTICO al 2) -> sigue pisando el mismo conflicto, insertado=False
            r3 = await PersonalDataStore._upsert_transaccion_con_cursor(
                cur, user_id=user_id, source="test_integration", source_ref="ref-1-actualizada",
                occurred_on=date(2026, 9, 2), description="actualizada",
                monto_con_signo=250.0, external_ref=external_ref,
            )
            assert r3.insertado is False
            assert r3.transaction_id == r1.transaction_id

            # 4) external_ref distinto -> fila nueva, insertado=True de nuevo
            r4 = await PersonalDataStore._upsert_transaccion_con_cursor(
                cur, user_id=user_id, source="test_integration", source_ref="ref-2",
                occurred_on=date(2026, 9, 3), description="otra compra",
                monto_con_signo=50.0, external_ref=f"ext-{uuid.uuid4()}",
            )
            assert r4.insertado is True
            assert r4.transaction_id != r1.transaction_id
    finally:
        await conn.rollback()
        await conn.close()


def test_insertado_distingue_insert_nuevo_de_conflicto_y_reintento():
    # psycopg async no soporta el ProactorEventLoop default de Windows --
    # mismo patrón que main.py/scripts/*.py para correr contra Postgres real.
    loop_factory = (
        (lambda: asyncio.SelectorEventLoop(selectors.SelectSelector()))
        if sys.platform == "win32" else None
    )
    asyncio.run(_ejercitar_xmax(), loop_factory=loop_factory)


async def _ejercitar_atomicidad_y_periodos():
    import psycopg
    from psycopg.rows import dict_row

    from services.pdf_estado_cuenta import _filtrar_ya_en_gastos_bot
    from services.personal_data_db import PersonalDataStore

    conn = await psycopg.AsyncConnection.connect(
        os.environ["DATABASE_URL"], row_factory=dict_row, autocommit=False,
    )
    store = PersonalDataStore(os.environ["DATABASE_URL"])
    store._pool = _PoolDeUnaConexion(conn)
    user_id = MARTIN_USER_ID
    try:
        async with conn.cursor() as cur:
            await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))

        # El fallo del plan ocurre dentro de la misma transaccion/savepoint:
        # el padre tampoco puede sobrevivir.
        external_ref_fallido = f"atomic-{uuid.uuid4()}"
        with pytest.raises(ValueError, match="Numero de cuota fuera de rango"):
            await store.upsert_transaccion_con_resultado(
                user_id=user_id, source="test_integration",
                source_ref=f"pdf:{external_ref_fallido}", external_ref=external_ref_fallido,
                occurred_on=date(2026, 7, 1), description="ATOMIC TEST",
                monto_con_signo=123.0,
                plan_cuotas={
                    "installment_number": 3, "installment_count": 2,
                    "amount": 123.0, "due_period": date(2026, 7, 1),
                },
            )
        async with conn.cursor() as cur:
            await cur.execute(
                "SELECT count(*) AS n FROM fincheck.transactions WHERE user_id=%s AND source=%s AND external_ref=%s",
                (user_id, "test_integration", external_ref_fallido),
            )
            assert (await cur.fetchone())["n"] == 0

        # El mismo PDF reintentado con un plan valido crea padre y cuotas.
        resultado = await store.upsert_transaccion_con_resultado(
            user_id=user_id, source="test_integration",
            source_ref=f"pdf:{external_ref_fallido}", external_ref=external_ref_fallido,
            occurred_on=date(2026, 7, 1), description="ATOMIC TEST",
            monto_con_signo=123.0,
            plan_cuotas={
                "installment_number": 1, "installment_count": 2,
                "amount": 123.0, "due_period": date(2026, 7, 1),
            },
        )
        async with conn.cursor() as cur:
            await cur.execute(
                "SELECT count(*) AS n FROM fincheck.transaction_installments WHERE transaction_id=%s",
                (resultado.transaction_id,),
            )
            assert (await cur.fetchone())["n"] == 2

        # Una compra de julio no puede deduplicar el mismo monto/comercio
        # consultado para junio.
        comercio = f"PERIODO TEST {uuid.uuid4()}"
        async with conn.cursor() as cur:
            await PersonalDataStore._upsert_transaccion_con_cursor(
                cur, user_id=user_id, source="gastos_bot",
                source_ref=f"test:{uuid.uuid4()}", occurred_on=date(2026, 7, 1),
                description=comercio, monto_con_signo=456.0,
            )

        assert await store.existe_gasto_por_monto_comercio(
            user_id, 456.0, comercio, periodo=date(2026, 7, 20)) is True
        assert await store.existe_gasto_por_monto_comercio(
            user_id, 456.0, comercio, periodo=date(2026, 6, 20)) is False
        assert await store.existen_gastos_por_monto_comercio(user_id, [
            {"monto": 456.0, "comercio": comercio, "occurred_on": date(2026, 7, 15)},
            {"monto": 456.0, "comercio": comercio, "occurred_on": date(2026, 6, 15)},
        ]) == [True, False]

        class _AdapterImportador:
            async def existen_en_gastos_bot(self, consumos):
                normalizados = [{
                    "monto": float(c["monto_texto"]), "comercio": c["comercio"],
                    "occurred_on": c.get("periodo"),
                } for c in consumos]
                return await store.existen_gastos_por_monto_comercio(user_id, normalizados)

        consumo_junio = [{
            "comercio": comercio, "monto_texto": "456",
            "anio": 26, "mes": 6, "dia": 20,
        }]
        # La fecha real es junio, pero el resumen es julio: debe deduplicar
        # contra occurred_on de julio.
        assert await _filtrar_ya_en_gastos_bot(
            _AdapterImportador(), consumo_junio, "jul-26") == []
    finally:
        await conn.rollback()
        await conn.close()


def test_atomicidad_plan_y_filtro_mensual_real():
    loop_factory = (
        (lambda: asyncio.SelectorEventLoop(selectors.SelectSelector()))
        if sys.platform == "win32" else None
    )
    asyncio.run(_ejercitar_atomicidad_y_periodos(), loop_factory=loop_factory)
