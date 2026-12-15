"""Backfill histórico de indicadores BCRA (Dólar oficial/blue/MEP,
Inflación mensual) desde RESUMEN real a fincheck.economic_indicators.

Bloque 2 de la migración a Postgres (21-ago-26): esta tabla nunca tuvo
backfill -- el espejo en vivo (services/scheduler.py::sync_bcra_job) solo
escribe valores NUEVOS de acá en adelante, así que todo lo ya cargado en
Sheets hasta hoy quedaría invisible para RESUMEN Postgres sin este script.

Lee con SheetsService.leer_indicador_bcra (mismo camino que ya usa el
scheduler) -- UNFORMATTED_VALUE explícito, conserva decimales. Dry-run por
defecto. `ON CONFLICT DO NOTHING` -- mismo criterio que el espejo en vivo,
nunca pisa un valor ya guardado.

Uso: python -m scripts.backfill_indicadores_bcra
     python -m scripts.backfill_indicadores_bcra --apply
"""
from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from config import GOOGLE_CREDENTIALS, SHEET_ID
from services.sheets import SheetsService

ETIQUETA_A_INDICADOR = {
    "Dólar oficial": "dolar_oficial",
    "Dólar blue": "dolar_blue",
    "Dólar MEP": "dolar_mep",
    "Inflación mensual": "inflacion_mensual",
}


@dataclass(frozen=True)
class Fila:
    indicator: str
    period: date
    value: float


def _mes_str_a_fecha(mes_str: str) -> date:
    serial = SheetsService.mes_a_serial(mes_str)
    return date(1899, 12, 30) + timedelta(days=serial)


async def leer_sheet(sheets: SheetsService) -> list[Fila]:
    filas: list[Fila] = []
    for etiqueta, indicador in ETIQUETA_A_INDICADOR.items():
        valores = await sheets.leer_indicador_bcra(etiqueta)
        for mes_str, valor in valores.items():
            filas.append(Fila(indicador, _mes_str_a_fecha(mes_str), valor))
    filas.sort(key=lambda f: (f.indicator, f.period))
    return filas


MARTIN_USER_ID = "41bfbfa0-6f02-5c97-82b9-39c7f5a1de14"


def fijar_contexto_admin(conn) -> None:
    """La tabla es global (sin user_id) pero sigue con RLS forzada -- lectura
    exige una sesión autenticada (current_user_id() IS NOT NULL), escritura
    exige is_admin=true. Martin ya está marcado admin (21-ago-26)."""
    with conn.cursor() as cur:
        cur.execute("SELECT fincheck.set_request_context(%s, true)", (MARTIN_USER_ID,))


def cargar_existentes(conn) -> set[tuple[str, date]]:
    with conn.cursor() as cur:
        cur.execute("SELECT indicator, period FROM fincheck.economic_indicators")
        return {(r["indicator"], r["period"]) for r in cur.fetchall()}


def aplicar(conn, filas: list[Fila]) -> int:
    insertadas = 0
    with conn.cursor() as cur:
        for f in filas:
            cur.execute(
                """INSERT INTO fincheck.economic_indicators (indicator, period, value)
                   VALUES (%s, %s, %s)
                   ON CONFLICT (indicator, period) DO NOTHING
                   RETURNING id""",
                (f.indicator, f.period, f.value),
            )
            insertadas += int(cur.fetchone() is not None)
    return insertadas


def _serializar(value):
    if isinstance(value, date):
        return value.isoformat()
    raise TypeError(type(value).__name__)


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="Aplicar los INSERT (por defecto: dry-run)")
    parser.add_argument("--json", dest="json_out", type=Path, help="Guardar el reporte completo")
    args = parser.parse_args()

    from config import DATABASE_URL
    database_url = (DATABASE_URL or "").strip()
    if not database_url:
        raise RuntimeError("Falta DATABASE_URL; no se leyó ni modificó Postgres")

    sheets = SheetsService(SHEET_ID, credentials_path=GOOGLE_CREDENTIALS)
    filas_sheet = await leer_sheet(sheets)

    with psycopg.connect(database_url, row_factory=dict_row) as conn:
        fijar_contexto_admin(conn)
        existentes = cargar_existentes(conn)
        faltantes = [f for f in filas_sheet if (f.indicator, f.period) not in existentes]

        insertadas = 0
        if args.apply:
            insertadas = aplicar(conn, faltantes)
            conn.commit()
        else:
            conn.rollback()

    report = {
        "filas_en_sheet": len(filas_sheet),
        "ya_en_postgres": len(filas_sheet) - len(faltantes),
        "faltantes": [asdict(f) for f in faltantes],
        "insertadas": insertadas,
        "modo": "apply" if args.apply else "dry-run",
    }
    print(json.dumps(report, ensure_ascii=False, indent=2, default=_serializar))
    if args.json_out:
        args.json_out.write_text(
            json.dumps(report, ensure_ascii=False, indent=2, default=_serializar), encoding="utf-8"
        )
    return 0


if __name__ == "__main__":
    import asyncio
    raise SystemExit(asyncio.run(main()))
