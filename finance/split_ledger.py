"""Motor puro del ledger compartido nativo.

Todos los cálculos se realizan con ``Decimal`` y se cuantizan a centavos.
Los ``float`` sólo se usan en el borde HTTP/Sheets para conservar la
compatibilidad del formato existente de LEDGER_COMPARTIDO.
"""
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP

MODOS = ("igual", "exacto", "porcentaje")
MONEDAS = ("ARS", "USD")
CENTAVO = Decimal("0.01")


def _d(valor) -> Decimal:
    """Convierte de forma segura, sin heredar el error binario de float."""
    try:
        return Decimal(str(valor if valor not in (None, "") else 0)).quantize(CENTAVO, rounding=ROUND_HALF_UP)
    except Exception:
        return Decimal("0.00")


def _a_float(valores: dict[str, Decimal]) -> dict:
    return {user_id: float(monto) for user_id, monto in valores.items()}


def _participantes(mov: dict) -> list[str]:
    return [str(p).strip() for p in (mov.get("participantes") or []) if str(p).strip()]


def compute_shares(mov: dict) -> dict:
    """Distribución exacta por participante.

    En una división igual o porcentual, cualquier centavo remanente se asigna
    al pagador, decisión explícita de producto. El pagador debe participar en
    los gastos para que esa regla sea inequívoca.
    """
    participantes = _participantes(mov)
    total = _d(mov.get("monto"))
    modo = mov.get("modo") or "igual"
    splits = mov.get("splits") or {}
    pagador = str(mov.get("pagado_por") or "").strip()
    shares: dict[str, Decimal] = {}

    if modo == "igual" and participantes:
        base = (total / len(participantes)).quantize(CENTAVO, rounding=ROUND_DOWN)
        shares = {p: base for p in participantes}
    elif modo == "exacto":
        shares = {p: _d(splits.get(p)) for p in participantes}
    elif modo == "porcentaje":
        shares = {
            p: (total * _d(splits.get(p)) / Decimal("100")).quantize(CENTAVO, rounding=ROUND_DOWN)
            for p in participantes
        }

    if modo in ("igual", "porcentaje") and shares:
        # El importe faltante siempre es de 0 a N-1 centavos por el ROUND_DOWN.
        shares[pagador] = shares.get(pagador, Decimal("0.00")) + (total - sum(shares.values()))
    return _a_float(shares)


def escalar_splits_exacto(splits: dict, monto_base, monto_objetivo) -> dict:
    """Reescala splits de modo "exacto" armados contra ``monto_base`` (ej. el
    total de una compra) para que sumen ``monto_objetivo`` (ej. el monto de
    UNA cuota) -- mismo problema que ``importes_cuotas()`` resuelve para el
    monto en sí, pero para la distribución entre participantes.

    Hallazgo real (auditoría Bugs 15-oct-26): crear una recurrencia "en
    cuotas" con monto_tipo="total" dividía el monto por cuota, pero
    reutilizaba los MISMOS splits (que suman al total) para validar cada
    ocurrencia contra su monto por-cuota -- 422 garantizado si cantidad > 1.
    El resto de redondeo lo absorbe el último participante (mismo criterio
    que ``importes_cuotas`` con el último mes)."""
    base = _d(monto_base)
    if base <= 0:
        return dict(splits)
    objetivo = _d(monto_objetivo)
    personas = list(splits.keys())
    escalados: dict[str, Decimal] = {}
    acumulado = Decimal("0.00")
    for p in personas:
        valor = (_d(splits.get(p)) * objetivo / base).quantize(CENTAVO, rounding=ROUND_HALF_UP)
        escalados[p] = valor
        acumulado += valor
    if personas:
        escalados[personas[-1]] += objetivo - acumulado
    return _a_float(escalados)


