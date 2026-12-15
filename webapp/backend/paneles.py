# webapp/backend/paneles.py
"""Rutas chicas y de bajo riesgo (séptima tajada de H4, auditoría 7-sep-26)
agrupadas por AUSENCIA de acoplamiento, no por dominio único: mis-pagos,
adicionales, splitwise personal, proyectado/proyección y deshacer no
comparten ningún helper exclusivo entre sí -- cada una llama a infra ya
compartida en servicios.py/shared_ledger_pg.py. A diferencia del CRUD de
gastos (acoplado a aceptar_movimiento vía _compartido_final) o de
aceptar_movimiento mismo (sin corte natural sin refactorizarla), este grupo
se pudo mover sin tocar la lógica de ningún endpoint que se queda en
main.py.

_mes_mas_reciente_postgres y _periodo_etiqueta se movieron a servicios.py
(no vivían acá antes) porque main.py todavía las necesita (para-hoy,
resumen-postgres/anual, CRUD de gastos, buscar) -- mismo criterio que el
resto de las tajadas de H4."""
import asyncio
import logging
from datetime import date
from types import SimpleNamespace
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request

from config import DATABASE_URL
from finance.utils import parse_fecha as _parse_fecha, limpiar_numero as _limpiar_numero
from services.adicionales import montos_por_adicional_postgres
from services import mis_pagos
from services.cambios import push_cambio, peek_cambio
from services.undo import _revertir_un_paso

from webapp.backend.auth import require_auth
from webapp.backend.schemas import PagoPropioNuevo
from webapp.backend.servicios import (
    _bot_data_fresco,
    actor_email_personal as _actor_email_personal,
    user_id_postgres as _user_id_postgres,
    mes_mas_reciente_postgres as _mes_mas_reciente_postgres,
    periodo_etiqueta as _periodo_etiqueta,
)

logger = logging.getLogger("uvicorn.error").getChild("fincheck")

router = APIRouter()

# Serializa /api/deshacer DENTRO de este proceso -- no coordina entre
# procesos distintos. Hoy alcanza porque (a) el bot de Telegram ya no tiene
# ningún camino de escritura (es exclusivamente avisador de consumos, ver
# Skills/fincheck-arquitectura/SKILL.md) y (b) el servicio de Cloud Run
# está fijado a maxScale=1 (un solo proceso real corriendo esto). Si algún
# día se sube ese límite -- o el bot vuelve a tener un camino de escritura
# -- este lock deja de alcanzar: la reversión financiera real
# (`_revertir_cambio`, services/undo.py) corre ANTES del compare-and-delete
# atómico (`pop_cambio`, SELECT ...
# FOR UPDATE), así que dos procesos podrían revertir el mismo cambio dos
# veces antes de que el segundo `pop` detecte el conflicto. Evaluado con
# Codex+Gemini (3-sep-26): no se armó un lock distribuido porque hoy no
# hay ningún caller real que dispare la carrera -- si se cambia (a) o (b),
# revisar esto primero.
_lock_deshacer = asyncio.Lock()


@router.get("/api/mes-activo")
async def mes_activo(_auth: Optional[str] = Depends(require_auth)):
    """El mes más nuevo ya cargado en el motor Postgres de RESUMEN. Lo usa el
    front para defaultear el mes al aceptar un movimiento pendiente de
    MP/Gmail (ver MovimientoPendienteRow)."""
    return {"mes": await _mes_mas_reciente_postgres(_auth)}


@router.get("/api/meses-disponibles")
async def meses_disponibles(_auth: Optional[str] = Depends(require_auth)):
    """Meses con datos reales en RESUMEN para ESTE usuario (>= RESUMEN_DESDE,
    por usuario -- ver services/resumen_db.py). Usado por selectores de mes
    que solo deben ofrecer meses que existen de verdad (Movimientos, Mis
    Pagos), a diferencia de SelectMes por defecto (rango de calendario fijo,
    usado donde hace falta poder elegir un mes futuro para cargar algo
    nuevo, ej. Cargar gasto)."""
    from services.resumen_db import ResumenStore

    store = ResumenStore(DATABASE_URL)
    try:
        periodos = await store.listar_periodos(_user_id_postgres(_auth))
    finally:
        await store.close()
    return {"meses": [_periodo_etiqueta(p) for p in periodos]}


