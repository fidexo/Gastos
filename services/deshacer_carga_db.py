# services/deshacer_carga_db.py
"""Deshacer la carga completa de un movimiento aceptado (11-dic-26, pedido de
Martin): borra del todo lo que creó `aceptar_movimiento` -- el gasto personal
(con su plan de cuotas), la deuda en Compartido (gasto único o serie) y su
entrada de /deshacer -- y devuelve el movimiento a PENDIENTE para volver a
aprobarlo editando.

Todo en UNA transacción de Postgres (revisión de Codex del plan): los Stores
públicos confirman cada uno su propia transacción, así que encadenarlos podía
borrar el gasto y fallar antes de reabrir el movimiento. Acá una sola
conexión bloquea el movimiento, la transacción y el mutex de cada grupo, y
confirma todo junto o nada.

Compartido con período cerrado: el mes cerrado no se toca. Por cada gasto
activo de un período cerrado se crea una "Anulación" en el primer período
posterior al último cierre del grupo (mismo patrón que el carry de
`crear_cierre_con_carry`): la otra persona figura como pagadora y quien cargó
debe exactamente la parte que le correspondía a la otra, así el saldo neto
vuelve a como si la carga no hubiera existido. Idempotente por
`anulacion:<gasto>:<persona>`.

Las filas del ledger que quedan (cerradas) liberan su `source_ref`
(`movimiento:<id>` + sufijo), y la plantilla de una serie se archiva: si no,
volver a aceptar el movimiento chocaba con el índice único (group_id,
source_ref) y devolvía la deuda vieja en vez de crear la nueva.

Movimientos ya confirmados por el resumen PDF (mail reemplazado en Fase 5, o
transacción referenciada por una reconciliación) no se tocan: su consumo vive
en la fila del resumen y se edita desde Movimientos."""
from __future__ import annotations

from typing import Optional

from psycopg.rows import dict_row

from finance.ledger_periodos import (
    periodo_a_fecha, periodo_actual, sumar_periodo,
)
from services.postgres_pool import AsyncConnectionPool
from services.shared_ledger_db import SharedLedgerStore

# Fuentes en las que `aceptar_movimiento` guarda el gasto (ver
# webapp/backend/main.py::_source_movimiento); external_ref = id del movimiento.
FUENTES_DE_CARGA = ("gastos_bot", "mails_bna", "mails_santander", "gastos_tc")

_CERRADO = """EXISTS (
    SELECT 1 FROM fincheck.shared_period_closures c
    WHERE c.group_id=e.group_id AND c.period=e.period
      AND c.currency=e.currency AND c.reverted_at IS NULL)"""


class DeshacerCargaError(Exception):
    """Base: `codigo` estable para la UI, `args[0]` es el texto para la persona."""
    codigo = "error"


class MovimientoNoEncontrado(DeshacerCargaError):
    codigo = "no_encontrado"


class MovimientoNoCargado(DeshacerCargaError):
    codigo = "no_cargado"


class ConfirmadoPorResumen(DeshacerCargaError):
    codigo = "confirmado_por_resumen"


class CargaAmbigua(DeshacerCargaError):
    codigo = "ambiguo"


class CompartidoNoEncontrado(DeshacerCargaError):
    """El gasto dice estar compartido pero su deuda no aparece (ej. la otra
    persona ya no está en el grupo y RLS la oculta): borrar solo el gasto
    personal dejaría la deuda viva (Codex, 11-dic-26)."""
    codigo = "compartido_no_encontrado"


def periodo_destino_ajuste(periodos_cerrados: list[str], hoy: Optional[str] = None) -> str:
    """Primer período en el que se puede anotar un ajuste: el mes actual, o el
    siguiente al último cierre activo si hay cierres más adelante (Codex: un
    mes abierto ANTERIOR a otro cerrado tocaría un saldo ya trasladado)."""
    actual = hoy or periodo_actual()
    if not periodos_cerrados:
        return actual
    ultimo = max(periodos_cerrados, key=periodo_a_fecha)
    siguiente = sumar_periodo(ultimo, 1)
    return max(actual, siguiente, key=periodo_a_fecha)


def refs_ledger_de_movimiento(id_mov: str, source_ref_transaccion: Optional[str]) -> list[str]:
    """Identidades con las que la carga pudo quedar en el ledger: la que crea
    aceptar (`movimiento:<id>`) y la que usa Movimientos al editar la fila
    (`source_ref_ledger_para_transaccion`, mismo valor para `detected:<id>`)."""
    from services.shared_ledger_db import source_ref_ledger_para_transaccion
    refs = {f"movimiento:{id_mov}"}
    if source_ref_transaccion:
        refs.add(source_ref_ledger_para_transaccion(source_ref_transaccion))
    return sorted(refs)


