"""Materializa manualmente la próxima ocurrencia de las series mensuales.

Uso desde la raíz del repo (requiere DATABASE_URL):
    .venv/Scripts/python.exe -m scripts.materializar_recurrencias
    .venv/Scripts/python.exe -m scripts.materializar_recurrencias --hasta sep-26
"""
from __future__ import annotations

import argparse
import asyncio
import sys

from config import DATABASE_URL
from services.shared_ledger_db import SharedLedgerStore, resolver_actor_user_id


async def _run(hasta_periodo: str | None, actor_email: str | None) -> None:
    if not DATABASE_URL:
        raise SystemExit("DATABASE_URL no está configurado; no se modificó Postgres.")
    store = SharedLedgerStore(DATABASE_URL)
    try:
        creadas = await store.materializar_proximas_recurrencias(
            resolver_actor_user_id(actor_email), hasta_periodo=hasta_periodo,
        )
    finally:
        await store.close()
    print(f"Ocurrencias creadas: {len(creadas)}")
    for fila in creadas:
        print(
            f"- recurrencia={fila['recurrence_id']} "
            f"ocurrencia={fila['occurrence_n']} periodo={fila['periodo']} "
            f"gasto={fila['expense_id']}"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--hasta", help="Horizonte mmm-aa; por defecto, el próximo mes calendario")
    parser.add_argument("--actor-email", help="Cuenta del grupo; por defecto, Martin")
    args = parser.parse_args()
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(_run(args.hasta, args.actor_email))
