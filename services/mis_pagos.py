# services/mis_pagos.py
"""Mis pagos -- lo que Martin paga de su propio bolsillo cada mes (Visa,
Mastercard, Mercado Pago, UVA/Depto, Expensas): cuánto corresponde este
mes (ya sale de RESUMEN) y si ya lo pagó (fecha + monto real, no un
booleano -- permite detectar pago parcial o de más).

Ago-26, pedido de Martin: al borrar el sistema de deuda de tarjetas
adicionales (PagosService, ver services/adicionales.py) se fue sin
querer esta parte, que sí quería conservar. Mucho más chico que el viejo
PagosService.estado(): sin tipos de pago (pago_a_mi/pago_tc), sin
familia, sin traslados de deuda entre meses, sin adelantos -- es 100%
sobre los pagos de UNA sola persona (el usuario logueado) a sus propias
obligaciones.

100% Postgres desde el 8-sep-26 (desligar Sheets) -- persiste en
fincheck.family_payments vía FamilyPaymentsStore, con quien=="Yo" y
tipo=="pago_propio" (tipo nuevo, no se recicla "pago_tc") para no
interpretar semántica vieja (bolsa/trasladado/parcialidad histórica). Ya
no toca la hoja PAGOS de Sheets (el espejo de escritura que existía se
retiró junto con el resto del proyecto de desligar Sheets).
"""
import asyncio
import calendar
import secrets
from datetime import date, datetime, timedelta

from finance.utils import parse_fecha as _parse_fecha

TIPO = "pago_propio"
TOLERANCIA = 1.0

# Nombre del concepto -> fincheck.cards.network canónica (VISA/MC/MP/AMEX,
# ver card_aliases, migración 0055). ResumenStore.vencimientos_del_mes compara
# sin distinguir mayúsculas, pero el valor tiene que ser el canónico: hasta el
# 19-nov-26 Master apuntaba a "Mastercard" y nunca matcheaba "MC" -- Hoy no
# avisaba la Master vencida.
CONCEPTO_A_TARJETA_VENCIMIENTOS = {
    "Visa": "Visa",
    "Master": "MC",
    "MP": "MP",
    "Amex": "Amex",
}


def _dia_n_o_habil(anio: int, mes: int, dia: int, ajustar_habil: bool) -> date:
    """Día `dia` del mes -- clampeado al último día real si el mes es más
    corto (ej. 31 en febrero) -- corrido al lunes si `ajustar_habil` y cae
    sábado/domingo.
    ponytail: el ajuste de "día hábil" solo cubre fin de semana, no
    feriados AR reales -- no hay ninguna librería de feriados instalada en
    el proyecto. Upgrade: sumar el paquete "holidays" con locale AR si
    Martin quiere precisión total del "próximo día hábil"."""
    ultimo_dia_mes = calendar.monthrange(anio, mes)[1]
    f = date(anio, mes, min(dia, ultimo_dia_mes))
    if ajustar_habil and f.weekday() >= 5:  # 5=sábado, 6=domingo
        f += timedelta(days=7 - f.weekday())  # sábado->lunes (+2), domingo->lunes (+1)
    return f


def _periodo_fecha(mes_str: str) -> date:
    periodo = _parse_fecha(mes_str)
    if not periodo:
        raise ValueError(f"Mes inválido: {mes_str}")
    return date(periodo.year, periodo.month, 1)


def _vencimiento_desde_lote(concepto: str, periodo: date, tarjetas: dict, fijos: dict) -> "date | None":
    """Vencimiento de un concepto sobre lo que trajo
    ResumenStore.vencimientos_del_mes: tarjeta -> due_date del resumen de su
    red; fijo -> due_day/ajustar_habil self-service (migración 0057, por
    slug desde el 15-sep-26)."""
    network = CONCEPTO_A_TARJETA_VENCIMIENTOS.get(concepto)
    if network:
        return tarjetas.get(network.lower())
    dia, ajustar_habil = fijos.get(concepto, (None, False))
    return _dia_n_o_habil(periodo.year, periodo.month, dia, ajustar_habil) if dia else None


