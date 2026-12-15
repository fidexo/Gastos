"""Contrato unico de presentacion de identidades de Fincheck.

La identidad real es siempre ``fincheck.users.id``. ``display_name`` es el
nombre completo canonico persistido; cualquier nombre corto visible se deriva
aca y nunca se guarda como alias paralelo.
"""
from __future__ import annotations

from typing import Any, Mapping


def presentar_identidad(user_id: Any, display_name: str) -> dict[str, str]:
    """Representacion HTTP canonica de una persona."""
    full_name = str(display_name)
    componentes = full_name.split()
    if not str(user_id).strip():
        raise ValueError("user_id is required")
    if not componentes:
        raise ValueError("display_name is required")
    return {
        "user_id": str(user_id),
        "full_name": full_name,
        "first_name": componentes[0],
    }


def presentar_fila_identidad(fila: Mapping[str, Any]) -> dict[str, str]:
    """Adapta una fila ``users`` sin repetir la derivacion en cada caller."""
    return presentar_identidad(fila["id"], fila["display_name"])
