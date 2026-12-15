"""PROYECCIÓN agregada y genérica sobre RESUMEN desde ago-26.

El contrato vigente proyecta ingresos, fijos y variable agregados; las cuotas
por red permanecen nominales y no existe una bifurcación por usuario. El texto
histórico siguiente documenta el motor anterior por conceptos.

El motor nació durante la migración desde las fórmulas de PROYECCIÓN, pero
hoy calcula la proyección productiva directamente desde Postgres. Es de solo
lectura y no mantiene una ruta paralela vigente basada en Sheets.

Fórmula real por sección, confirmada contra el Sheet real (no adivinada):
- **Ingresos** (B5:B10 -- XLOOKUP directo a RESUMEN por etiqueta, ya
  resuelto por ResumenStore.calcular_resumen): Sueldo y Reintegro Dani
  crecen por inflación mes a mes; Reintegro Bea queda PLANO (no crece);
  Reintegro Papá (Visa)/Reintegro Tomas (Visa)/Otros ingresos son 0 en
  TODOS los meses futuros, no solo el primero (celdas hardcodeadas en 0
  en la hoja real, no una fórmula).
- **Fijos** (los 10 conceptos de PROYECCION_CONCEPTOS_FIJOS, EFT+TC) y
  **gasto variable** (19 categorías, XLOOKUP a CATEGORÍAS): mismo patrón
  `MAX(0; ROUND((valor_mes_anterior - cuota_mes_anterior)*(1+inflación)
  + cuota_mes))` -- separa el monto de cuota (fijo, viene de
  `transaction_installments` agrupado por categoría+due_period) del resto
  (que sí crece por inflación). Los fijos, además, usan el monto REAL ya
  detectado en `fincheck.transactions` para ese concepto+mes si existe
  (mismo criterio "*concepto*" que usaba la sugerencia de Adelanto que
  esto reemplaza, 2-sep-26 -- ver Skills/proyeccion-adelanto/SKILL.md) en
  vez de la fórmula -- y el valor RESULTANTE (real o fórmula, lo que haya
  aplicado)
  es la base del mes siguiente, igual que en Sheets (la celda de abajo
  referencia la celda de arriba, nunca recalcula desde la fórmula "pura").
  `fincheck.proyeccion_overrides` (la tabla histórica de "adelantos" manuales)
  quedó sin escritores desde ese cambio -- se dejó de leer/escribir por decisión
  de Martin ("ya tenemos la lectura de los gastos, qué mejor proyección
  que esa"); la tabla, ya vacía, se borró el 4-dic-26 (migración 0070).
- **Cuotas comprometidas** (Visa/MC/MP): lookup DIRECTO a
  `transaction_installments` por red de tarjeta y mes -- sin inflación ni
  cadena, y es igual en la columna B (mes actual) que en las proyectadas
  (misma fuente que saldo_estructural en resumen_db.py, separada por red
  en vez de sumada).
- **Saldo acumulado**: arranca en el primer mes PROYECTADO (no en B, que
  queda con `saldo_acumulado=None` -- la celda B52 real está vacía).

"Inflación estimada" (B2 en la hoja real) es un supuesto tipeado a mano
por Martin, no algo derivado de datos -- no tiene tabla propia en
Postgres (no vale la pena una tabla para un único escalar sin historial).
Se recibe como parámetro, default 0.02 (valor real de B2 al 21-ago-26).

Gaps heredados de RESUMEN/CATEGORÍAS (columna B, ver esos módulos --
categorías con compras en cuotas subestimadas, ej. "Club") se propagan
tal cual a toda la fila proyectada: esta función no los corrige ni los
oculta.

**Bug real encontrado y corregido al construir el desglose por red
(21-ago-26)**: `scripts/migrar_cuotas.py::leer_items` solo reconocía
"VISA"/"AMEX" como encabezado de sección de tarjeta (copiado del script
de Dani) -- las 57 compras en cuotas de Martin bajo las secciones MC/MP
de CUOTAS quedaron migradas con `card_id` de VISA. Corregido en el
script (para el futuro) y con `scripts/fix_cuotas_card_id.py` (UPDATE
directo sobre las 57 filas ya migradas, sin re-correr el backfill
completo). Verificado post-fix contra CUOTAS real de sep-26: MC exacto
($479.692 vs $479.691,29), MP exacto ($0), VISA con el mismo residuo ya
documentado en resumen_db.py (~$13.111, concentrado en VISA -- pista
nueva para cuando se audite ese gap).
"""
from __future__ import annotations

