"""Genera ACCESS_INVITE_SECRET_HASH sin mostrar ni guardar la palabra."""
from getpass import getpass

from webapp.backend.access_keyword import hash_keyword


def main() -> None:
    first = getpass("Palabra de acceso: ")
    second = getpass("Repetir palabra: ")
    if first != second:
        raise SystemExit("Las palabras no coinciden.")
    print(hash_keyword(first))


if __name__ == "__main__":
    main()