async def estado_mes_postgres(database_url, user_id: str, mes_str: str) -> dict:
    from services.family_payments_db import FamilyPaymentsStore
    from services.resumen_db import ResumenStore

    periodo = _periodo_fecha(mes_str)
    resumen_store = ResumenStore(database_url)
    pagos_store = FamilyPaymentsStore(database_url)
    try:
        if periodo not in await resumen_store.listar_periodos(user_id):
            return None
        montos, pagos_pg, (venc_tarjetas, venc_fijos) = await asyncio.gather(
            resumen_store.calcular_montos_mis_pagos(user_id, mes_str, periodo),
            pagos_store.listar_pagos_propios(user_id, mes_str),
            resumen_store.vencimientos_del_mes(user_id, periodo),
        )
    finally:
        await resumen_store.close()
        await pagos_store.close()
    pagos = [{
        "id": str(p["id"]), "fecha": p["occurred_on"].isoformat(),
        "mes": p["period"], "concepto": p["concepto"],
        "monto": float(p["amount"]), "nota": p.get("nota") or "",
    } for p in pagos_pg]
    pre = {
        concepto: (dato["monto"], [p for p in pagos if p["concepto"] == concepto])
        for concepto, dato in montos.items()
    }
    conceptos = {}
    for concepto, (corresponde, propios) in pre.items():
        pagado = sum(p["monto"] for p in propios)
        conceptos[concepto] = {
            "concept": concepto, "label": montos[concepto]["label"],
            # Movs lista los pagos de gastos fijos pero no el de las tarjetas
            # (sus consumos ya están desglosados en Tarjeta).
            "tarjeta": bool(montos[concepto].get("tarjeta")),
            "corresponde": corresponde, "pagado": pagado,
            "cubierto": pagado >= corresponde - TOLERANCIA, "pagos": propios,
            # 12-dic-26: Mis Pagos ordena por urgencia y dice "vence en N días".
            "vence": (v.isoformat() if (v := _vencimiento_desde_lote(
                concepto, periodo, venc_tarjetas, venc_fijos)) else None),
        }
    corresponde_total = sum(c["corresponde"] for c in conceptos.values())
    pagado_total = sum(c["pagado"] for c in conceptos.values())
    return {
        "mes": mes_str, "conceptos": conceptos,
        "corresponde_total": corresponde_total, "pagado_total": pagado_total,
        "pct": pagado_total / corresponde_total * 100 if corresponde_total else 100.0,
    }


async def registrar_pago_postgres(
    database_url, user_id: str, mes_str: str, concepto: str, monto: float,
    fecha_pago, nota: str = "", idempotency_key: str | None = None,
) -> dict:
    from services.family_payments_db import FamilyPaymentsStore
    from services.resumen_db import ResumenStore

    fecha_obj = fecha_pago if isinstance(fecha_pago, date) else datetime.strptime(
        str(fecha_pago)[:10], "%Y-%m-%d").date()
    periodo = _periodo_fecha(mes_str)
    resumen_store = ResumenStore(database_url)
    pagos_store = FamilyPaymentsStore(database_url)
    try:
        # Concepto válido según lo que /api/mis-pagos (GET) ya le muestra a
        # ESTE usuario para este mes -- no una lista fija de conceptos de
        # Martín: un usuario en resumen_parcial (ej. Dani, con Amex real)
        # podía ver un concepto ahí que después este POST rechazaba con 422
        # "Concepto desconocido" (auditoría 5-sep-26, pedido de Martin de no
        # hardcodear en vez de sumar Amex a mano).
        montos = await resumen_store.calcular_montos_mis_pagos(user_id, mes_str, periodo)
        if concepto not in montos:
            raise ValueError(f"Concepto desconocido: {concepto}")
        label = montos[concepto]["label"]
        # source_ref estable si viene idempotency_key (14-sep-26, auditoría
        # cruzada) -- antes era SIEMPRE aleatorio, así que un reintento tras
        # un pago que se guardó bien pero falló en un paso posterior (ver
        # crear_pago_propio) nunca podía disparar el ON CONFLICT y siempre
        # creaba un pago duplicado. Retrocompatible: sin la clave, sigue
        # generando una aleatoria como siempre.
        source_ref = (
            f"propio:{idempotency_key.strip()}" if idempotency_key and idempotency_key.strip()
            else f"propio:{secrets.token_hex(16)}"
        )
        resultado = await pagos_store.upsert_pago(
            user_id=user_id, source_ref=source_ref,
            occurred_on=fecha_obj, period=mes_str, quien="Yo", concepto=concepto,
            amount=float(monto), tipo=TIPO, nota=nota)
    finally:
        await resumen_store.close()
        await pagos_store.close()
    return {"id": resultado.id, "fecha": fecha_obj.isoformat(), "mes": mes_str,
            "concepto": concepto, "label": label, "monto": float(monto),
            "insertado": resultado.insertado}


async def alertas_para_hoy_postgres(
    database_url, user_id: str, mes_str: str, hoy: date,
) -> list[dict]:
    estado = await estado_mes_postgres(database_url, user_id, mes_str)
    if estado is None:
        return []
    # El vencimiento ya viene en el estado (12-dic-26): antes se pedía de
    # nuevo, una consulta por concepto.
    alertas = []
    for concepto, datos in estado["conceptos"].items():
        if datos["cubierto"] or datos["corresponde"] <= 0 or not datos.get("vence"):
            continue
        venc = date.fromisoformat(datos["vence"])
        if (dias := (venc - hoy).days) > 0:
            continue
        alertas.append({
            "tipo": "mi_pago", "concepto": concepto, "label": datos.get("label", concepto),
            "monto": datos["corresponde"] - datos["pagado"],
            "fecha": venc.isoformat(), "dias": dias,
        })
    return alertas