from datetime import date

from psycopg.rows import dict_row
from services.postgres_pool import AsyncConnectionPool

from services.resumen_db import ResumenStore


class ProyeccionNoDisponible(ValueError):
    """No existe un baseline completo que pueda proyectarse."""


def _mes_siguiente(d: date) -> date:
    return date(d.year + 1, 1, 1) if d.month == 12 else date(d.year, d.month + 1, 1)


def _crecer_con_cuotas(valor_prev: float, cuota_prev: float, cuota_actual: float, inflacion: float) -> float:
    return max(0.0, round((valor_prev - cuota_prev) * (1 + inflacion) + cuota_actual))


class ProyeccionStore:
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

    async def _cuota_por_red(self, cur, user_id: str) -> dict[tuple[str, date], float]:
        await cur.execute(
            """SELECT cd.network, i.due_period, SUM(i.amount) AS total
               FROM fincheck.transaction_installments i
               JOIN fincheck.transactions t ON t.id = i.transaction_id AND t.user_id = i.user_id
               JOIN fincheck.cards cd ON cd.id = t.card_id
               WHERE i.user_id = %s AND t.currency = 'ARS' AND t.deleted_at IS NULL
               GROUP BY cd.network, i.due_period""",
            (user_id,),
        )
        return {(r["network"], r["due_period"]): float(r["total"]) for r in await cur.fetchall()}

    async def calcular_proyeccion(
        self, user_id: str, mes_actual_str: str, occurred_on: date,
        meses_futuros: int = 6, inflacion: float = 0.02,
    ) -> list[dict]:
        resumen_store = ResumenStore(self._database_url)
        try:
            baseline = await resumen_store.calcular_resumen(user_id, mes_actual_str, occurred_on)
        finally:
            await resumen_store.close()
        if baseline.get("resumen_parcial"):
            faltan = baseline.get("faltan_para_resumen") or ["un ingreso", "un gasto fijo"]
            raise ProyeccionNoDisponible(
                f"PROYECCIÓN no está disponible: falta cargar {' y '.join(faltan)} "
                "en Mis Pagos > Carga manual."
            )

        meses = [occurred_on]
        for _ in range(meses_futuros):
            meses.append(_mes_siguiente(meses[-1]))

        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                cuota_red = await self._cuota_por_red(cur, user_id)
        redes = sorted({str(red) for red, _mes in cuota_red})
        cuotas_por_red = {red: [cuota_red.get((red, m), 0.0) for m in meses] for red in redes}

        resultado = []
        for i, mes in enumerate(meses):
            if i == 0:
                ingresos_total = float(baseline["ingresos"])
                fijos_total = float(baseline["gastos_fijos"])
                variable_total = float(baseline["gastos_variable"])
            else:
                anterior = resultado[-1]
                cuotas_prev = sum(cuota_red.get((red, meses[i - 1]), 0.0) for red in redes)
                cuotas_actual = sum(cuota_red.get((red, mes), 0.0) for red in redes)
                ingresos_total = anterior["ingresos_total"] * (1 + inflacion)
                fijos_total = anterior["fijos_total"] * (1 + inflacion)
                variable_total = _crecer_con_cuotas(
                    anterior["variable_total"], cuotas_prev, cuotas_actual, inflacion,
                )
            total_egresos = fijos_total + variable_total
            saldo = ingresos_total - total_egresos
            cuotas_comprometidas = sum(cuotas_por_red[red][i] for red in redes)
            resultado.append({
                "mes": mes.isoformat(),
                "cuotas_comprometidas": {red.lower(): cuotas_por_red[red][i] for red in redes},
                "ingresos_total": ingresos_total,
                "fijos_total": fijos_total,
                "variable_total": variable_total,
                "total_egresos": total_egresos,
                "saldo": saldo,
                "saldo_sin_cuotas": saldo + cuotas_comprometidas,
                "saldo_acumulado": None,
            })

        acumulado = 0.0
        for i, fila in enumerate(resultado):
            if i == 0:
                continue
            acumulado += fila["saldo"]
            fila["saldo_acumulado"] = acumulado

        return resultado
