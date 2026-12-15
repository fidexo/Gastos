"""Cálculo de CATEGORÍAS contra Postgres -- Bloque 2 de la migración
completa (ver artifact "Ruta a Postgres", 18-ago-26, y Skills/
fincheck-supabase-migration/SKILL.md). Segunda tajada verificable
después de RESUMEN (ver services/resumen_db.py) -- más simple: match
EXACTO de categoría (no wildcard) contra GASTOS TC/GASTOS BOT, leído
fórmula por fórmula del Sheet real de Martín antes de escribir código
(`SUMPRODUCT(('GASTOS TC'!F=$A3)*('GASTOS TC'!A=C$2)*E) +
SUMIFS('GASTOS BOT'!E; F=$A3; A=C$2)`).

Gap ya documentado en resumen_db.py que sigue aplicando acá:
- naming `source` con/sin prefijo `sheets_` (backfill histórico vs.
  espejo en vivo de Bloque 1) -- se unen ambos naming siempre.

**Gap de GASTOS BOT (imputación de mes vs. timestamp real) -- RESUELTO
el 18-ago-26.** Ver services/resumen_db.py y
scripts/fix_gastos_bot_mes_imputado.py -- ahora GASTOS BOT y GASTOS TC
comparten el mismo criterio (occurred_on = día 1 del mes de imputación).

**Gap de compras en cuotas (`source='sheets_cuotas_compra'`) -- intento
de arreglo REVERTIDO el 18-ago-26 por sobre-contar, hipótesis
DESCARTADA (auditoría 7-sep-26).** La sospecha de esa vez (que el
backfill dejaba algunas compras con AMBAS representaciones -- fila
normal + `sheets_cuotas_compra`+installments -- y sumar las dos
contaba dos veces) era razonable pero no era la causa real. La causa
real de "Club" subestimado (74.699 vs 80.500) se encontró 4 días
después: 56 de 1096 filas de GASTOS TC (todas VISA) nunca se migraron
al backfill histórico -- ver `services/resumen_db.py:81-99` para la
reconstrucción completa y `scripts/backfill_gastos_tc_faltantes.py`,
que las insertó (22-ago-26, "Club" da exacto $80.499). Esta función
(`calcular_categorias`) solo suma `_SOURCES_GASTOS` (nunca
`sheets_cuotas_compra`), así que las filas backfilleadas el 22-ago ya
quedan incluidas acá -- no hay evidencia de que el gap siga vigente.

**Compras en cuotas: cada mes suma la cuota que vence (10-dic-26,
decisión de Martin).** Desde el resumen en PDF, una compra con plan
(`transaction_installments`) quedaba como UNA fila por el valor de una
cuota, solo en el primer mes; los meses siguientes no sumaban (~$300-580k
por mes fuera de las categorías). Ahora, en un mes SIN filas de la época
Sheets, la fila de una compra con plan no suma y en su lugar suma la cuota
que vence ese mes (de cualquier plan, incluido `sheets_cuotas_compra`), en
la categoría de la compra. Los meses que tienen filas `sheets_gastos_tc`
siguen como antes: Sheets ya traía una fila por cuota cada mes y sumar
también los planes contaba dos veces (el intento revertido de arriba). El
corte sale de los datos de cada usuario, no de una fecha fija.

La fila "prom." (promedio histórico de meses anteriores) NO se porta
todavía -- no se confirmó que algo la lea aparte del propio Sheet
(PROYECCIÓN usa XLOOKUP directo a la columna del mes actual, no a
"prom."), así que queda fuera de alcance hasta confirmar que hace
falta.

Ya es la fuente real (`/api/dashboard/categorias`; el `/categorias` del bot
se borró el 20-oct-26) --
este módulo es de solo lectura, nunca escribe nada.
"""
from __future__ import annotations

from datetime import date

from psycopg.rows import dict_row
from services.postgres_pool import AsyncConnectionPool

_SOURCES_GASTOS = ("gastos_tc", "sheets_gastos_tc", "gastos_bot", "sheets_gastos_bot")
# Planes de cuotas que aportan su cuota mensual (ver docstring del módulo).
_SOURCES_PLANES = _SOURCES_GASTOS + ("sheets_cuotas_compra",)


class CategoriasStore:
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

    async def calcular_categorias(self, user_id: str, occurred_on: date) -> dict[str, float]:
        """Devuelve {nombre_categoria: monto} para TODAS las categorías del
        usuario (base + propias) en el mes de `occurred_on` -- suma
        GASTOS TC y GASTOS BOT juntas, mismo criterio de columnas para
        las dos (occurred_on = día 1 del mes de imputación)."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """WITH epoca_sheets AS (
                         SELECT EXISTS (
                           SELECT 1 FROM fincheck.transactions
                           WHERE user_id = %(u)s AND occurred_on = %(m)s
                             AND source = 'sheets_gastos_tc' AND deleted_at IS NULL
                         ) AS si
                       ),
                       montos AS (
                         SELECT t.category_id,
                                CASE WHEN t.direction = 'income' THEN -t.amount
                                     WHEN t.direction = 'expense' THEN t.amount
                                     ELSE 0 END AS monto
                         FROM fincheck.transactions t
                         WHERE t.user_id = %(u)s AND t.source = ANY(%(fuentes)s)
                           AND t.occurred_on = %(m)s AND t.deleted_at IS NULL
                           AND ((SELECT si FROM epoca_sheets) OR NOT EXISTS (
                             SELECT 1 FROM fincheck.transaction_installments i
                             WHERE i.transaction_id = t.id AND i.user_id = t.user_id))
                         UNION ALL
                         SELECT t.category_id,
                                CASE WHEN t.direction = 'income' THEN -i.amount
                                     WHEN t.direction = 'expense' THEN i.amount
                                     ELSE 0 END
                         FROM fincheck.transaction_installments i
                         JOIN fincheck.transactions t
                           ON t.id = i.transaction_id AND t.user_id = i.user_id
                         WHERE NOT (SELECT si FROM epoca_sheets)
                           AND i.user_id = %(u)s AND i.due_period = %(m)s
                           AND t.source = ANY(%(planes)s) AND t.deleted_at IS NULL
                       )
                       SELECT c.name AS categoria, COALESCE(SUM(m.monto), 0) AS total
                       FROM fincheck.categories c
                       LEFT JOIN montos m ON m.category_id = c.id
                       WHERE c.user_id = %(u)s OR c.user_id IS NULL
                       GROUP BY c.name""",
                    {"u": user_id, "m": occurred_on, "fuentes": list(_SOURCES_GASTOS),
                     "planes": list(_SOURCES_PLANES)},
                )
                filas = await cur.fetchall()

        return {r["categoria"]: float(r["total"]) for r in filas}
