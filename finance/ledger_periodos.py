"""Períodos y recurrencias del ledger compartido.

Funciones puras: no leen Sheets ni conocen FastAPI. Los períodos usan el
formato del proyecto (``ago-26``) y los IDs de ocurrencia son determinísticos
para que reintentar una generación nunca duplique deuda.
"""
from __future__ import annotations

import re
from calendar import monthrange
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP

from finance.utils import MESES

CENTAVO = Decimal("0.01")
_CUOTA_RE = re.compile(r"^(?P<base>.*?)\s*\(?\s*(?P<n>\d+)\s*/\s*(?P<total>\d+)\s*\)?\s*$", re.I)


def periodo_a_fecha(periodo: str) -> date:
    texto = str(periodo or "").strip()
    if texto.replace(".", "", 1).isdigit():
        # Dato viejo corrupto: alguna fila (ej. backfill de migración) quedó con
        # el serial de Sheets en vez del texto "mmm-aa" -- en vez de romper toda
        # la vista de una persona por una fila, se recalcula el período real a
        # partir del serial (ver skill ledger-recurrencias, ago-2026).
        return periodo_a_fecha(periodo_desde_serial(int(float(texto))))
    nombre, anio = texto.lower().split("-", 1)
    if nombre == "sept":
        nombre = "sep"
    if nombre not in MESES or len(anio) != 2 or not anio.isdigit():
        raise ValueError("El período debe tener formato mmm-aa.")
    return date(2000 + int(anio), MESES.index(nombre) + 1, 1)


def fecha_a_periodo(valor: date) -> str:
    return f"{MESES[valor.month - 1]}-{str(valor.year)[2:]}"


