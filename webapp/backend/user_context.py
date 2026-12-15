# webapp/backend/user_context.py
"""Identidad de usuario por Postgres, independiente de spreadsheet_id/
USUARIOS_WEBAPP -- primer paso de "onboarding 100% Postgres, sin Sheets"
(9-sep-26, ver memoria plan_onboarding_postgres_only_sin_sheets). Vive en
su propio módulo (no en servicios.py, que ya mezcla Sheets/Telegram e
importa main.py) para que routers, auth y el scheduler puedan resolver
user_id sin depender de ningún Sheet ni arriesgar un import circular.

Lote 1: solo agrega esta pieza y la engancha en user_id_postgres()
(servicios.py) -- _config_de/_servicios_de/_cache_servicios/storage_ready
siguen exactamente igual, ese es el alcance de los próximos lotes."""
from dataclasses import dataclass
from typing import Optional

from services.shared_ledger_db import resolver_actor_user_id


@dataclass(frozen=True)
class UserContext:
    user_id: str
    actor_email: Optional[str]


def resolve_user_context(actor_email: Optional[str]) -> UserContext:
    """Lanza ValueError si actor_email no corresponde a un usuario activo
    de fincheck.users (mismo contrato que resolver_actor_user_id) -- el
    caller decide cómo reaccionar (ver user_id_postgres, HTTP 403)."""
    normalized_email = actor_email.strip().lower() if actor_email and actor_email.strip() else None
    return UserContext(
        user_id=resolver_actor_user_id(normalized_email),
        actor_email=normalized_email,
    )