def calc_balances_persona(movimientos: list, user_id: str) -> dict:
    """Saldo bilateral visto por un ``user_id``, sin compensar terceros.

    El resultado contiene solamente contrapartes: positivo significa que la
    contraparte le debe al usuario; negativo, que el usuario le debe a la
    contraparte. Los movimientos entre terceros se ignoran por completo.
    """
    user_id = str(user_id or "").strip()
    balances: dict[str, dict[str, Decimal]] = {}

    def sumar(moneda: str, contraparte: str, monto: Decimal) -> None:
        contraparte_id = str(contraparte or "").strip()
        if not contraparte_id or contraparte_id == user_id:
            return
        por_moneda = balances.setdefault(moneda, {})
        por_moneda[contraparte_id] = por_moneda.get(contraparte_id, Decimal("0.00")) + monto

    for mov in movimientos:
        if str(mov.get("estado") or "activo").lower() != "activo":
            continue
        moneda = str(mov.get("moneda") or "ARS").upper()
        pagador = str(mov.get("pagado_por") or "").strip()
        participantes = _participantes(mov)

        if mov.get("es_pago"):
            receptor = participantes[0] if participantes else ""
            if user_id == pagador:
                sumar(moneda, receptor, _d(mov.get("monto")))
            elif user_id == receptor:
                sumar(moneda, pagador, -_d(mov.get("monto")))
            continue

        shares = compute_shares(mov)
        if user_id == pagador:
            for participante, share in shares.items():
                if participante != user_id:
                    sumar(moneda, participante, _d(share))
            continue

        share_persona = next(
            (_d(share) for participante, share in shares.items()
             if participante == user_id),
            Decimal("0.00"),
        )
        if share_persona:
            sumar(moneda, pagador, -share_persona)

    return {
        moneda: {
            contraparte_id: float(monto if abs(monto) >= CENTAVO else Decimal("0.00"))
            for contraparte_id, monto in por_moneda.items()
        }
        for moneda, por_moneda in balances.items()
    }


def transferencias_persona(balances: dict, user_id: str) -> dict:
    """Una transferencia directa por contraparte, sin simplificación grupal."""
    return {
        moneda: [
            ({"de": contraparte, "a": user_id, "monto": saldo}
             if saldo > 0 else
             {"de": user_id, "a": contraparte, "monto": abs(saldo)})
            for contraparte, saldo in por_persona.items()
            if abs(saldo) >= 0.005
        ]
        for moneda, por_persona in balances.items()
    }


def clasificar_movimientos_saldados(movimientos: list) -> dict[str, bool]:
    """Marca gastos cancelados por pagos posteriores, sin tocar los saldos.

    El histórico no vincula cada pago a una compra. La vista usa FIFO por
    moneda y par de personas: cada pago cancela primero la deuda más antigua.
    """
    pendientes: dict[tuple[str, str, str], list[dict]] = {}
    deudas_por_movimiento: dict[str, list[dict]] = {}
    estados: dict[str, bool] = {}
    ordenados = sorted(enumerate(movimientos), key=lambda par: (int(par[1].get("fecha_serial") or 0), par[0]))
    for _, mov in ordenados:
        if str(mov.get("estado") or "activo").lower() != "activo":
            continue
        identificador = str(mov.get("id") or "")
        moneda = str(mov.get("moneda") or "ARS").upper()
        pagador = str(mov.get("pagado_por") or "").strip()
        if mov.get("es_pago"):
            receptor = _participantes(mov)[0] if _participantes(mov) else ""
            monto = _d(mov.get("monto"))
            for deuda in pendientes.get((moneda, pagador, receptor), []):
                aplicado = min(monto, deuda["pendiente"])
                deuda["pendiente"] -= aplicado
                monto -= aplicado
                if monto == 0:
                    break
            estados[identificador] = True
            continue
        deudas = []
        for deudor, importe in compute_shares(mov).items():
            importe_decimal = _d(importe)
            if not deudor or deudor == pagador or importe_decimal <= 0:
                continue
            deuda = {"pendiente": importe_decimal}
            pendientes.setdefault((moneda, deudor, pagador), []).append(deuda)
            deudas.append(deuda)
        deudas_por_movimiento[identificador] = deudas
    for identificador, deudas in deudas_por_movimiento.items():
        estados[identificador] = bool(deudas) and all(deuda["pendiente"] == 0 for deuda in deudas)
    return estados


