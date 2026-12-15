"""RESUMEN genérico contra Postgres para todos los usuarios desde ago-26.

Contrato vigente desde el 5-sep-26: brutos desde card statements, adicionales
por identidad de card signatures e ingresos/fijos por buckets configurables.
Desde el 28-oct-26 (pedido de Martin) los gastos compartidos no afectan el
saldo de Mis Finanzas: los pagos de `shared_settlements` (recibidos o
hechos) ya no entran en ingresos. No contiene bifurcaciones
por UUID. Los párrafos siguientes documentan la migración histórica que llevó
a las fuentes actuales; no describen una receta personal vigente.

Cálculo de RESUMEN contra Postgres -- Bloque 2 de la migración completa
(ver artifact "Ruta a Postgres", 18-ago-26, y Skills/
fincheck-supabase-migration/SKILL.md). A diferencia de todos los bloques
anteriores (reflejar filas que ya existen), esto REEMPLAZA fórmulas
nativas de Sheets por cálculo real -- las fórmulas exactas se leyeron del
Sheet real de Martín (RESUMEN!A1:D60, value_render_option=FORMULA) antes
de escribir una sola línea de este archivo, fila por fila, no se
adivinó ninguna.

Ya es la fuente real (`/api/resumen`, `webapp/backend/main.py`) desde el
corte del 20-ago-26 -- este módulo es de solo lectura, nunca escribe nada.

Gotcha real de naming (encontrado antes de escribir la primera query):
el backfill histórico (previo a esta sesión) escribió `source` con
prefijo `sheets_` ("sheets_gastos_tc", "sheets_gastos_bot") -- el espejo
en vivo de Bloque 1 (esta sesión) escribe SIN el prefijo ("gastos_tc",
"gastos_bot"). Toda query acá tiene que unir ambos naming o el resultado
queda incompleto para cualquier fila cargada antes de hoy.

Filas portadas desde el ledger compartido (Tanda 2A, 21-ago-26):
- "Reintegro Dani" / "Reintegro Bea": se sumaban desde
  shared_settlements como ingreso. RETIRADO el 28-oct-26 (pedido de
  Martin): los gastos compartidos no afectan el saldo de Mis Finanzas.
- "Saldo estructural (saldo + cuotas pend.)": la fórmula real es SALDO
  del mes + CUOTAS!87 del mismo mes. CUOTAS!87 suma las cuotas mensuales
  activas de VISA/MC/MP; el backfill ya guardó esos valores calculados en
  fincheck.transaction_installments.amount por due_period. Se excluyen
  padres borrados y monedas distintas de ARS.
  **Gap residual RESUELTO (22-ago-26).** Causa real, distinta de lo que
  se sospechaba: en CUOTAS hay 3 compras "PAGO TIC /3" en VISA (mismo
  monto, misma cantidad de cuotas), DOS con el plan de cuotas
  exactamente igual (mismos meses, mismo importe) pero con `nro_op`
  distinto (columna B de CUOTAS, el número de operación real del
  resumen del banco -- hasta ahora ignorado por el migrador). El hash de
  `source_ref` de `migrar_cuotas.py::armar_batch` no incluía `nro_op`,
  así que esas 2 compras hasheaban igual -- el dedup (pensado para una
  fila repetida por error en la hoja) descartaba una de las dos compras
  reales. `scripts/backfill_cuotas_nro_op.py` migró los `source_ref` al
  hash nuevo (con `nro_op`) y backfilleó la compra faltante. Verificado
  exacto: ago-26 pasó de $1.006.384 a $1.019.717 contra el real
  $1.019.719,26 (redondeo bancario, ~$2 -- mismo patrón ya conocido de
  MEGATONE $12.345,01 vs $12.345,00 en installments).
- **`fincheck.manual_charges`** aporta los conceptos manuales configurados
  (incluidos Sueldo/Depto/Expensas/Garage/Otros ingresos).
- Indicadores BCRA (dólar oficial/blue/MEP, inflación mensual) -- RESUELTO
  el 21-ago-26. En Sheets no son fórmulas, los escribe
  services/scheduler.py::sync_bcra_job (cron diario 08:00) directo como
  valores. Espejados a `fincheck.economic_indicators` (tabla GLOBAL, sin
  user_id -- es un dato de mercado, no de una persona) cada vez que Sheets
  escribe un valor genuinamente nuevo. Un mes sin dato todavía da `None`,
  no 0 (ver `_leer_indicadores_bcra`). Backfill histórico corrido por
  Claude vía MCP (ver `scripts/backfill_indicadores_bcra.py`).
- "Gastos manuales (bot)" (fila 35): RESUELTO el 18-ago-26. El "mes" de
  imputación de GASTOS BOT (columna A) no coincidía con `occurred_on`
  para las filas del backfill histórico (que usó el timestamp real, no
  la imputación) -- corregido re-leyendo Sheets y actualizando
  `occurred_on` fila por fila (`scripts/fix_gastos_bot_mes_imputado.py`,
  matcheo exacto por `source_ref`, sin ambigüedad). Ver
  `_sumar_gastos_bot_total`.

Verificado en vivo contra ago-26 real (MCP, 18-ago-26): Papá(MC)=69.000,
Bea(Visa)=31.222 exactos. De las 5 filas FIJOS TC referencia por
categoría, "Club" daba 5.800 por debajo del real (74.699 vs 80.500).

**Intento de arreglo temprano, REVERTIDO el mismo día por sobre-contar**:
sumar TODAS las cuotas de `transaction_installments` que vencen ese mes
parecía la solución obvia -- pero al probarlo contra el total real de
"Club" completo, dio 107.165 contra el real 80.500 (27.665 de más). La
hipótesis de esa vez ("algunas compras en cuotas quedaron SOLO como
`sheets_cuotas_compra`, otras con AMBAS representaciones -- directo Y
cuotas -- y sumar las dos las cuenta dos veces") era razonable pero
INCORRECTA: la función real (`_sumar_gastos_tc_categoria`, arriba) solo
suma `sheets_gastos_tc`/`gastos_tc` directo, nunca cuenta cuotas dos
veces.

**"Club" RESUELTO de verdad (22-ago-26)**: la causa real era mucho más
simple -- 56 de 1096 filas de GASTOS TC (todas VISA, incluida "PAGOTIC *
CASLA /6") nunca se migraron a Postgres en el backfill histórico de
`migrar_gastos_tc.py`, confirmado por diff exacto de `source_ref` contra
el sheet real (no por muestreo). `scripts/backfill_gastos_tc_faltantes.py`
las insertó -- 1096/1096, "Club" da exacto $80.499. Este bug era
completamente independiente del gap de `saldo_estructural`/VISA de
arriba (ese vive en `transaction_installments`, no en `transactions`).
"""
from __future__ import annotations

