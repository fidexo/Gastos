"""Cálculo de RESUMEN_PROYECTADO contra Postgres -- Bloque 2 de la
migración completa (ver artifact "Ruta a Postgres", 18-ago-26, y
Skills/fincheck-supabase-migration/SKILL.md). Combina consumos ya
detectados por mail del BNA (antes de que llegue el resumen oficial en
PDF) + cuotas fijas ya conocidas, para adelantar cuánto va a totalizar
el próximo resumen de cada tarjeta.

A diferencia de PROYECCIÓN (services/proyeccion_db.py), acá NO hay
inflación ni cadena de meses -- es agregación directa de datos ya
reales, tanto para el mes actual como para meses futuros (una cuota ya
comprometida es un monto fijo conocido, no una estimación). Fórmula real
leída de la hoja (`RESUMEN_PROYECTADO!A1:D10`, FORMULA) antes de escribir
código:
- "Consumos (mails)": SUMPRODUCT de MAILS_BNA filtrando por tipo de
  tarjeta (columna B) y Mes Imputado (columna G) == mes -- en Postgres,
  `SUM(transactions.amount)` con `source='mails_bna'`, agrupado por
  `card_id` (ver el bug de card_id no capturado, cerrado el 21-ago-26 en
  services/personal_data_mirror.py, y el backfill histórico en
  scripts/backfill_mails_bna.py -- esta tabla estaba en 0 filas hasta ese
  backfill).
- "Cuotas (CUOTAS)": lookup directo a la fila TOTAL de CUOTAS por
  tarjeta y mes -- MISMA fuente que `ProyeccionStore._cuota_por_red`
  (services/proyeccion_db.py) y que `saldo_estructural`
  (services/resumen_db.py), acá agrupada por card_id en vez de combinada.
- "Total proyectado" = consumos + cuotas.

Agrupado por tarjeta REAL (card_id), no por red fija (2-sep-26, pedido
de Martin): antes asumía "una Visa y una Mastercard, siempre de Martin"
(_REDES = {"VISA": "visa", "MC": "mastercard"}) -- no servía para Dani
(Visa+Amex de Santander) ni distinguía dos tarjetas de la misma red. La
etiqueta mostrada usa el mismo criterio que Cuotas/Vencimientos/Registros
(ver `personal_data_db.etiqueta_tarjeta_sql`): nickname personalizado si
lo tiene, si no issuer+network. Generaliza a cualquier usuario -- ya no
hace falta el chequeo "solo Martin".

Ya es la fuente real (`/proyectado` del bot y `/api/proyectado` de la
webapp, ambos migrados el 2/3-sep-26 -- `SheetsService.leer_resumen_
proyectado`, el motor de fórmulas viejo, quedó sin ningún caller en
producción) -- este módulo es de solo lectura, nunca escribe nada.

**Verificado exacto contra Sheets real (21-ago-26, ago/sep/oct-26)**:
consumos por mail coinciden al peso en los 3 meses y las 2 tarjetas.
Cuotas quedan con el mismo residuo ya documentado en resumen_db.py/
proyeccion_db.py (~$13.111 en VISA, MC casi exacto) -- no es un gap
nuevo de este módulo.

**Anomalía de datos preexistente en el Sheet, NO corregida a propósito**:
una fila de MAILS_BNA (fila 81, "EMOVA SUBTE" $1.621, detectada en
jul-26) tiene "Mes Imputado" = 01/08/**2025** -- un año antes de cuando
se detectó el mail. Es un error de tipeo real en el Sheet (confirmado
leyendo la fila cruda), no un bug de este backfill ni del mirror --
queda afuera de cualquier mes real que se calcule acá (no cae en
ago/sep/oct-26), reflejado tal cual en Postgres.
"""
from __future__ import annotations

from datetime import date
from typing import Any

from psycopg.rows import dict_row
from services.personal_data_db import etiqueta_tarjeta_sql
from services.postgres_pool import AsyncConnectionPool


def _mes_siguiente(d: date) -> date:
    return date(d.year + 1, 1, 1) if d.month == 12 else date(d.year, d.month + 1, 1)