@router.get("/api/adicionales")
async def adicionales(request: Request, mes: Optional[str] = None,
                       _auth: Optional[str] = Depends(require_auth)):
    """Cuánto corresponde a cada adicional en la tarjeta compartida este
    mes -- dato puramente informativo, ver services/adicionales.py. Sin
    mes, usa el más reciente ya cargado en RESUMEN. Sin sesión de Postgres
    (auth deshabilitado local) devuelve vacío -- no hay forma de saber
    quiénes son los adicionales de este titular sin esa identidad."""
    from webapp.backend.shared_ledger_pg import _store as _card_signatures_store

    mes_real = mes or await _mes_mas_reciente_postgres(_auth)
    titular_user_id = (
        _user_id_postgres(_auth) if _auth else request.session.get("user_id")
    )
    montos = await montos_por_adicional_postgres(
        DATABASE_URL, _card_signatures_store, titular_user_id, mes_real)
    return {"mes": mes_real, "adicionales": montos or {}}


@router.get("/api/mis-pagos")
async def mis_pagos_endpoint(mes: Optional[str] = None,
                             _auth: Optional[str] = Depends(require_auth)):
    # Onboarding Fase 1, lote 2, tajada B1 (9-sep-26): Depends(servicios)
    # era un parámetro muerto acá -- nada en el cuerpo usaba `svc`. Sacarlo
    # destraba este endpoint de USUARIOS_WEBAPP/_config_de.
    """Cuánto corresponde a MIS propios gastos fijos (Visa/Master/MP/UVA/
    Expensas) este mes, y si ya los pagué -- ver services/mis_pagos.py.
    Sin mes, usa el más reciente ya cargado en RESUMEN."""
    mes_real = mes or await _mes_mas_reciente_postgres(_auth)
    estado = await mis_pagos.estado_mes_postgres(
        DATABASE_URL, _user_id_postgres(_auth), mes_real)
    if estado is None:
        raise HTTPException(status_code=502, detail=f"El mes {mes_real} no existe en RESUMEN.")
    return estado


@router.post("/api/mis-pagos")
async def crear_pago_propio(p: PagoPropioNuevo,
                             _auth: Optional[str] = Depends(require_auth)):
    monto = _limpiar_numero(p.monto)
    if monto <= 0:
        raise HTTPException(status_code=422, detail="El monto debe ser mayor a cero.")
    try:
        resultado = await mis_pagos.registrar_pago_postgres(
            DATABASE_URL, _user_id_postgres(_auth), p.mes, p.concepto,
            monto, p.fecha_pago, p.nota, p.idempotency_key)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))

    # advertencia, no 500 (14-sep-26, auditoría cruzada, mismo criterio que
    # aceptar_movimiento arriba en main.py): el pago YA está guardado en
    # family_payments -- si esto falla, devolver un 500 mentiría sobre el
    # estado real y, sin idempotency_key, un reintento duplicaría el pago.
    # Con la clave (arriba), un reintento del mismo request es seguro.
    #
    # resultado["insertado"] (revisión de Codex, 14-sep-26): sin este
    # chequeo, un reintento con la misma idempotency_key -- upsert_pago
    # pisa la fila existente vía ON CONFLICT, sin crear un pago nuevo --
    # igual empujaba una SEGUNDA entrada de /deshacer para el mismo
    # payment_id. Mismo criterio que resultado.insertado en gastos.py.
    advertencia = None
    if resultado["insertado"]:
        try:
            await push_cambio(await _bot_data_fresco(_user_id_postgres(_auth)), {
                "tipo": "pago_propio", "mes": p.mes, "concepto": p.concepto,
                "label": resultado.get("label", p.concepto), "monto": monto,
                "payment_id": resultado["id"], "actor_email": _actor_email_personal(_auth),
            })
        except Exception as e:
            logger.error(
                f"No pude registrar el undo del pago {resultado['id']} ({p.concepto}, {p.mes}): {e}")
            # Pagos.jsx no ofrece editar/borrar un pago a mano (revisión de
            # Codex: la versión anterior de este mensaje decía "hacelo a
            # mano desde acá", pero ese "acá" no existe) -- el único canal
            # real es avisar a Martin, igual que el mensaje ya usado en
            # aceptar_movimiento.
            advertencia = (
                "El pago se guardó, pero no quedó en /deshacer. "
                "Avisale a Martin si hace falta corregirlo."
            )
    resultado.pop("insertado", None)
    return {**resultado, **({"advertencia": advertencia} if advertencia else {})}


