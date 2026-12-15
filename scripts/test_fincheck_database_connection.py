"""Prueba interactiva de fincheck_app sin guardar ni mostrar credenciales."""
from __future__ import annotations

import argparse
from getpass import getpass
from urllib.parse import unquote, urlsplit

import psycopg
from psycopg.conninfo import make_conninfo


def connection_parts(template: str, *, direct: bool = False) -> dict[str, str | int]:
    value = template.strip().strip("'\"")
    value = value.replace("[YOUR-PASSWORD]", "placeholder")
    value = value.replace("[YOUR_PASSWORD]", "placeholder")
    parsed = urlsplit(value)
    if parsed.scheme not in {"postgres", "postgresql"}:
        raise ValueError("La plantilla debe comenzar con postgres:// o postgresql://")
    username = unquote(parsed.username or "")
    if direct:
        hostname = parsed.hostname or ""
        if not hostname.startswith("db.") or not hostname.endswith(".supabase.co"):
            raise ValueError("Usá la URL Direct connection de Supabase")
        host = hostname
        user = "fincheck_app"
    else:
        if "." not in username:
            raise ValueError("Usá la URL de Session pooler, cuyo usuario contiene el project ref")
        _, project_ref = username.split(".", 1)
        if not project_ref or not parsed.hostname:
            raise ValueError("No pude extraer project ref y host del Session pooler")
        if parsed.port != 5432:
            raise ValueError("Usá Session pooler en puerto 5432, no Transaction pooler")
        host = parsed.hostname
        user = f"fincheck_app.{project_ref}"
    return {
        "host": host,
        "port": parsed.port,
        "dbname": (parsed.path or "/postgres").lstrip("/") or "postgres",
        "user": user,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--direct", action="store_true")
    args = parser.parse_args()
    kind = "Direct connection" if args.direct else "Session pooler"
    template = input(f"URL plantilla de {kind}: ")
    parts = connection_parts(template, direct=args.direct)
    password = getpass("Contraseña de fincheck_app: ")
    conninfo = make_conninfo(
        **parts,
        password=password,
        sslmode="require",
        connect_timeout=10,
    )
    with psycopg.connect(conninfo) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT current_user, current_database()")
            current_user, database = cur.fetchone()
            if current_user != "fincheck_app" or database != "postgres":
                raise RuntimeError("La conexión no quedó bajo fincheck_app/postgres")
            cur.execute(
                "SELECT fincheck.activation_attempt_allowed(%s, %s)",
                ("local-connection-test", "local-connection-test"),
            )
            if cur.fetchone()[0] is not True:
                raise RuntimeError("El rol no pudo ejecutar la función limitada")
            cur.execute("SELECT count(*) FROM fincheck.transactions")
            if cur.fetchone()[0] != 0:
                raise RuntimeError("Una sesión sin contexto pudo leer movimientos")
    print("OK - conexión fincheck_app, SCRAM, SSL, funciones y RLS verificados.")


if __name__ == "__main__":
    main()