from datetime import date
from typing import Optional

from psycopg.rows import dict_row
from finance.utils import MESES
from services.adicionales import obtener_montos_adicionales_postgres
from services.personal_data_db import etiqueta_tarjeta_sql
from services.postgres_pool import AsyncConnectionPool

RESUMEN_DESDE = date(2026, 8, 1)


class ResumenNoDisponible(ValueError):
    """El período pertenece al RESUMEN histórico retirado."""

_MES_SQL_CASE = " ".join(
    f"WHEN '{mes}' THEN {numero}" for numero, mes in enumerate(MESES, start=1)
)
_MES_SQL_PATTERN = rf"^({'|'.join(MESES)})-[0-9]{{2}}$"

_SOURCES_GASTOS_BOT = ("gastos_bot", "sheets_gastos_bot")


class ResumenStore:
    def __init__(self, database_url: str):
        self._database_url = database_url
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

    async def listar_periodos(self, user_id: str) -> list[date]:
        """Meses financieros presentes en transacciones o cargas manuales."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    f"""SELECT DISTINCT periodo
                       FROM (
                         SELECT date_trunc('month', occurred_on)::date AS periodo
                         FROM fincheck.transactions
                         WHERE user_id = %s AND deleted_at IS NULL
                         UNION
                         SELECT make_date(
                           2000 + right(period, 2)::int,
                           CASE left(period, 3) {_MES_SQL_CASE} END,
                           1
                         ) AS periodo
                         FROM fincheck.manual_charges
                         WHERE user_id = %s
                           AND period ~ '{_MES_SQL_PATTERN}'
                       ) p
                       WHERE periodo IS NOT NULL AND periodo >= %s
                       ORDER BY periodo""",
                    (user_id, user_id, RESUMEN_DESDE),
                )
                filas = await cur.fetchall()
        return [fila["periodo"] for fila in filas]

    async def mes_activo(self, user_id: str) -> Optional[date]:
        """Último mes con un resumen de tarjeta/carga manual YA procesado.

        A diferencia de listar_periodos() (que también cuenta transacciones
        sueltas), este NO avanza solo porque el watcher de Gmail ya empezó
        a registrar consumos del ciclo siguiente antes de que exista su
        propio resumen -- bug real, ago-26: con Mastercard recién cerrado
        el 20/08 (bucket sep-26), 26 alertas de mail del ciclo post-cierre
        (bucket oct-26, correctas en sí mismas) hacían que "mes activo"
        saltara a oct-26 en vez de mostrar sep-26."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    f"""SELECT max(make_date(
                         2000 + right(period, 2)::int,
                         CASE left(period, 3) {_MES_SQL_CASE} END, 1
                       )) AS periodo
                       FROM fincheck.manual_charges
                       WHERE user_id = %s
                         AND period ~ '{_MES_SQL_PATTERN}'""",
                    (user_id,),
                )
                fila = await cur.fetchone()
                return fila["periodo"] if fila else None

    async def upsert_vencimiento(
        self, user_id: str, networks: list[str], due_date: date,
        total_ars: float, statement_ref: str, closing_date: Optional[date] = None,
        *, next_closing_date: Optional[date] = None, next_due_date: Optional[date] = None,
    ) -> str:
        """Persiste el estado mensual sin elegir una tarjeta ambigua.
        `next_closing_date`/`next_due_date` son el PRÓXIMO cierre y su
        vencimiento, impresos en el PDF (hasta qué día entran consumos en el
        resumen que viene, migración 0066)."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                redes = [n.upper() for n in networks]
                await cur.execute(
                    """SELECT s.card_id FROM fincheck.card_statements s
                       JOIN fincheck.cards c ON c.id = s.card_id AND c.user_id = s.user_id
                       WHERE s.user_id = %s AND upper(c.network) = ANY(%s)
                       ORDER BY s.imported_at DESC LIMIT 1""", (user_id, redes))
                previa = await cur.fetchone()
                card_id = previa["card_id"] if previa else None
                if card_id is None:
                    await cur.execute(
                        """SELECT id FROM fincheck.cards
                           WHERE user_id = %s AND upper(network) = ANY(%s)
                             AND archived_at IS NULL ORDER BY id""", (user_id, redes))
                    candidatas = await cur.fetchall()
                    if len(candidatas) != 1:
                        raise ValueError(
                            "No se puede resolver una tarjeta única para el vencimiento "
                            f"de {networks!r}.")
                    card_id = candidatas[0]["id"]
                await cur.execute(
                    """INSERT INTO fincheck.card_statements
                           (user_id, card_id, statement_ref, closing_date, due_date, total_ars,
                            next_closing_date, next_due_date)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                       ON CONFLICT (user_id, card_id, statement_ref) DO UPDATE SET
                           closing_date = COALESCE(EXCLUDED.closing_date, fincheck.card_statements.closing_date),
                           next_closing_date = COALESCE(EXCLUDED.next_closing_date,
                                                        fincheck.card_statements.next_closing_date),
                           next_due_date = COALESCE(EXCLUDED.next_due_date,
                                                    fincheck.card_statements.next_due_date),
                           due_date = EXCLUDED.due_date, total_ars = EXCLUDED.total_ars,
                           imported_at = now()
                       RETURNING id""",
                    (user_id, card_id, statement_ref, closing_date, due_date, total_ars,
                     next_closing_date, next_due_date),
                )
                return str((await cur.fetchone())["id"])

    async def vencimientos_del_mes(
        self, user_id: str, occurred_on: date,
    ) -> tuple[dict[str, date], dict[str, tuple[Optional[int], bool]]]:
        """Vencimientos de TODOS los conceptos del mes en una sola conexión (12-dic-26,
        Mis Pagos muestra el vencimiento de cada fila: una consulta por
        concepto sumaba ~1 viaje por fila con la base en otra región).
        Devuelve ({red en minúsculas: due_date}, {concept: (due_day, ajustar_habil)})."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT DISTINCT ON (lower(c.network)) lower(c.network) AS red, s.due_date
                       FROM fincheck.card_statements s
                       JOIN fincheck.cards c ON c.id = s.card_id
                       WHERE s.user_id = %s AND date_trunc('month', s.due_date) = %s
                         AND s.due_date IS NOT NULL
                       ORDER BY lower(c.network), s.due_date DESC""",
                    (user_id, occurred_on),
                )
                tarjetas = {f["red"]: f["due_date"] for f in await cur.fetchall()}
                await cur.execute(
                    """SELECT mcc.concept, v.due_day, v.ajustar_habil
                       FROM fincheck.manual_charge_concepts mcc
                       JOIN fincheck.manual_charge_concept_versions v
                         ON v.concept_id = mcc.id
                        AND v.valid_from <= %s
                        AND (v.valid_until IS NULL OR v.valid_until > %s)
                       WHERE mcc.user_id = %s AND v.bucket = 'fijo' AND v.due_day IS NOT NULL""",
                    (occurred_on, occurred_on, user_id),
                )
                fijos = {f["concept"]: (f["due_day"], bool(f["ajustar_habil"])) for f in await cur.fetchall()}
                return tarjetas, fijos

    async def proximo_cierre_tarjeta(
        self, user_id: str, networks: list[str], desde: date,
    ) -> Optional[date]:
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                # El próximo cierre impreso en el último PDF (0066) cuenta igual
                # que uno ya cargado: es la fecha real, no la proyección.
                await cur.execute(
                    """SELECT min(f.fecha) AS cierre FROM fincheck.card_statements s
                       JOIN fincheck.cards c ON c.id = s.card_id AND c.user_id = s.user_id
                       CROSS JOIN LATERAL (VALUES (s.closing_date), (s.next_closing_date)) f(fecha)
                       WHERE s.user_id = %s AND upper(c.network) = ANY(%s)
                         AND f.fecha >= %s""",
                    (user_id, [n.upper() for n in networks], desde),
                )
                fila = await cur.fetchone()
                return fila["cierre"] if fila else None

    async def ultimo_cierre_tarjeta(
        self, user_id: str, networks: list[str], hasta: date,
    ) -> Optional[date]:
        """Último cierre conocido <= `hasta` (para proyectar el próximo cuando
        todavía no se cargó el resumen que lo trae), incluido el próximo
        cierre impreso en el último PDF (0066): un consumo posterior a él
        proyecta desde esa fecha real, no desde el cierre anterior."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT max(f.fecha) AS cierre FROM fincheck.card_statements s
                       JOIN fincheck.cards c ON c.id = s.card_id AND c.user_id = s.user_id
                       CROSS JOIN LATERAL (VALUES (s.closing_date), (s.next_closing_date)) f(fecha)
                       WHERE s.user_id = %s AND upper(c.network) = ANY(%s)
                         AND f.fecha <= %s""",
                    (user_id, [n.upper() for n in networks], hasta),
                )
                fila = await cur.fetchone()
                return fila["cierre"] if fila else None

    async def vencimiento_de_cierre(
        self, user_id: str, networks: list[str], cierre: date,
    ) -> Optional[date]:
        """Vencimiento real del resumen que cierra en `cierre`, o None si no
        hay uno coherente (posterior al cierre y a <= 31 días): filas viejas
        con `due_date` anterior al `closing_date` son datos inválidos, no un
        vencimiento. También el par próximo cierre/vencimiento impreso en el
        último PDF (0066), cuyo resumen todavía no se cargó.

        El resumen real gana sobre el anticipado (prioridad 0 vs 1, síntesis
        de auditorías 3-nov-26): antes `min(venc)` mezclaba ambos y, si el
        banco movía el vencimiento, ganaba la fecha más temprana."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT p.venc AS vencimiento FROM fincheck.card_statements s
                       JOIN fincheck.cards c ON c.id = s.card_id AND c.user_id = s.user_id
                       CROSS JOIN LATERAL (VALUES (s.closing_date, s.due_date, 0),
                                                  (s.next_closing_date, s.next_due_date, 1)) p(cierre, venc, prioridad)
                       WHERE s.user_id = %s AND upper(c.network) = ANY(%s)
                         AND p.cierre = %s
                         AND p.venc >= p.cierre
                         AND p.venc <= p.cierre + 31
                       ORDER BY p.prioridad, p.venc
                       LIMIT 1""",
                    (user_id, [n.upper() for n in networks], cierre),
                )
                fila = await cur.fetchone()
                return fila["vencimiento"] if fila else None

    async def alertas_tarjetas(self, user_id: str, hoy: date) -> list[dict]:
        """Cierres/vencimientos cercanos con el shape histórico de ParaHoy.
        Además, el PRÓXIMO cierre de cada tarjeta siempre, aunque falte más
        de una semana (29-oct-26, pedido de Martin: saber hasta qué día
        entran los gastos del resumen en curso) -- sale del próximo cierre
        que imprimió el último PDF (0066)."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    f"""SELECT s.card_id, {etiqueta_tarjeta_sql('c')} AS etiqueta,
                              s.statement_ref, s.closing_date, s.due_date, s.total_ars,
                              s.next_closing_date
                       FROM fincheck.card_statements s
                       JOIN fincheck.cards c ON c.id = s.card_id AND c.user_id = s.user_id
                       WHERE s.user_id = %s
                         AND ((s.due_date - %s::date) BETWEEN -7 AND 7
                              OR (s.closing_date - %s::date) BETWEEN -7 AND 7
                              OR s.next_closing_date >= %s::date - 7)""",
                    (user_id, hoy, hoy, hoy),
                )
                alertas = []
                # card_id -> {fecha: (etiqueta, descripcion)}: el próximo cierre
                # de un resumen es el cierre real del siguiente, no se repite.
                cierres: dict = {}
                for fila in await cur.fetchall():
                    fecha = fila["due_date"]
                    if fecha is not None and -7 <= (fecha - hoy).days <= 7:
                        alertas.append({
                            "tipo": "vencimiento", "tarjeta": fila["etiqueta"],
                            "fecha": fecha.isoformat(), "dias": (fecha - hoy).days,
                            "descripcion": fila["statement_ref"] or "",
                            "monto": float(fila["total_ars"] or 0),
                        })
                    por_fecha = cierres.setdefault(fila["card_id"], {})
                    if fila["next_closing_date"] is not None:
                        por_fecha.setdefault(fila["next_closing_date"], (
                            fila["etiqueta"], "Hasta ese día entran los consumos del resumen en curso"))
                    if fila["closing_date"] is not None:
                        por_fecha[fila["closing_date"]] = (fila["etiqueta"], fila["statement_ref"] or "")
                for por_fecha in cierres.values():
                    futuras = sorted(f for f in por_fecha if f >= hoy)
                    recientes = sorted(f for f in por_fecha if -7 <= (f - hoy).days < 0)
                    for fecha in recientes + futuras[:1]:
                        etiqueta, descripcion = por_fecha[fecha]
                        alertas.append({
                            "tipo": "cierre", "tarjeta": etiqueta,
                            "fecha": fecha.isoformat(), "dias": (fecha - hoy).days,
                            "descripcion": descripcion,
                        })
                return sorted(alertas, key=lambda a: (a["dias"], a["tipo"]))

    async def calcular_montos_mis_pagos(
        self, user_id: str, period: str, occurred_on: date,
    ) -> dict[str, dict]:
        """Claves por identidad estable (15-sep-26, fix de identidad de
        concepto): tarjetas usan su red ("Visa"/"Master"/"MP"/"Amex", nunca
        editable por el usuario) y conceptos manuales usan `concept` (el
        slug, no el label editable -- ver `fijos_por_concepto` en
        _calcular_resumen_minimo). Cada valor trae {label, monto} -- el
        label es solo para mostrar, nunca para matchear pagos ni sumar."""
        resumen = await self.calcular_resumen(user_id, period, occurred_on)
        montos = {
            str(tarjeta): {"label": str(tarjeta), "monto": float(monto), "tarjeta": True}
            for tarjeta, monto in resumen.get("tarjetas_pagos", {}).items()
        }
        montos.update(resumen.get("fijos_por_concepto", {}))
        return montos

    async def _calcular_resumen_minimo(
        self, cur, user_id: str, period: str, occurred_on: date,
    ) -> dict:
        """Motor oficial y genérico de RESUMEN para cualquier usuario."""
        await cur.execute(
            f"""SELECT etiqueta, network, total_ars
                FROM (
                  SELECT DISTINCT ON (s.card_id)
                         {etiqueta_tarjeta_sql('c')} AS etiqueta,
                         c.network, s.total_ars, s.card_id
                  FROM fincheck.card_statements s
                  JOIN fincheck.cards c
                    ON c.id = s.card_id AND c.user_id = s.user_id
                  WHERE s.user_id = %s
                    AND date_trunc('month', s.due_date)::date = %s
                    AND c.archived_at IS NULL
                  ORDER BY s.card_id, s.imported_at DESC
                ) ultimas
                ORDER BY etiqueta""",
            (user_id, occurred_on),
        )
        filas_tarjetas = await cur.fetchall()
        tarjetas = {
            str(fila["etiqueta"]): float(fila["total_ars"] or 0)
            for fila in filas_tarjetas
        }
        conceptos_red = {"VISA": "Visa", "AMEX": "Amex", "AMERICAN EXPRESS": "Amex",
                         "MC": "Master", "MASTER": "Master", "MASTERCARD": "Master", "MP": "MP"}
        tarjetas_pagos = {}
        for fila in filas_tarjetas:
            concepto = conceptos_red.get(str(fila["network"]).upper())
            if concepto:
                tarjetas_pagos[concepto] = (
                    tarjetas_pagos.get(concepto, 0.0) + float(fila["total_ars"] or 0)
                )
        await cur.execute(
            """SELECT concept, amount FROM fincheck.manual_charges
               WHERE user_id = %s AND period = %s""",
            (user_id, period),
        )
        cargas = {
            str(fila["concept"]).strip().lower(): float(fila["amount"] or 0)
            for fila in await cur.fetchall()
        }
        conceptos_carga = {
            "visa": "Visa", "amex": "Amex", "american express": "Amex",
            "master": "Master", "mastercard": "Master", "mc": "Master",
            "mp": "MP", "tarjeta mp": "MP",
        }
        for concepto, monto in cargas.items():
            nombre = conceptos_carga.get(concepto)
            if nombre and nombre not in tarjetas_pagos:
                tarjetas_pagos[nombre] = monto
                tarjetas[nombre] = monto
        gastos_manuales = await self._sumar_gastos_bot_total(cur, user_id, occurred_on)
        adicionales = await obtener_montos_adicionales_postgres(
            self._database_url, user_id, occurred_on,
        )
        normalizar_red = {
            "VISA": "Visa", "MC": "Master", "MASTER": "Master",
            "MASTERCARD": "Master", "AMEX": "Amex",
            "AMERICAN EXPRESS": "Amex", "MP": "MP",
        }
        familia_por_tarjeta = {}
        adicionales_normalizados = {}
        for persona, redes in adicionales.items():
            adicionales_normalizados[persona] = {}
            for red, monto in redes.items():
                canonica = normalizar_red.get(str(red).strip().upper(), str(red).strip())
                valor = float(monto)
                adicionales_normalizados[persona][canonica] = (
                    adicionales_normalizados[persona].get(canonica, 0.0) + valor
                )
                familia_por_tarjeta[canonica] = familia_por_tarjeta.get(canonica, 0.0) + valor
        tarjetas_propias = {
            red: monto - familia_por_tarjeta.get(red, 0.0)
            for red, monto in tarjetas_pagos.items()
        }
        total_familia = sum(familia_por_tarjeta.values())
        subtotal_tarjeta_mia = sum(tarjetas_propias.values())
        total_bruto_tarjetas = sum(tarjetas_pagos.values())
        diferencia_bruto = total_bruto_tarjetas - total_familia - subtotal_tarjeta_mia
        indicadores = await self._leer_indicadores_bcra(cur, occurred_on)

        # Cada usuario clasifica sus conceptos activos en ingreso/fijo.
        #
        # label/bucket salen de fincheck.manual_charge_concept_versions,
        # no de la fila "viva" de manual_charge_concepts (13-sep-26,
        # migración 0054, hallazgo de auditoría: archivar o renombrar un
        # concepto reescribía resúmenes de meses PASADOS, porque acá se
        # filtraba solo por archived_at IS NULL, sin acotar por período --
        # afectaba CUALQUIER mes que se recalculara). El join por rango de
        # vigencia [valid_from, valid_until) resuelve el label/bucket que
        # regía en `occurred_on`, y además reemplaza el filtro de archivado:
        # un concepto sin ninguna versión vigente para este período (porque
        # se archivó antes, o porque todavía no existía) simplemente no
        # aparece, sin necesitar `archived_at IS NULL` acá.
        await cur.execute(
            """SELECT mcc.concept, v.label, v.bucket, COALESCE(mc.amount, 0) AS amount
               FROM fincheck.manual_charge_concepts mcc
               JOIN fincheck.manual_charge_concept_versions v
                 ON v.concept_id = mcc.id
                AND v.valid_from <= %s
                AND (v.valid_until IS NULL OR v.valid_until > %s)
               LEFT JOIN fincheck.manual_charges mc
                 ON mc.user_id = mcc.user_id AND mc.concept = mcc.concept AND mc.period = %s
               WHERE mcc.user_id = %s""",
            (occurred_on, occurred_on, period, user_id),
        )
        conceptos_bucket = await cur.fetchall()
        tiene_ingreso = any(fila["bucket"] == "ingreso" for fila in conceptos_bucket)
        tiene_fijo = any(fila["bucket"] == "fijo" for fila in conceptos_bucket)

        ingresos_manuales = sum(
            float(fila["amount"]) for fila in conceptos_bucket if fila["bucket"] == "ingreso"
        )
        # Clave = concept (slug estable), no label (15-sep-26, fix de
        # identidad de concepto, auditoría cruzada): con label como clave,
        # dos conceptos activos que terminan con el mismo nombre visible
        # (typo, o un rename que choca con otro) colapsaban en una sola
        # entrada del dict y el monto del otro desaparecía en silencio de
        # gastos_fijos/total_mio/saldo. concept es único por usuario
        # (constraint en manual_charge_concepts) y nunca lo toca renombrar().
        fijos_por_concepto = {
            str(fila["concept"]): {"label": str(fila["label"]), "monto": float(fila["amount"])}
            for fila in conceptos_bucket if fila["bucket"] == "fijo"
        }
        gastos_fijos = sum(dato["monto"] for dato in fijos_por_concepto.values())
        base = {
            "tarjetas_bruto": tarjetas,
            "tarjetas_pagos": tarjetas_pagos,
            "total_bruto_tarjetas": total_bruto_tarjetas,
            "visa_bruto": tarjetas_pagos.get("Visa", 0.0),
            "mc_bruto": tarjetas_pagos.get("Master", 0.0),
            "mp_bruto": tarjetas_pagos.get("MP", 0.0),
            "amex_bruto": tarjetas_pagos.get("Amex", 0.0),
            "gastos_manuales_bot": gastos_manuales,
            "adicionales": adicionales_normalizados,
            "familia_por_tarjeta": familia_por_tarjeta,
            "total_familia": total_familia,
            "tarjetas_propias_pagos": tarjetas_propias,
            "subtotal_tarjeta_mia": subtotal_tarjeta_mia,
            "diferencia_bruto_tarjetas": diferencia_bruto,
            "ingresos_manuales": ingresos_manuales,
            "fijos_por_concepto": fijos_por_concepto,
            **indicadores,
        }
        # Sin al menos un concepto de cada bucket cargado, no hay ingresos
        # o gastos fijos con los que armar un saldo real -- se sigue
        # devolviendo parcial en vez de inventar un 0 que no es un 0 real.
        if not (tiene_ingreso and tiene_fijo):
            # Qué falta, para que Resumen/Proyección lo digan en vez de un
            # genérico (auditoría UX 19-28 nov-26).
            faltan = [nombre for nombre, hay in (("un ingreso", tiene_ingreso),
                                                 ("un gasto fijo", tiene_fijo)) if not hay]
            return {**base, "resumen_parcial": True,
                    "motivo_resumen_parcial": "formula_de_resumen_no_configurada",
                    "faltan_para_resumen": faltan}

        ingresos = ingresos_manuales
        gastos_variable = gastos_manuales + subtotal_tarjeta_mia
        total_mio = gastos_fijos + gastos_variable
        saldo = ingresos - total_mio
        saldo_estructural = await self._calcular_saldo_estructural(
            cur, user_id, occurred_on, saldo,
        )
        return {
            **base,
            "resumen_parcial": False,
            "ingresos": ingresos,
            "gastos_fijos": gastos_fijos,
            "gastos_variable": gastos_variable,
            "total_mio": total_mio,
            "saldo": saldo,
            "saldo_estructural": saldo_estructural,
        }

    async def _sumar_gastos_bot_total(self, cur, user_id: str, occurred_on: date) -> float:
        """GASTOS BOT no tenía garantizado que `occurred_on` fuera siempre
        el día 1 del mes: el backfill histórico (previo a esta sesión)
        guardó la fecha/hora REAL del gasto (columna C de Sheets) en vez
        del "mes" de imputación real (columna A, lo que RESUMEN suma vía
        SUMIFS) -- corregido en vivo el 18-ago-26 vía
        scripts/fix_gastos_bot_mes_imputado.py (re-lee GASTOS BOT de
        Sheets y actualiza occurred_on al mes de imputación real,
        matcheando cada fila por su `source_ref` exacto, sin ambigüedad).
        El espejo en vivo de Bloque 1 (`reflejar_gasto_bot`) ya escribía
        `occurred_on` correctamente desde el principio -- ahora ambos
        (histórico corregido + en vivo) usan el mismo criterio, así que
        un match EXACTO de fecha (igual que gastos_tc) es correcto."""
        await cur.execute(
            """SELECT COALESCE(SUM(
                         CASE WHEN direction = 'income' THEN -amount
                              WHEN direction = 'expense' THEN amount
                              ELSE 0 END
                       ), 0) AS total
                 FROM fincheck.transactions
               WHERE user_id = %s AND source = ANY(%s)
                 AND occurred_on = %s AND deleted_at IS NULL
                 AND payment_rail IS DISTINCT FROM 'credit_card'
                 AND card_id IS NULL""",
            (user_id, list(_SOURCES_GASTOS_BOT), occurred_on),
        )
        return float((await cur.fetchone())["total"])

    async def _calcular_saldo_estructural(
        self, cur, user_id: str, occurred_on: date, saldo: float,
    ) -> float:
        """SALDO del mes más CUOTAS!87 del mismo mes.

        ``transaction_installments.amount`` conserva el valor mensual ya
        calculado de CUOTAS, por eso no se reconstruye desde monto total ni
        fechas de la compra. La papelera y la moneda viven en la transacción
        padre; ``due_period`` es el match exacto contra el encabezado mensual
        de RESUMEN/CUOTAS.
        """
        await cur.execute(
            """SELECT COALESCE(SUM(i.amount), 0) AS total
               FROM fincheck.transaction_installments i
               JOIN fincheck.transactions t
                 ON t.id = i.transaction_id AND t.user_id = i.user_id
               WHERE i.user_id = %s
                 AND i.due_period = %s
                 AND t.currency = 'ARS'
                 AND t.deleted_at IS NULL""",
            (user_id, occurred_on),
        )
        return saldo + float((await cur.fetchone())["total"])

    async def _leer_indicadores_bcra(self, cur, occurred_on: date) -> dict[str, Optional[float]]:
        """Dólar oficial/blue/MEP + inflación mensual del mes de RESUMEN,
        desde fincheck.economic_indicators (Bloque 2, 21-ago-26) -- tabla
        GLOBAL sin user_id, la espeja services/scheduler.py::sync_bcra_job
        cada vez que Sheets escribe un valor nuevo (ver ese archivo). Un
        mes sin dato todavía (nunca lo publicó el BCRA, o quedó fuera del
        rango migrado) devuelve None, no 0 -- 0 sería un dólar/inflación
        falso, más engañoso que "todavía no lo sabemos"."""
        await cur.execute(
            """SELECT indicator, value FROM fincheck.economic_indicators
               WHERE period = %s
                 AND indicator IN ('dolar_oficial', 'dolar_blue', 'dolar_mep', 'inflacion_mensual')""",
            (occurred_on,),
        )
        valores = {fila["indicator"]: float(fila["value"]) for fila in await cur.fetchall()}
        return {
            "dolar_oficial": valores.get("dolar_oficial"),
            "dolar_blue": valores.get("dolar_blue"),
            "dolar_mep": valores.get("dolar_mep"),
            "inflacion_mensual": valores.get("inflacion_mensual"),
        }

    async def calcular_resumen(self, user_id: str, period: str, occurred_on: date) -> dict:
        """Calcula el RESUMEN genérico desde agosto de 2026."""
        if occurred_on.day != 1:
            raise ValueError("occurred_on debe ser el primer día del mes.")
        try:
            numero_mes = MESES.index(period[:3]) + 1
            anio = 2000 + int(period[4:])
        except (ValueError, IndexError):
            raise ValueError(f"Período inválido: {period}") from None
        if len(period) != 6 or period[3] != "-" or date(anio, numero_mes, 1) != occurred_on:
            raise ValueError("period y occurred_on deben representar el mismo mes.")
        if occurred_on < RESUMEN_DESDE:
            raise ResumenNoDisponible(
                "RESUMEN no está disponible para períodos anteriores a ago-26."
            )
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                return await self._calcular_resumen_minimo(
                    cur, user_id, period, occurred_on,
                )
