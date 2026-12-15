"""Escritura Postgres-first de cargas manuales configuradas.

Postgres conserva la carga por la clave natural (user_id, concept, period).
100% Postgres desde 9-sep-26 (C2, onboarding Fase 1 lote 2) -- el espejo
best-effort a la hoja CARGAS MANUALES de Sheets para los cinco conceptos
legacy de ``FILAS_CARGAS_MANUALES`` se retiró del todo (confirmado con
Martin: uso 100% vía webapp, ya no hace falta la hoja).
"""
from __future__ import annotations

from config import DATABASE_URL
from services.manual_charges_db import ManualChargesStore
from services.shared_ledger_db import resolver_actor_user_id

_store = ManualChargesStore(DATABASE_URL) if DATABASE_URL else None


def _actor_a_user_id(actor_email: str) -> str:
    if not actor_email or not actor_email.strip():
        raise ValueError("actor_email es obligatorio para escribir una carga manual.")
    return resolver_actor_user_id(actor_email)


async def guardar_carga_manual(
    concepto: str, mes: str, monto: float, actor_email: str,
    *, confirmed: bool = True, sumar: bool = False,
) -> float:
    """Upsert Postgres de una carga manual. Devuelve el monto anterior
    (0.0 si no había ninguno) para que el caller arme el push_cambio de
    deshacer. Con `sumar`, `monto` se suma al guardado en la misma
    sentencia (el guardado final es anterior + monto)."""
    if not _store:
        raise RuntimeError("Postgres no está configurado para escribir cargas manuales.")

    concepto = concepto.lower().strip()
    user_id = _actor_a_user_id(actor_email)

    anterior, _ = await _store.guardar_con_anterior(
        user_id=user_id, concept=concepto, period=mes,
        amount=float(monto), confirmed=confirmed, sumar=sumar)
    return anterior