@router.get("/api/proyectado")
async def proyectado(_auth: Optional[str] = Depends(require_auth)):
    """Agrupado por mes primero (2-sep-26, pedido de Martin: "así sé
    cuánto voy a gastar mes a mes") -- cada mes trae su total (todas las
    tarjetas sumadas) y el detalle por tarjeta como desglose secundario,
    con la etiqueta real de cada una (nickname o issuer+network, ver
    ResumenProyectadoStore) en vez de asumir Visa/Mastercard fijo."""
    from services.resumen_proyectado_db import ResumenProyectadoStore

    user_id = _user_id_postgres(_auth)
    inicio = date.today().replace(day=1)
    store = ResumenProyectadoStore(DATABASE_URL)
    try:
        filas = await store.calcular_resumen_proyectado(user_id, inicio, 2)
    finally:
        await store.close()
    meses = [
        {
            "mes": _periodo_etiqueta(_parse_fecha(fila["mes"])),
            "total": round(fila["total"]),
            "tarjetas": [
                {
                    "etiqueta": t["etiqueta"],
                    "consumos": round(t["consumos"]),
                    "cuotas": round(t["cuotas"]),
                    "total": round(t["total"]),
                }
                for t in fila["tarjetas"]
            ],
        }
        for fila in filas
    ]
    return {"disponible": bool(meses), "meses": meses}


@router.get("/api/deshacer")
async def listar_cambios(_auth: Optional[str] = Depends(require_auth)):
    """Historial Postgres del usuario, leido fresco en cada request."""
    return (await _bot_data_fresco(_user_id_postgres(_auth)))["cambios"]


@router.post("/api/deshacer")
async def deshacer(n: int = 1, _auth: Optional[str] = Depends(require_auth)):
    """Revierte los últimos n PASOS (máx. 5) -- misma lógica que /deshacer del
    bot (services/undo.py::_revertir_un_paso, reusada tal cual, sin
    duplicar el switch por tipo de cambio)."""
    async with _lock_deshacer:
        n = max(1, min(n, 5))
        bot_data = await _bot_data_fresco(_user_id_postgres(_auth))
        ctx = SimpleNamespace(bot_data=bot_data)

        if not peek_cambio(bot_data):
            raise HTTPException(status_code=404, detail="No hay cambios para deshacer.")

        hechos, error = [], None
        for _ in range(n):
            if not peek_cambio(bot_data):
                break
            nuevos, err = await _revertir_un_paso(ctx)
            hechos.extend(nuevos)
            if err:
                error = err
                break

    return {"hechos": hechos, "error": error}


@router.get("/api/proyeccion")
async def proyeccion(_auth: Optional[str] = Depends(require_auth)):
    from services.proyeccion_db import ProyeccionNoDisponible, ProyeccionStore
    from services.resumen_db import ResumenNoDisponible

    user_id = _user_id_postgres(_auth)
    # Mismo mes financiero activo que Hoy y Mis Pagos (177e5e8): con el PDF
    # del mes siguiente ya cargado, anclar al calendario mostraba como real
    # un mes ya cerrado y estimaba por inflación uno que ya tiene datos.
    mes_inicio = (await _mes_mas_reciente_postgres(_auth)
                  or _periodo_etiqueta(date.today().replace(day=1)))
    inicio = _parse_fecha(mes_inicio)
    store = ProyeccionStore(DATABASE_URL)
    try:
        filas = await store.calcular_proyeccion(
            user_id, mes_inicio, inicio, meses_futuros=6, inflacion=0.02)
    except ResumenNoDisponible as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ProyeccionNoDisponible as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    finally:
        await store.close()
    meses, datos = [], {}
    for fila in filas:
        mes = _periodo_etiqueta(_parse_fecha(fila["mes"]))
        top = []
        meses.append(mes)
        datos[mes] = {
            "ingresos": round(float(fila["ingresos_total"])),
            "fijos": round(float(fila["fijos_total"])),
            "variable": round(float(fila["variable_total"])),
            "cuotas": round(sum(float(v) for v in fila["cuotas_comprometidas"].values())),
            "total_egresos": round(float(fila["total_egresos"])),
            "saldo": round(float(fila["saldo"])),
            "top": top,
        }
    if not meses:
        raise HTTPException(status_code=502, detail="No hay datos para calcular PROYECCIÓN en Postgres.")
    return {"meses": meses, "datos": datos}
