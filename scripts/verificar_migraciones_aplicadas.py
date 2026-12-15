"""Aborta si produccion no tiene aplicadas todas las migraciones del repo."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import psycopg


MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "db" / "migrations"


def main() -> int:
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        print("ERROR: DATABASE_URL no esta definido.", file=sys.stderr)
        return 2

    # schema_migrations guarda exactamente el nombre del archivo sin .sql.
    esperadas = {archivo.stem for archivo in MIGRATIONS_DIR.glob("*.sql")}
    if not esperadas:
        print(f"ERROR: no se encontraron migraciones en {MIGRATIONS_DIR}.", file=sys.stderr)
        return 2

    try:
        with psycopg.connect(
            database_url,
            connect_timeout=10,
            options="-c default_transaction_read_only=on",
        ) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT version FROM fincheck.schema_migrations")
                aplicadas = {fila[0] for fila in cur.fetchall()}
    except Exception as exc:
        print(f"ERROR: no se pudo verificar schema_migrations: {exc}", file=sys.stderr)
        return 2

    faltantes = sorted(esperadas - aplicadas)
    if faltantes:
        print("ERROR: hay migraciones del repo sin aplicar en produccion:", file=sys.stderr)
        for version in faltantes:
            print(f"  - {version}", file=sys.stderr)
        print(
            "Aplicarlas primero via Supabase MCP o psql y volver a correr deploy.ps1.",
            file=sys.stderr,
        )
        return 1

    print(f"Migraciones OK: {len(esperadas)} versiones aplicadas en produccion.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