class DeshacerCargaStore:
    def __init__(self, database_url: str):
        self._pool = AsyncConnectionPool(
            conninfo=database_url, min_size=0, max_size=2, open=False,
            kwargs={"row_factory": dict_row},
        )

    async def _ensure_open(self) -> None:
        if self._pool.closed:
            await self._pool.open()

    async def close(self) -> None:
        if not self._pool.closed:
            await self._pool.close()

    async def deshacer(self, user_id: str, id_mov: str) -> dict:
        """Devuelve {"ajustes": [{"descripcion", "periodo_original",
        "periodo_ajuste", "monto"}], "gastos_borrados": n}."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                return await self._deshacer_con_cursor(cur, user_id, str(id_mov))

    @staticmethod
    async def _deshacer_con_cursor(cur, user_id: str, id_mov: str) -> dict:
        await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))

        # 1. El movimiento, bloqueado: dos "Deshacer" a la vez se serializan
        # y el segundo ve PENDIENTE.
        await cur.execute(
            """SELECT status, reconciliation_transaction_id
               FROM fincheck.detected_movements
               WHERE user_id=%s AND external_id=%s FOR UPDATE""",
            (user_id, id_mov),
        )
        mov = await cur.fetchone()
        if not mov:
            raise MovimientoNoEncontrado("No encontré el movimiento.")
        # CARGADO_SIN_LEDGER: el gasto quedó cargado pero Compartido falló y
        # espera reintento; deshacerlo también es válido.
        if mov["status"] not in ("CARGADO", "CARGADO_SIN_LEDGER"):
            raise MovimientoNoCargado(f"Este movimiento está '{mov['status']}', no cargado.")
        if mov["reconciliation_transaction_id"]:
            raise ConfirmadoPorResumen(
                "Este consumo ya lo confirmó el resumen: editalo desde Movimientos.")

        # 2. La transacción personal activa de esta carga.
        await cur.execute(
            """SELECT id, source_ref, shared_with_user_id
               FROM fincheck.transactions
               WHERE user_id=%s AND external_ref=%s AND source = ANY(%s)
                 AND deleted_at IS NULL
               FOR UPDATE""",
            (user_id, id_mov, list(FUENTES_DE_CARGA)),
        )
        transacciones = await cur.fetchall()
        if not transacciones:
            # Mail reemplazado por el PDF (Fase 5) o gasto ya borrado a mano.
            raise ConfirmadoPorResumen(
                "No encontré el gasto de esta carga: si ya lo confirmó el resumen, editalo desde Movimientos.")
        if len(transacciones) > 1:
            raise CargaAmbigua("Encontré más de un gasto para este movimiento; avisale a Martin.")
        tx = transacciones[0]
        await cur.execute(
            """SELECT 1 FROM fincheck.detected_movements
               WHERE reconciliation_transaction_id=%s LIMIT 1""",
            (tx["id"],),
        )
        if await cur.fetchone():
            raise ConfirmadoPorResumen(
                "Este gasto ya está vinculado a un consumo del resumen: editalo desde Movimientos.")

        # 3. Compartido.
        refs = refs_ledger_de_movimiento(id_mov, tx["source_ref"])
        ajustes, borrados, encontro_ledger = await DeshacerCargaStore._deshacer_ledger(
            cur, user_id, id_mov, refs)
        if tx["shared_with_user_id"] and not encontro_ledger and mov["status"] == "CARGADO":
            raise CompartidoNoEncontrado(
                "No encontré la parte compartida de esta carga; no la deshago para no dejar la deuda colgada. Avisale a Martin.")

        # 4. Gasto personal (cuotas y vínculos en cascada).
        await cur.execute(
            "DELETE FROM fincheck.transactions WHERE user_id=%s AND id=%s",
            (user_id, tx["id"]),
        )

        # 5. Movimiento de vuelta a pendiente.
        await cur.execute(
            """UPDATE fincheck.detected_movements
               SET status='PENDIENTE', resolved_at=NULL, ledger_pending=NULL,
                   linked_concept=NULL, linked_period=NULL, updated_at=now()
               WHERE user_id=%s AND external_id=%s""",
            (user_id, id_mov),
        )

        # 6. Sus entradas de /deshacer (identidades exactas de aceptar_movimiento),
        # para que el deshacer general no intente revertir algo que ya no existe.
        await cur.execute(
            """DELETE FROM fincheck.pending_changes
               WHERE user_id=%s AND (
                   idempotency_key=%s
                   OR payload->>'_grupo'=%s
                   OR payload->>'id_mov'=%s)""",
            (user_id, f"aceptar_movimiento:{id_mov}:gasto", f"movimiento:{id_mov}", id_mov),
        )
        return {"ajustes": ajustes, "gastos_borrados": borrados}

    @staticmethod
    async def _deshacer_ledger(cur, user_id: str, id_mov: str, refs: list[str]) -> tuple[list[dict], int, bool]:
        await cur.execute(
            """SELECT group_id FROM fincheck.shared_expenses WHERE source_ref = ANY(%s)
               UNION
               SELECT group_id FROM fincheck.shared_recurrences WHERE source_ref = ANY(%s)""",
            (refs, refs),
        )
        grupos = sorted({str(f["group_id"]) for f in await cur.fetchall()})
        if not grupos:
            return [], 0, False
        for group_id in grupos:  # orden estable: sin abrazos mortales
            await SharedLedgerStore._bloquear_grupo(cur, group_id, user_id)

        await cur.execute(
            """SELECT id, archived_at FROM fincheck.shared_recurrences
               WHERE group_id = ANY(%s::uuid[]) AND source_ref = ANY(%s)
               FOR UPDATE""",
            (grupos, refs),
        )
        recurrencias = [str(f["id"]) for f in await cur.fetchall()]
        await cur.execute(
            f"""SELECT e.id, e.group_id, e.period, e.currency, e.paid_by, e.description,
                       e.source_ref, e.deleted_at, e.recurrence_id, {_CERRADO} AS cerrado
                FROM fincheck.shared_expenses e
                WHERE e.group_id = ANY(%s::uuid[])
                  AND (e.source_ref = ANY(%s) OR e.recurrence_id = ANY(%s::uuid[]))
                FOR UPDATE OF e""",
            (grupos, refs, recurrencias),
        )
        gastos = await cur.fetchall()

        abiertos = [str(g["id"]) for g in gastos if not g["cerrado"]]
        if abiertos:
            await cur.execute(
                "DELETE FROM fincheck.shared_expenses WHERE id = ANY(%s::uuid[])", (abiertos,))

        ajustes = []
        cierres_por_grupo: dict[tuple[str, str], list[str]] = {}
        for g in (g for g in gastos if g["cerrado"]):
            if g["deleted_at"] is None:
                clave = (str(g["group_id"]), g["currency"])
                if clave not in cierres_por_grupo:
                    await cur.execute(
                        """SELECT period FROM fincheck.shared_period_closures
                           WHERE group_id=%s AND currency=%s AND reverted_at IS NULL""",
                        clave,
                    )
                    cierres_por_grupo[clave] = [f["period"] for f in await cur.fetchall()]
                ajustes.extend(await DeshacerCargaStore._anular_gasto_cerrado(
                    cur, user_id, g, periodo_destino_ajuste(cierres_por_grupo[clave])))
            if g["source_ref"]:
                # Libera la identidad para que volver a aceptar cree deuda nueva.
                await cur.execute(
                    "UPDATE fincheck.shared_expenses SET source_ref=%s WHERE id=%s",
                    (f"{g['source_ref']}:deshecho:{g['id']}", g["id"]),
                )

        quedan = {str(g["recurrence_id"]) for g in gastos if g["cerrado"] and g["recurrence_id"]}
        for recurrence_id in recurrencias:
            if recurrence_id in quedan:
                await cur.execute(
                    """UPDATE fincheck.shared_recurrences
                       SET archived_at=COALESCE(archived_at, now()),
                           source_ref=source_ref || ':deshecho:' || id::text
                       WHERE id=%s""",
                    (recurrence_id,),
                )
            else:
                await cur.execute(
                    "DELETE FROM fincheck.shared_recurrences WHERE id=%s", (recurrence_id,))
        return ajustes, len(abiertos), bool(gastos or recurrencias)

    @staticmethod
    async def _anular_gasto_cerrado(cur, user_id: str, gasto: dict, periodo: str) -> list[dict]:
        await cur.execute(
            """SELECT user_id, share_amount FROM fincheck.shared_expense_participants
               WHERE expense_id=%s""",
            (gasto["id"],),
        )
        pagador = str(gasto["paid_by"])
        ajustes = []
        for p in await cur.fetchall():
            otro, parte = str(p["user_id"]), float(p["share_amount"] or 0)
            if otro == pagador or parte <= 0:
                continue
            descripcion = f"Anulación: {gasto['description']} (era de {gasto['period']}, cerrado)"
            await cur.execute(
                """INSERT INTO fincheck.shared_expenses
                   (group_id, description, category, occurred_on, amount, currency,
                    paid_by, split_mode, created_by, period, origen, source_ref)
                   VALUES (%s,%s,'Ajustes',%s,%s,%s,%s,'exact',%s,%s,'ajuste_deshacer',%s)
                   ON CONFLICT (group_id, source_ref) WHERE source_ref IS NOT NULL DO NOTHING
                   RETURNING id""",
                (gasto["group_id"], descripcion, periodo_a_fecha(periodo), parte, gasto["currency"],
                 otro, user_id, periodo, f"anulacion:{gasto['id']}:{otro}"),
            )
            fila = await cur.fetchone()
            if fila:
                await cur.executemany(
                    """INSERT INTO fincheck.shared_expense_participants
                       (expense_id, user_id, share_amount, share_percentage)
                       VALUES (%s,%s,%s,NULL)""",
                    [(fila["id"], otro, 0), (fila["id"], pagador, parte)],
                )
            ajustes.append({"descripcion": descripcion, "periodo_original": gasto["period"],
                            "periodo_ajuste": periodo, "monto": parte})
        return ajustes


__all__ = [
    "DeshacerCargaStore", "DeshacerCargaError", "MovimientoNoEncontrado",
    "MovimientoNoCargado", "ConfirmadoPorResumen", "CargaAmbigua", "CompartidoNoEncontrado",
    "periodo_destino_ajuste", "refs_ledger_de_movimiento",
]