class ResumenProyectadoStore:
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

    async def _consumos_por_tarjeta(self, cur, user_id: str, meses: list[date]) -> dict[date, dict[str, dict]]:
        """Rango de mes, NO igualdad exacta: a diferencia de GASTOS BOT/TC
        (occurred_on siempre día 1), "Mes Imputado" de MAILS_BNA es la
        fecha real de cierre/vencimiento de la tarjeta (confirmado real,
        21-ago-26: 66 de 108 filas backfilleadas caen en 26/08, no
        01/08) -- mismo criterio de rango que usaba el
        cálculo (retirado) de reintegros sobre `shared_settlements`."""
        # LEFT JOIN (14-sep-26, auditoría cruzada): un INNER JOIN acá
        # descartaba en silencio consumos ya aceptados sin card_id resuelto
        # todavía -- la plata desaparecía del total en vez de mostrarse.
        # Bucket "Sin identificar" (card_id NULL) en vez de perderla.
        # Todos los meses en UNA consulta, agrupada por mes (auditoría perf
        # 19-28 nov-26: antes era una por mes y por tipo, 6 viajes en serie).
        await cur.execute(
            f"""SELECT date_trunc('month', t.occurred_on)::date AS mes,
                       t.card_id AS card_id,
                       COALESCE({etiqueta_tarjeta_sql('cd')}, 'Sin identificar') AS etiqueta,
                       COALESCE(SUM(t.amount), 0) AS total
               FROM fincheck.transactions t
               LEFT JOIN fincheck.cards cd ON cd.id = t.card_id
               WHERE t.user_id = %s AND t.source = 'mails_bna'
                 AND t.occurred_on >= %s AND t.occurred_on < %s
                 AND t.currency = 'ARS' AND t.deleted_at IS NULL
               GROUP BY 1, t.card_id, cd.nickname, cd.issuer, cd.network""",
            (user_id, meses[0], _mes_siguiente(meses[-1])),
        )
        salida: dict[date, dict[str, dict]] = {m: {} for m in meses}
        for r in await cur.fetchall():
            salida.setdefault(r["mes"], {})[r["card_id"]] = {"etiqueta": r["etiqueta"], "total": float(r["total"])}
        return salida

    async def _cuotas_por_tarjeta(self, cur, user_id: str, meses: list[date]) -> dict[date, dict[str, dict]]:
        await cur.execute(
            f"""SELECT i.due_period AS mes,
                       t.card_id AS card_id,
                       COALESCE({etiqueta_tarjeta_sql('cd')}, 'Sin identificar') AS etiqueta,
                       COALESCE(SUM(i.amount), 0) AS total
               FROM fincheck.transaction_installments i
               JOIN fincheck.transactions t ON t.id = i.transaction_id AND t.user_id = i.user_id
               LEFT JOIN fincheck.cards cd ON cd.id = t.card_id
               WHERE i.user_id = %s AND i.due_period = ANY(%s)
                 AND t.currency = 'ARS' AND t.deleted_at IS NULL
               GROUP BY i.due_period, t.card_id, cd.nickname, cd.issuer, cd.network""",
            (user_id, meses),
        )
        salida: dict[date, dict[str, dict]] = {m: {} for m in meses}
        for r in await cur.fetchall():
            salida.setdefault(r["mes"], {})[r["card_id"]] = {"etiqueta": r["etiqueta"], "total": float(r["total"])}
        return salida

    async def calcular_resumen_proyectado(
        self, user_id: str, occurred_on: date, meses_futuros: int = 2,
    ) -> list[dict[str, Any]]:
        meses = [occurred_on]
        for _ in range(meses_futuros):
            meses.append(_mes_siguiente(meses[-1]))

        await self._ensure_open()
        resultado = []
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                consumos_por_mes = await self._consumos_por_tarjeta(cur, user_id, meses)
                cuotas_por_mes = await self._cuotas_por_tarjeta(cur, user_id, meses)
                for mes in meses:
                    consumos = consumos_por_mes.get(mes, {})
                    cuotas = cuotas_por_mes.get(mes, {})
                    tarjetas = []
                    for card_id in set(consumos) | set(cuotas):
                        c = consumos.get(card_id, {}).get("total", 0.0)
                        q = cuotas.get(card_id, {}).get("total", 0.0)
                        etiqueta = (consumos.get(card_id) or cuotas.get(card_id))["etiqueta"]
                        tarjetas.append({
                            "card_id": card_id, "etiqueta": etiqueta,
                            "consumos": c, "cuotas": q, "total": c + q,
                        })
                    tarjetas.sort(key=lambda t: t["etiqueta"])
                    resultado.append({
                        "mes": mes.isoformat(),
                        "total": sum(t["total"] for t in tarjetas),
                        "tarjetas": tarjetas,
                    })
        return resultado
