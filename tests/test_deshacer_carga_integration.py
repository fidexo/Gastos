"""Deshacer carga contra Postgres REAL (opt-in, nunca en la suite normal).

Prueba lo que un cursor guionado no puede: que el SQL de
services/deshacer_carga_db.py corre con RLS, triggers de auditoría y de
miembros, FKs y checks reales. Mismo patrón que
tests/test_personal_data_db_integration.py: una sola conexión, todo dentro de
una transacción con ROLLBACK explícito (nunca COMMIT), filas de prueba propias
sobre el usuario real de Martin.

    DATABASE_URL=<postgres real> FINCHECK_ALLOW_PROD_DB_TEST=I_UNDERSTAND \\
        python -m pytest tests/test_deshacer_carga_integration.py -v
"""
import asyncio
import os
import selectors
import sys
import uuid
from datetime import date

import pytest

MARTIN_USER_ID = "41bfbfa0-6f02-5c97-82b9-39c7f5a1de14"

pytestmark = pytest.mark.skipif(
    not (os.getenv("DATABASE_URL") and os.getenv("FINCHECK_ALLOW_PROD_DB_TEST") == "I_UNDERSTAND"),
    reason="Opt-in: requiere DATABASE_URL real + FINCHECK_ALLOW_PROD_DB_TEST=I_UNDERSTAND",
)


def _correr(coro_fn):
    loop_factory = (
        (lambda: asyncio.SelectorEventLoop(selectors.SelectSelector()))
        if sys.platform == "win32" else None
    )
    asyncio.run(coro_fn(), loop_factory=loop_factory)


async def _con_transaccion(cuerpo):
    import psycopg
    from psycopg.rows import dict_row
    conn = await psycopg.AsyncConnection.connect(
        os.environ["DATABASE_URL"], row_factory=dict_row, autocommit=False)
    try:
        async with conn.cursor() as cur:
            await cur.execute("SELECT fincheck.set_request_context(%s, false)", (MARTIN_USER_ID,))
            await cuerpo(cur)
    finally:
        await conn.rollback()
        await conn.close()


async def _sembrar_carga(cur, id_mov, *, compartida_con=None):
    await cur.execute(
        """INSERT INTO fincheck.detected_movements
           (user_id, external_id, source, movement_type, amount, detail, status, resolved_at)
           VALUES (%s, %s, 'test_integration', 'gasto', 1000, 'Prueba deshacer', 'CARGADO', now())""",
        (MARTIN_USER_ID, id_mov),
    )
    await cur.execute(
        """INSERT INTO fincheck.transactions
           (user_id, occurred_on, description, amount, currency, direction, source,
            source_ref, external_ref, shared_type, shared_value, shared_with_user_id)
           VALUES (%s, %s, 'Prueba deshacer', 1000, 'ARS', 'expense', 'gastos_bot',
                   %s, %s, %s, %s, %s)
           RETURNING id""",
        (MARTIN_USER_ID, date(2026, 12, 1), f"detected:{id_mov}", id_mov,
         "amount" if compartida_con else None, 500 if compartida_con else None, compartida_con),
    )
    tx_id = (await cur.fetchone())["id"]
    await cur.execute(
        """INSERT INTO fincheck.pending_changes (user_id, payload, idempotency_key)
           VALUES (%s, %s::jsonb, %s)""",
        (MARTIN_USER_ID, '{"tipo": "gasto_bot", "id_mov": "%s"}' % id_mov,
         f"aceptar_movimiento:{id_mov}:gasto"),
    )
    return tx_id


async def _estado(cur, id_mov, tx_id):
    await cur.execute(
        "SELECT status, resolved_at FROM fincheck.detected_movements WHERE user_id=%s AND external_id=%s",
        (MARTIN_USER_ID, id_mov))
    mov = await cur.fetchone()
    await cur.execute("SELECT count(*) AS n FROM fincheck.transactions WHERE id=%s", (tx_id,))
    tx = (await cur.fetchone())["n"]
    await cur.execute(
        "SELECT count(*) AS n FROM fincheck.pending_changes WHERE user_id=%s AND idempotency_key=%s",
        (MARTIN_USER_ID, f"aceptar_movimiento:{id_mov}:gasto"))
    undo = (await cur.fetchone())["n"]
    return mov, tx, undo