def repartir_por_periodo(periodos_abiertos: list[dict], monto) -> list[dict]:
    """Reparte una liquidación entre períodos abiertos, el más viejo primero.

    ``periodos_abiertos`` son filas de ``resumen_periodos_persona`` ya
    filtradas por contraparte/moneda/no-cerrado y ordenadas cronológicamente
    ascendente -- el caller decide ese filtro (necesita ``periodo_a_fecha``,
    que vive en ``finance.ledger_periodos`` para no crear un ciclo de
    imports acá). Devuelve una lista de ``{periodo, monto}`` que suma
    exactamente ``monto``: si excede lo abierto conocido, el remanente queda
    en una fila final con ``periodo=None`` (el caller decide el fallback,
    hoy ``periodo_actual()``, mismo criterio que ya usaba
    ``_periodo_abierto_mas_antiguo`` para el caso sin períodos abiertos).
    Un ``saldo`` negativo (a favor, no deuda) se saltea sin abs() -- filtrar
    por signo es responsabilidad de esta función, no del caller, para que
    nunca aplique un pago a un período donde en realidad no se debe nada."""
    restante = _d(monto)
    partes = []
    for p in periodos_abiertos:
        if restante <= 0:
            break
        pendiente = _d(p["saldo"])
        if pendiente <= 0:
            continue
        aplicado = min(restante, pendiente)
        partes.append({"periodo": p["periodo"], "monto": float(aplicado)})
        restante -= aplicado
    if restante > 0:
        partes.append({"periodo": None, "monto": float(restante)})
    return partes


def validar_gasto(mov: dict, integrantes_activos: set[str] | None = None) -> str | None:
    """Valida íntegramente un gasto nuevo o editado antes de persistirlo."""
    if not str(mov.get("descripcion") or "").strip():
        return "La descripción es obligatoria."
    if not str(mov.get("categoria") or "").strip():
        return "La categoría es obligatoria."
    if _d(mov.get("monto")) <= 0:
        return "El importe debe ser mayor a 0."
    if str(mov.get("moneda") or "ARS").upper() not in MONEDAS:
        return "La moneda debe ser ARS o USD."
    pagador = str(mov.get("pagado_por") or "").strip()
    if not pagador:
        return "Indicá quién pagó."
    participantes = _participantes(mov)
    if not participantes:
        return "Seleccioná al menos un participante."
    if len(set(participantes)) != len(participantes):
        return "No repitas participantes."
    if len(participantes) != 2:
        return "Esta versión admite al pagador y una contraparte por gasto."
    if pagador not in participantes:
        return "El pagador debe participar del gasto."
    if integrantes_activos is not None and ({pagador} | set(participantes)) - integrantes_activos:
        return "El pagador y los participantes deben ser integrantes activos."
    modo = mov.get("modo") or "igual"
    if modo not in MODOS:
        return f"Modo de división desconocido: {modo}."
    splits = mov.get("splits") or {}
    # Que la suma cierre no alcanza: un split negativo y otro por encima del
    # total pueden compensarse y pasar la suma igual (hallazgo real de
    # auditoría, ago-26) -- cada parte tiene que ser una porción válida por
    # sí sola, no solo la suma total.
    if modo in ("exacto", "porcentaje"):
        for p in participantes:
            if _d(splits.get(p)) < 0:
                return "Ninguna parte puede ser negativa."
    if modo == "exacto":
        monto_total = _d(mov.get("monto"))
        for p in participantes:
            if _d(splits.get(p)) > monto_total:
                return "Ninguna parte puede superar el total del gasto."
        if sum((_d(splits.get(p)) for p in participantes), Decimal("0.00")) != monto_total:
            return "La suma exacta debe coincidir con el total al centavo."
    if modo == "porcentaje":
        for p in participantes:
            if _d(splits.get(p)) > 100:
                return "Ningún porcentaje puede superar el 100%."
        if sum((_d(splits.get(p)) for p in participantes), Decimal("0.00")) != Decimal("100.00"):
            return "Los porcentajes deben sumar 100%."
    return None
