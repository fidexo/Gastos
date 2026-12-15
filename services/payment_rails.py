"""Medio contable de una transacción, separado de su canal de ingreso.

``source`` explica cómo llegó el dato (web, watcher, PDF o mirror). El
``payment_rail`` explica de dónde salió o entró el dinero y permite evitar
que una compra con tarjeta vuelva a sumarse encima del total del resumen.
"""
from __future__ import annotations

from typing import Optional


PAYMENT_RAILS = {
    "cash", "debit", "bank_transfer", "wallet_balance", "credit_card",
}


def payment_rail_desde_medio(medio: object) -> Optional[str]:
    """Traduce únicamente etiquetas estructuradas conocidas; no adivina."""
    valor = str(medio or "").strip().casefold()
    if not valor:
        return None
    if valor == "efectivo":
        return "cash"
    if valor in {"débito", "debito"}:
        return "debit"
    if valor == "transferencia" or valor.endswith(" transferencia"):
        return "bank_transfer"
    if valor in {"saldo mp", "saldo mercado pago", "mercado pago saldo"}:
        return "wallet_balance"
    if valor.startswith("tarjeta") or valor in {
        "visa", "master", "mastercard", "mc", "amex", "bna visa",
        "bna mastercard", "mp tarjeta",
    }:
        return "credit_card"
    return None
