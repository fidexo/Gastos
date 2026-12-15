"""Copia SQL con un verificador SCRAM; nunca imprime la contraseña original.

Uso recomendado en PowerShell:
    py scripts/prepare_fincheck_app_password.py
"""
from getpass import getpass
import subprocess

from webapp.backend.scram import scram_verifier


def main() -> None:
    first = getpass("Contraseña de fincheck_app: ")
    second = getpass("Repetir contraseña: ")
    if first != second:
        raise SystemExit("Las contraseñas no coinciden.")
    verifier = scram_verifier(first)
    sql = f"ALTER ROLE fincheck_app PASSWORD '{verifier}';"
    subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            "Set-Clipboard -Value ([Console]::In.ReadToEnd())",
        ],
        input=sql,
        text=True,
        check=True,
    )
    print("SQL con verificador SCRAM copiado al portapapeles.")


if __name__ == "__main__":
    main()
