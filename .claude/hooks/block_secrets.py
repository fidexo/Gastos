"""PreToolUse hook: bloquea Edit/Write sobre los archivos listados como
secretos en .gitignore (credenciales, tokens OAuth, .env). Ver pregunta de
Martin ago-5: "no es riesgoso, es aditivo" -- si molesta en algun caso
legitimo, se comenta la entrada en settings.json, no se borra el script."""
import json
import sys
from pathlib import Path

ARCHIVOS_BLOQUEADOS = {
    ".env",
    ".env.local",
    "credentials.json",
    "gmail_client_secret.json",
    "gmail_token.json",
}


def main() -> int:
    payload = json.load(sys.stdin)
    file_path = payload.get("tool_input", {}).get("file_path", "")
    nombre = Path(file_path).name
    if nombre in ARCHIVOS_BLOQUEADOS:
        print(
            f"Bloqueado: '{nombre}' es un secreto (ver .gitignore). "
            "Si de verdad hace falta editarlo, pedile a Martin que lo haga "
            "el mismo, o que confirme explicitamente antes de reintentar.",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
