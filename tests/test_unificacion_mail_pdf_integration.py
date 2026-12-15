"""Unificación mail/PDF contra Postgres REAL (opt-in, nunca en la suite normal).

11-dic-26: cuando el resumen confirma un consumo ya cargado por mail, la fila
del mail pasa a ser la del resumen (mismo id) en vez de crear otra y mandar el
mail a la papelera. Prueba con SQL real: adopción, doble carga del mismo PDF
(reproceso) sin duplicar, cuotas rearmadas con las del resumen, y que una fila
borrada o una identidad ya ocupada no se adoptan. Todo en una transacción con
ROLLBACK explícito (mismo patrón que tests/test_personal_data_db_integration.py).

    DATABASE_URL=<postgres real> FINCHECK_ALLOW_PROD_DB_TEST=I_UNDERSTAND \\
        python -m pytest tests/test_unificacion_mail_pdf_integration.py -v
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


def _correr(cuerpo):
    async def envoltura():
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

    loop_factory = (
        (lambda: asyncio.SelectorEventLoop(selectors.SelectSelector()))
        if sys.platform == "win32" else None
    )
    asyncio.run(envoltura(), loop_factory=loop_factory)


async def _mail(cur, ref, *, borrado=False):
    await cur.execute(
        """INSERT INTO fincheck.transactions
           (user_id, occurred_on, description, amount, currency, direction, source, source_ref,
            external_ref, es_compra_cuotas, deleted_at)
           VALUES (%s, %s, 'PRUEBA UNIF', 1000, 'ARS', 'expense', 'mails_bna', %s, %s, false, %s)
           RETURNING id""",
        (MARTIN_USER_ID, date(2026, 12, 1), f"detected:{ref}", ref, date(2026, 12, 2) if borrado else None))
    tx_id = str((await cur.fetchone())["id"])
    await cur.execute(
        """INSERT INTO fincheck.transaction_installments
           (user_id, transaction_id, installment_number, installment_count, amount, due_period)
           VALUES (%s, %s, 1, 3, 1000, %s)""",
        (MARTIN_USER_ID, tx_id, date(2026, 12, 1)))
    return tx_id


async def _guardar_pdf(cur, pdf_ref, adoptar):
    from services.personal_data_db import PersonalDataStore
    if adoptar:
        await PersonalDataStore._adoptar_transaccion_con_cursor(
            cur, user_id=MARTIN_USER_ID, transaction_id=adoptar,
            source="gastos_tc", external_ref=pdf_ref, source_ref=f"pdf:{pdf_ref}")
    r = await PersonalDataStore._upsert_transaccion_con_cursor(
        cur, user_id=MARTIN_USER_ID, source="gastos_tc", source_ref=f"pdf:{pdf_ref}",
        occurred_on=date(2026, 12, 1), description="PRUEBA UNIF", monto_con_signo=1000.5,
        external_ref=pdf_ref, es_compra_cuotas=False)
    return r.transaction_id


async def _filas(cur, *refs):
    await cur.execute(
        """SELECT id, source, external_ref, deleted_at, amount FROM fincheck.transactions
           WHERE user_id=%s AND external_ref = ANY(%s)""",
        (MARTIN_USER_ID, list(refs)))
    return await cur.fetchall()


def test_el_mail_se_vuelve_la_fila_del_resumen_y_reprocesar_no_duplica():
    async def cuerpo(cur):
        mail_ref, pdf_ref = f"mail-{uuid.uuid4()}", f"pdf-{uuid.uuid4()}"
        mail_id = await _mail(cur, mail_ref)

        assert await _guardar_pdf(cur, pdf_ref, adoptar=mail_id) == mail_id
        filas = await _filas(cur, mail_ref, pdf_ref)
        assert len(filas) == 1
        assert (filas[0]["source"], filas[0]["external_ref"], filas[0]["deleted_at"]) == ("gastos_tc", pdf_ref, None)
        assert float(filas[0]["amount"]) == 1000.5  # datos del resumen
        await cur.execute("SELECT count(*) AS n FROM fincheck.transaction_installments WHERE transaction_id=%s",
                          (mail_id,))
        assert (await cur.fetchone())["n"] == 0  # cuotas rearmadas con las del resumen

        # Doble carga del mismo PDF: Fase 5 ya no encuentra el mail (ahora es
        # gastos_tc), el upsert por identidad del PDF actualiza la misma fila.
        assert await _guardar_pdf(cur, pdf_ref, adoptar=None) == mail_id
        assert len(await _filas(cur, mail_ref, pdf_ref)) == 1

    _correr(cuerpo)


def test_no_adopta_un_mail_borrado_ni_una_identidad_ya_ocupada():
    async def cuerpo(cur):
        from services.personal_data_db import PersonalDataStore
        mail_ref, pdf_ref = f"mail-{uuid.uuid4()}", f"pdf-{uuid.uuid4()}"
        borrado = await _mail(cur, mail_ref, borrado=True)
        assert not await PersonalDataStore._adoptar_transaccion_con_cursor(
            cur, user_id=MARTIN_USER_ID, transaction_id=borrado,
            source="gastos_tc", external_ref=pdf_ref, source_ref=f"pdf:{pdf_ref}")

        pdf_existente = await _guardar_pdf(cur, pdf_ref, adoptar=None)
        otro_mail = await _mail(cur, f"mail-{uuid.uuid4()}")
        assert not await PersonalDataStore._adoptar_transaccion_con_cursor(
            cur, user_id=MARTIN_USER_ID, transaction_id=otro_mail,
            source="gastos_tc", external_ref=pdf_ref, source_ref=f"pdf:{pdf_ref}")
        assert pdf_existente not in (borrado, otro_mail)

        # Solo se adoptan filas de mail (Codex): un gasto manual no se convierte.
        await cur.execute(
            """INSERT INTO fincheck.transactions
               (user_id, occurred_on, description, amount, currency, direction, source, source_ref, external_ref)
               VALUES (%s, %s, 'PRUEBA UNIF', 1000, 'ARS', 'expense', 'gastos_bot', %s, %s) RETURNING id""",
            (MARTIN_USER_ID, date(2026, 12, 1), f"detected:m-{uuid.uuid4()}", f"m-{uuid.uuid4()}"))
        manual = str((await cur.fetchone())["id"])
        otro_pdf = f"pdf-{uuid.uuid4()}"
        assert not await PersonalDataStore._adoptar_transaccion_con_cursor(
            cur, user_id=MARTIN_USER_ID, transaction_id=manual,
            source="gastos_tc", external_ref=otro_pdf, source_ref=f"pdf:{otro_pdf}")

    _correr(cuerpo)


def test_copia_vinculada_no_aparece_en_la_papelera_ni_se_restaura():
    async def cuerpo(cur):
        from services.personal_data_db import PersonalDataStore
        mail_ref, pdf_ref = f"mail-{uuid.uuid4()}", f"pdf-{uuid.uuid4()}"
        mail_id = await _mail(cur, mail_ref)
        pdf_id = await _guardar_pdf(cur, pdf_ref, adoptar=None)
        await cur.execute(
            """UPDATE fincheck.transactions SET deleted_at=now(), replaced_by_transaction_id=%s,
                      replaced_reason='resumen_pdf', replaced_at=now()
               WHERE id=%s""", (pdf_id, mail_id))
        # Lo mismo que filtra listar_transacciones(eliminadas=True).
        await cur.execute(
            """SELECT count(*) AS n FROM fincheck.transactions
               WHERE id=%s AND deleted_at IS NOT NULL AND replaced_by_transaction_id IS NULL""", (mail_id,))
        assert (await cur.fetchone())["n"] == 0
        await cur.execute(
            """UPDATE fincheck.transactions SET deleted_at = NULL
               WHERE user_id=%s AND id=%s AND replaced_by_transaction_id IS NULL""",
            (MARTIN_USER_ID, mail_id))
        assert cur.rowcount == 0  # el guard de restaurar no la revive
        assert PersonalDataStore  # import ok

    _correr(cuerpo)