def sumar_periodo(periodo: str, cantidad: int) -> str:
    base = periodo_a_fecha(periodo)
    indice = base.year * 12 + base.month - 1 + int(cantidad)
    return fecha_a_periodo(date(indice // 12, indice % 12 + 1, 1))


def fecha_en_periodo(periodo: str, dia: int = 1) -> str:
    base = periodo_a_fecha(periodo)
    return date(base.year, base.month, min(max(int(dia), 1), monthrange(base.year, base.month)[1])).isoformat()


def periodo_actual() -> str:
    return fecha_a_periodo(date.today())


def periodo_desde_fecha_str(fecha: str, formatos: tuple[str, ...] = ("%Y-%m-%d", "%d/%m/%Y")) -> str:
    """Período (mmm-aa) del mes CALENDARIO en que se generó el gasto, a partir
    de una fecha real en texto (ISO o dd/mm/aaaa) -- nunca el bucket de
    resumen de tarjeta (``mes_imputado``, cierre+1). Ver Skills/ledger-recurrencias:
    el ledger compartido usa siempre el mes en que el gasto ocurrió, sea cual
    sea el resumen que termine cobrándolo. Si no matchea ningún formato, usa
    hoy en vez de romper (mejor un período aproximado que un 500)."""
    for patron in formatos:
        try:
            return fecha_a_periodo(datetime.strptime(fecha, patron).date())
        except (TypeError, ValueError):
            continue
    return periodo_actual()


def normalizar_descripcion_cuota(descripcion: str) -> tuple[str, int | None, int | None]:
    texto = str(descripcion or "").strip()
    match = _CUOTA_RE.match(texto)
    if not match:
        return texto, None, None
    return match.group("base").strip(), int(match.group("n")), int(match.group("total"))


def importes_cuotas(monto: float, cantidad: int, monto_tipo: str) -> list[float]:
    if cantidad <= 0:
        raise ValueError("La cantidad de cuotas debe ser mayor a cero.")
    valor = Decimal(str(monto)).quantize(CENTAVO, rounding=ROUND_HALF_UP)
    if valor <= 0:
        raise ValueError("El importe debe ser mayor a cero.")
    if monto_tipo == "cuota":
        return [float(valor)] * cantidad
    if monto_tipo != "total":
        raise ValueError("El tipo de importe debe ser total o cuota.")
    base = (valor / cantidad).quantize(CENTAVO, rounding=ROUND_HALF_UP)
    importes = [base] * cantidad
    importes[-1] += valor - sum(importes)
    return [float(x) for x in importes]


def crear_ocurrencias(serie: dict, hasta_periodo: str | None = None) -> list[dict]:
    """Materializa ocurrencias fijas o mensuales con IDs idempotentes."""
    tipo = str(serie.get("tipo") or "unico")
    inicio = str(serie["mes_inicio"])
    if tipo == "fija":
        cantidad = int(serie.get("cantidad") or 0)
    elif tipo == "mensual":
        limite = hasta_periodo or sumar_periodo(periodo_actual(), 1)
        cantidad = 0
        while periodo_a_fecha(sumar_periodo(inicio, cantidad)) <= periodo_a_fecha(limite):
            cantidad += 1
        cantidad = max(cantidad, 1)
    else:
        cantidad = 1

    importes = importes_cuotas(
        float(serie["monto"]), cantidad,
        str(serie.get("monto_tipo") or "cuota") if tipo == "fija" else "cuota",
    )
    numero_inicial = int(serie.get("numero_inicial") or 1)
    total = int(serie.get("numero_total") or (numero_inicial + cantidad - 1)) if tipo == "fija" else None
    salida = []
    for indice, importe in enumerate(importes, start=1):
        periodo = sumar_periodo(inicio, indice - 1)
        descripcion = str(serie["descripcion_base"]).strip()
        numero = numero_inicial + indice - 1
        if tipo == "fija":
            descripcion = f"{descripcion} ({numero}/{total})"
        elif tipo == "mensual":
            descripcion = f"{descripcion} {periodo}"
        salida.append({
            "id": f"lr-{serie['id']}-{periodo}",
            "descripcion": descripcion,
            "monto": importe,
            "periodo": periodo,
            "serie_id": str(serie["id"]),
            "ocurrencia_n": numero,
            "ocurrencias_total": total,
            "recurrencia_tipo": tipo,
        })
    return salida


def periodo_desde_serial(serial: int) -> str:
    return fecha_a_periodo(datetime(1899, 12, 30).date() + timedelta(days=int(serial or 0)))


def periodo_movimiento(mov: dict) -> str:
    periodo = str(mov.get("periodo") or "").strip()
    if periodo.replace(".", "", 1).isdigit():
        # Mismo caso de dato corrupto que periodo_a_fecha: normalizar a "mmm-aa"
        # acá también, para que agrupe/matchee cierres bien, no solo para que
        # el sort no explote.
        return periodo_desde_serial(int(float(periodo)))
    return periodo or periodo_desde_serial(int(mov.get("fecha_serial") or 0))


def resumen_periodos_persona(movimientos: list[dict], user_id: str, cierres: list[dict] | None = None) -> list[dict]:
    """Saldos bilaterales por período, contraparte UUID y moneda.

    Reutiliza el motor de balance del ledger para conservar exactamente el
    mismo signo: positivo = la contraparte le debe al ``user_id`` consultado.
    """
    from finance.split_ledger import calc_balances_persona

    agrupados: dict[str, list[dict]] = {}
    for mov in movimientos:
        if str(mov.get("estado") or "activo").lower() != "activo":
            continue
        agrupados.setdefault(periodo_movimiento(mov), []).append(mov)
    # Un cierre "revertido" (ver webapp/backend/shared_ledger_pg.py::ledger_cerrar_mes_revertir) no
    # debe seguir ocultando el período -- la fila nunca se borra (queda
    # como rastro auditable de que se cerró y después se reabrió), así que
    # el filtro tiene que ser explícito acá, no "cualquier fila presente".
    cierres_clave = {
        (str(c.get("periodo")), str(c.get("persona_a", "")).casefold(),
         str(c.get("persona_b", "")).casefold(), str(c.get("moneda", "ARS")).upper())
        for c in (cierres or [])
        if str(c.get("estado") or "activo") == "activo"
    }
    salida = []
    for periodo in sorted(agrupados, key=periodo_a_fecha):
        saldos = calc_balances_persona(agrupados[periodo], user_id)
        for moneda, por_persona in saldos.items():
            for contraparte, saldo in por_persona.items():
                par = sorted([str(user_id), str(contraparte)])
                cerrado = (periodo, par[0], par[1], moneda.upper()) in cierres_clave
                salida.append({
                    "periodo": periodo, "moneda": moneda, "persona": contraparte,
                    "saldo": saldo, "cerrado": cerrado,
                })
    return salida


def saldos_abiertos(periodos: list[dict]) -> dict:
    """Saldo vigente por moneda y contraparte: suma solo los períodos NO cerrados.

    Un cierre liquida su período y deja el neto como carry en el siguiente
    (un movimiento más), así que sumar también el período cerrado contaría
    ese saldo dos veces. Mismo formato que ``calc_balances_persona``.
    """
    saldos: dict[str, dict[str, float]] = {}
    for fila in periodos:
        if fila["cerrado"]:
            continue
        por_persona = saldos.setdefault(fila["moneda"], {})
        por_persona[fila["persona"]] = round(por_persona.get(fila["persona"], 0.0) + float(fila["saldo"]), 2)
    return saldos
