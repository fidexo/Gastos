from services.payment_rails import payment_rail_desde_medio


def test_medios_estructurados_se_mapean_sin_inferir_comercios():
    assert payment_rail_desde_medio("Efectivo") == "cash"
    assert payment_rail_desde_medio("Débito") == "debit"
    assert payment_rail_desde_medio("Transferencia") == "bank_transfer"
    assert payment_rail_desde_medio("Tarjeta (Visa)") == "credit_card"
    assert payment_rail_desde_medio("Tarjeta (Mastercard)") == "credit_card"


def test_saldo_mp_mapea_a_wallet_balance():
    """Rama sin cobertura hasta la auditoría de código muerto del 25-oct-26:
    MEDIOS_PAGO (CargarGasto.jsx) no ofrece hoy "Saldo MP" -- ningún
    productor real llama a esto con estos valores todavía -- pero la rama
    no es código muerto en sí (el contrato queda listo para el día que se
    agregue esa opción), así que necesitaba su propio test."""
    assert payment_rail_desde_medio("Saldo MP") == "wallet_balance"
    assert payment_rail_desde_medio("Saldo Mercado Pago") == "wallet_balance"
    assert payment_rail_desde_medio("Mercado Pago Saldo") == "wallet_balance"


def test_medio_desconocido_queda_sin_clasificar():
    assert payment_rail_desde_medio("BNA") is None
    assert payment_rail_desde_medio("MP") is None
    assert payment_rail_desde_medio("") is None
