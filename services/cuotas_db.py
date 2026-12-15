"""Lectura productiva de CUOTAS desde Postgres.

Conserva el contrato que armaba ``DashboardService._leer_cuotas_web``. Las compras viven en ``transactions`` y
sus mensualidades en ``transaction_installments``. ``card_aliases`` sólo
resuelve grafías al escribir; al leer se usa la tarjeta ya asociada al padre.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Any

from psycopg.rows import dict_row
from services.personal_data_db import etiqueta_tarjeta_sql
from services.postgres_pool import AsyncConnectionPool

from finance.utils import MESES, parse_fecha


def _mes_num(fecha: date) -> int:
    return fecha.year * 12 + fecha.month - 1


def _etiqueta_mes(fecha: date) -> str:
    return f"{MESES[fecha.month - 1]}-{str(fecha.year)[2:]}"


def _mes_siguiente(fecha: date) -> date:
    return date(fecha.year + 1, 1, 1) if fecha.month == 12 else date(fecha.year, fecha.month + 1, 1)


def _armar_cuotas(filas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Agrupa installments por compra y devuelve el shape del frontend.

    ``Monto`` en la hoja es una sola mensualidad por compra. En Postgres la
    fuente más fiel es el promedio de sus installments: conserva el total aun
    cuando el banco reparte centavos de redondeo entre meses. El reader de
    Sheets redondea ese campo antes de entregarlo, por eso acá también.
    Toda normalización de meses pasa por ``finance.utils.parse_fecha``.
    """
    por_transaccion: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for fila in filas:
        por_transaccion[str(fila["transaction_id"])].append(fila)

    cuotas = []
    for installments in por_transaccion.values():
        fechas = [parse_fecha(fila.get("due_period")) for fila in installments]
        fechas_validas = [fecha for fecha in fechas if fecha is not None]
        if not fechas_validas:
            continue
        primera = installments[0]
        monto = round(sum(float(fila["amount"]) for fila in installments) / len(installments))
        if not monto:
            continue
        cuotas.append({
            "n": str(primera["description"]),
            "t": str(primera.get("etiqueta") or "?"),
            "m": monto,
            "fin": _mes_num(max(fechas_validas)),
            "ini": _mes_num(min(fechas_validas)),
        })
    return sorted(cuotas, key=lambda cuota: (cuota["ini"], cuota["fin"], cuota["n"], cuota["t"]))


def _armar_eje_meses(filas: list[dict[str, Any]]) -> list[str]:
    fechas = [parse_fecha(fila.get("due_period")) for fila in filas]
    fechas_validas = [fecha.replace(day=1) for fecha in fechas if fecha is not None]
    if not fechas_validas:
        return []
    actual, ultima = min(fechas_validas), max(fechas_validas)
    meses = []
    while actual <= ultima:
        meses.append(_etiqueta_mes(actual))
        actual = _mes_siguiente(actual)
    return meses


def _armar_vencimientos(filas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    vencimientos = []
    for fila in filas:
        fecha = parse_fecha(fila.get("due_date"))
        vencimientos.append({
            "tarjeta": str(fila.get("etiqueta") or ""),
            "fecha": fecha.isoformat() if fecha else "",
            "monto": round(float(fila.get("total_ars") or 0)),
            "desc": str(fila.get("statement_ref") or ""),
        })
    return vencimientos


class CuotasStore:
    def __init__(self, database_url: str):
        self._pool = AsyncConnectionPool(
            conninfo=database_url, min_size=0, max_size=5, open=False,
            kwargs={"row_factory": dict_row},
        )

    async def _ensure_open(self) -> None:
        if self._pool.closed:
            await self._pool.open()

    async def close(self) -> None:
        if not self._pool.closed:
            await self._pool.close()

    async def leer_cuotas(self, user_id: str) -> dict[str, Any]:
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    f"""SELECT i.transaction_id, i.amount, i.due_period,
                              t.description, c.network, {etiqueta_tarjeta_sql('c')} AS etiqueta
                       FROM fincheck.transaction_installments i
                       JOIN fincheck.transactions t
                         ON t.id = i.transaction_id AND t.user_id = i.user_id
                       LEFT JOIN fincheck.cards c
                         ON c.id = t.card_id AND c.user_id = t.user_id
                       WHERE i.user_id = %s
                         AND t.currency = 'ARS'
                         AND t.deleted_at IS NULL
                       ORDER BY i.due_period, i.transaction_id, i.installment_number""",
                    (user_id,),
                )
                filas_cuotas = await cur.fetchall()
                await cur.execute(
                    f"""SELECT c.network, {etiqueta_tarjeta_sql('c')} AS etiqueta,
                              s.due_date, s.total_ars, s.statement_ref
                       FROM fincheck.card_statements s
                       JOIN fincheck.cards c
                         ON c.id = s.card_id AND c.user_id = s.user_id
                       WHERE s.user_id = %s AND s.due_date IS NOT NULL
                       ORDER BY s.due_date, c.network""",
                    (user_id,),
                )
                filas_vencimientos = await cur.fetchall()

        meses = _armar_eje_meses(filas_cuotas)
        return {
            "meses": meses,
            "mesnum": {mes: _mes_num(parse_fecha(mes)) for mes in meses},
            "cuotas": _armar_cuotas(filas_cuotas),
            "kpis": {mes: {} for mes in meses},
            "series": {},
            "promedios": {},
            "vencs": _armar_vencimientos(filas_vencimientos),
        }

    async def listar_cuotas_para_aviso(self, user_id: str) -> list[dict[str, Any]]:
        """Shape mínimo legado del aviso mensual, obtenido sólo de Postgres."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT t.description AS nombre,
                              round(avg(i.amount)) AS monto,
                              min(i.due_period) AS inicio,
                              max(i.due_period) AS mes_fin
                       FROM fincheck.transaction_installments i
                       JOIN fincheck.transactions t
                         ON t.id = i.transaction_id AND t.user_id = i.user_id
                       WHERE i.user_id = %s
                         AND t.currency = 'ARS'
                         AND t.deleted_at IS NULL
                       GROUP BY i.transaction_id, t.description
                       ORDER BY max(i.due_period), lower(t.description)""",
                    (user_id,),
                )
                epoch = date(1899, 12, 30)
                salida = []
                for fila in await cur.fetchall():
                    mes_fin = parse_fecha(fila.get("mes_fin"))
                    if mes_fin:
                        salida.append({
                            "nombre": str(fila["nombre"]),
                            "monto": float(fila["monto"] or 0),
                            "inicio": (parse_fecha(fila["inicio"]) - epoch).days,
                            "mes_fin": (mes_fin - epoch).days,
                        })
                return salida
