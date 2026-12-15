"""Resumen de gastos cargados por el bot durante las últimas dos semanas."""
from datetime import date, datetime, timedelta

from psycopg.rows import dict_row

from services.postgres_pool import AsyncConnectionPool


def calcular_resumen_semanal(filas: list[dict], hoy: date) -> dict:
    """Compara los últimos 7 días con los 7 anteriores, sin I/O."""
    hace_7 = hoy - timedelta(days=7)
    hace_14 = hoy - timedelta(days=14)
    total_actual = total_anterior = 0.0
    categorias: dict[str, float] = {}
    for fila in filas:
        creado = fila["created_at"]
        fecha = creado.date() if isinstance(creado, datetime) else creado
        monto = float(fila["amount"])
        if fecha >= hace_7:
            total_actual += monto
            categoria = fila.get("categoria") or "Sin categoría"
            categorias[categoria] = categorias.get(categoria, 0.0) + monto
        elif fecha >= hace_14:
            total_anterior += monto
    diferencia = total_actual - total_anterior
    top = sorted(categorias.items(), key=lambda item: (-item[1], item[0]))[:3]
    return {
        "total_ultimos_7_dias": total_actual,
        "total_7_dias_anteriores": total_anterior,
        "diferencia_monto": diferencia,
        "variacion_porcentual": diferencia / total_anterior * 100 if total_anterior else None,
        "top_categorias": [{"categoria": nombre, "monto": monto} for nombre, monto in top],
        "hay_datos": bool(total_actual or total_anterior),
    }


async def obtener_resumen_semanal(database_url: str, user_id: str, hoy: date | None = None) -> dict:
    """Lee sólo gastos_bot usando created_at, el contrato histórico del reporte."""
    fecha_hoy = hoy or datetime.now().date()
    pool = AsyncConnectionPool(conninfo=database_url, open=False, kwargs={"row_factory": dict_row})
    await pool.open()
    try:
        async with pool.connection() as conn, conn.cursor() as cur:
            await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
            await cur.execute(
                """SELECT t.created_at, t.amount, c.name AS categoria
                   FROM fincheck.transactions t
                   LEFT JOIN fincheck.categories c ON c.id = t.category_id
                   WHERE t.user_id = %s AND t.source = 'gastos_bot'
                     AND t.direction = 'expense' AND t.deleted_at IS NULL
                     AND t.created_at >= %s""",
                (user_id, fecha_hoy - timedelta(days=14)),
            )
            filas = await cur.fetchall()
    finally:
        await pool.close()
    return calcular_resumen_semanal(filas, fecha_hoy)