def test_deshacer_sin_compartir_borra_y_reabre():
    from services.deshacer_carga_db import DeshacerCargaStore

    async def cuerpo(cur):
        id_mov = f"test-deshacer-{uuid.uuid4()}"
        tx_id = await _sembrar_carga(cur, id_mov)
        resultado = await DeshacerCargaStore._deshacer_con_cursor(cur, MARTIN_USER_ID, id_mov)
        assert resultado == {"ajustes": [], "gastos_borrados": 0}
        mov, tx, undo = await _estado(cur, id_mov, tx_id)
        assert mov["status"] == "PENDIENTE" and mov["resolved_at"] is None
        assert tx == 0 and undo == 0

    _correr(lambda: _con_transaccion(cuerpo))


def test_deshacer_compartido_en_mes_cerrado_anula_en_el_mes_abierto():
    from services.deshacer_carga_db import DeshacerCargaStore

    async def cuerpo(cur):
        await cur.execute(
            """SELECT gm.group_id, otro.user_id AS otro
               FROM fincheck.group_members gm
               JOIN fincheck.group_members otro
                 ON otro.group_id=gm.group_id AND otro.user_id<>gm.user_id AND otro.status='active'
               WHERE gm.user_id=%s AND gm.status='active' LIMIT 1""",
            (MARTIN_USER_ID,))
        fila = await cur.fetchone()
        if not fila:
            pytest.skip("Martin no tiene un grupo compartido activo")
        grupo, otro = str(fila["group_id"]), str(fila["otro"])
        id_mov = f"test-deshacer-{uuid.uuid4()}"
        tx_id = await _sembrar_carga(cur, id_mov, compartida_con=otro)
        # Un período viejo y cerrado solo dentro de esta transacción.
        periodo = "ene-20"
        await cur.execute(
            """INSERT INTO fincheck.shared_expenses
               (group_id, description, category, occurred_on, amount, currency, paid_by,
                split_mode, created_by, period, origen, source_ref)
               VALUES (%s, 'Prueba deshacer', 'Hogar', %s, 1000, 'ARS', %s, 'exact', %s, %s,
                       'registros', %s) RETURNING id""",
            (grupo, date(2020, 1, 15), MARTIN_USER_ID, MARTIN_USER_ID, periodo, f"movimiento:{id_mov}"))
        gasto_id = (await cur.fetchone())["id"]
        await cur.executemany(
            """INSERT INTO fincheck.shared_expense_participants (expense_id, user_id, share_amount)
               VALUES (%s, %s, %s)""",
            [(gasto_id, MARTIN_USER_ID, 500), (gasto_id, otro, 500)])
        await cur.execute(
            """INSERT INTO fincheck.shared_period_closures
               (group_id, currency, counterpart_user_id, period, net_amount, closed_by)
               VALUES (%s, 'ARS', %s, %s, 0, %s)""",
            (grupo, otro, periodo, MARTIN_USER_ID))

        resultado = await DeshacerCargaStore._deshacer_con_cursor(cur, MARTIN_USER_ID, id_mov)

        assert len(resultado["ajustes"]) == 1
        ajuste = resultado["ajustes"][0]
        assert ajuste["periodo_original"] == periodo and ajuste["monto"] == 500
        await cur.execute(
            "SELECT deleted_at, source_ref FROM fincheck.shared_expenses WHERE id=%s", (gasto_id,))
        original = await cur.fetchone()
        assert original["deleted_at"] is None  # el mes cerrado no se toca
        assert original["source_ref"] == f"movimiento:{id_mov}:deshecho:{gasto_id}"
        await cur.execute(
            """SELECT e.paid_by, e.period, e.category, p.user_id, p.share_amount
               FROM fincheck.shared_expenses e
               JOIN fincheck.shared_expense_participants p ON p.expense_id=e.id
               WHERE e.group_id=%s AND e.source_ref=%s ORDER BY p.share_amount""",
            (grupo, f"anulacion:{gasto_id}:{otro}"))
        filas = await cur.fetchall()
        assert [str(f["user_id"]) for f in filas] == [otro, MARTIN_USER_ID]
        assert str(filas[0]["paid_by"]) == otro and filas[0]["category"] == "Ajustes"
        assert filas[0]["period"] == ajuste["periodo_ajuste"]
        mov, tx, undo = await _estado(cur, id_mov, tx_id)
        assert mov["status"] == "PENDIENTE" and tx == 0 and undo == 0

        # Reintento: el movimiento ya está pendiente, no duplica nada.
        from services.deshacer_carga_db import MovimientoNoCargado
        with pytest.raises(MovimientoNoCargado):
            await DeshacerCargaStore._deshacer_con_cursor(cur, MARTIN_USER_ID, id_mov)

    _correr(lambda: _con_transaccion(cuerpo))
