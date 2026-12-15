# webapp/backend/cargas.py
"""Rutas de /api/cargas -- carga manual de conceptos fijos (sueldo, alquiler,
etc.), quinta tajada de H4 (auditoría 7-sep-26). A diferencia de las
tajadas anteriores, 4 de los 5 helpers privados de acá (todos menos
`_validar_concepto_activo`) los sigue necesitando main.py -- `/api/para-hoy`
(bandeja operativa) y `/api/movimientos/buscar` los reusan. Se reimportan
desde acá, mismo criterio que main.py ya usaba con
webapp/backend/shared_ledger_pg.py (importar funciones puntuales de un
router, no solo el router en sí) -- no hace falta pasar por servicios.py
porque la dirección del import es la misma que la del include_router
(main.py -> cargas.py, nunca al revés)."""
import logging
import re
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException

from config import DATABASE_URL
from finance.utils import MESES, mes_actual, parse_fecha, limpiar_numero as _limpiar_numero
from services.manual_charge_concepts_db import ManualChargeConceptsStore, ConceptoDuplicadoError
from services.manual_charges_db import ManualChargesStore, monto_como_sheets
from services.manual_charges_mirror import guardar_carga_manual
from services.cambios import push_cambio
from services.shared_ledger_db import resolver_actor_user_id
from webapp.backend.auth import require_auth
from webapp.backend.schemas import CargaManualNueva, ConceptoCargaEdicion, ConceptoCargaNuevo, SueldoNuevo
from webapp.backend.servicios import _bot_data_fresco, actor_email_personal

router = APIRouter()
logger = logging.getLogger(__name__)


def _validar_mes_carga_manual(mes: str) -> str:
    mes = mes.strip().lower()
    if not re.fullmatch(r"(?:ene|feb|mar|abr|may|jun|jul|ago|sep|oct|nov|dic)-\d{2}", mes):
        raise HTTPException(status_code=422, detail="El mes debe tener formato mmm-aa.")
    return mes


async def _conceptos_carga_manual_activos(user_id: str) -> list[dict]:
    """Catálogo self-service (fincheck.manual_charge_concepts), reemplaza
    svc.sheets.filas_cargas_manuales como fuente de qué concepto existe."""
    store = ManualChargeConceptsStore(DATABASE_URL)
    try:
        return await store.listar_activos(user_id)
    finally:
        await store.close()


def _validar_concepto_activo(concepto: str, activos: list[dict]) -> str:
    concepto = concepto.strip().lower()
    if concepto not in {fila["concept"] for fila in activos}:
        raise HTTPException(status_code=404, detail="Concepto de carga manual no configurado para esta cuenta.")
    return concepto


def _user_id_cargas_manuales(actor_email: Optional[str]) -> str:
    if not DATABASE_URL:
        raise HTTPException(status_code=503, detail="DATABASE_URL no configurado.")
    try:
        return resolver_actor_user_id(actor_email)
    except ValueError as exc:
        raise HTTPException(
            status_code=403, detail="Este usuario no tiene cargas manuales en Postgres todavía."
        ) from exc


async def _estados_cargas_manuales_postgres(
    user_id: str, conceptos: list[str], mes: str,
) -> dict[str, dict]:
    store = ManualChargesStore(DATABASE_URL)
    try:
        filas = await store.leer_estados(
            user_id=user_id, concepts=conceptos, period=mes)
    finally:
        await store.close()
    estados = {}
    for concepto in conceptos:
        fila = filas.get(concepto)
        monto = monto_como_sheets(fila["amount"]) if fila else 0
        confirmado = bool(fila["confirmed"]) if fila else False
        estados[concepto] = {
            "concepto": concepto, "mes": mes, "monto": monto,
            "confirmado": confirmado, "pendiente": not (monto != 0 or confirmado),
        }
    return estados


async def _estado_carga_manual(
    concepto: str, mes: str, actor_email: Optional[str] = None,
) -> dict:
    mes = _validar_mes_carga_manual(mes)
    user_id = _user_id_cargas_manuales(actor_email)
    activos = await _conceptos_carga_manual_activos(user_id)
    concepto = _validar_concepto_activo(concepto, activos)
    estado = (await _estados_cargas_manuales_postgres(user_id, [concepto], mes))[concepto]
    return {**estado, "conceptos": [fila["concept"] for fila in activos]}


async def _guardar_carga_manual(concepto: str, mes: str, monto_texto: str,
                                accion: Optional[str], actor_email: Optional[str] = None) -> dict:
    mes = _validar_mes_carga_manual(mes)
    user_id = _user_id_cargas_manuales(actor_email)
    activos = await _conceptos_carga_manual_activos(user_id)
    concepto = _validar_concepto_activo(concepto, activos)
    monto = _limpiar_numero(monto_texto)
    if monto < 0:
        raise HTTPException(status_code=422, detail="El monto no puede ser negativo.")
    previo = (await _estados_cargas_manuales_postgres(user_id, [concepto], mes))[concepto]
    if not previo["pendiente"] and accion not in ("reemplazar", "sumar"):
        raise HTTPException(status_code=409, detail={"error": "carga_manual_existente",
                                                     "concepto": concepto, "monto": previo["monto"]})
    if accion not in (None, "reemplazar", "sumar"):
        raise HTTPException(status_code=422, detail="Acción de carga manual inválida.")
    actor_email = actor_email_personal(actor_email)
    sumar = accion == "sumar"
    anterior = await guardar_carga_manual(
        concepto, mes, monto, actor_email, confirmed=True, sumar=sumar)
    monto_final = anterior + monto if sumar else monto
    # El monto ya quedó guardado: si falla el undo, un 500 invitaba a
    # reintentar y con "sumar" se duplicaba (auditoría 21-nov-26). Mismo
    # contrato que /api/mis-pagos (paneles.py): 200 con advertencia.
    advertencia = None
    try:
        await push_cambio(await _bot_data_fresco(user_id), {
            "tipo": "carga", "valor_anterior": anterior, "concepto": concepto, "mes": mes,
            "actor_email": actor_email,
        })
    except Exception as e:
        logger.error(f"No pude registrar el undo de la carga manual {concepto} ({mes}): {e}")
        advertencia = (
            "El monto se guardó, pero no quedó en /deshacer. "
            "No lo vuelvas a cargar; avisale a Martin si hace falta corregirlo."
        )
    return {"ok": True, "concepto": concepto, "mes": mes, "monto": monto_final,
            **({"advertencia": advertencia} if advertencia else {})}


# Tolerancia para sugerir el vínculo cuando el monto detectado no coincide
# exacto con lo cargado en Mis Pagos (p.ej. expensas con un ajuste de último
# momento). Es solo una sugerencia que Martin confirma, nunca se aplica sola.
_TOLERANCIA_VINCULO_FIJO = 0.25


def _mes_del_movimiento(mov: dict) -> str:
    """mes_sugerido si vino (mails BNA lo completan); si no -- el caso de
    TODA transferencia detectada por MP, que nunca lo setea -- el mes de
    `fecha_real`. Antes caía a mes_actual() (HOY), no al mes real de la
    transferencia: bug real (26-oct-26), comparaba contra el mes
    equivocado de Mis Pagos apenas se cruzaba un fin de mes y la
    sugerencia de vínculo fallaba en silencio, dejando pasar el doble
    conteo que esta función existe para evitar."""
    mes = (mov.get("mes_sugerido") or "").strip().lower()
    if mes:
        return mes
    fecha = parse_fecha(mov.get("fecha_real"))
    if fecha:
        return f"{MESES[fecha.month - 1]}-{str(fecha.year)[2:]}"
    return mes_actual().lower()


async def _pagado_por_concepto(user_id: str, mes: str) -> Optional[dict[str, float]]:
    """Cuánto ya registré pagado en Mis Pagos por concepto ese mes; None si
    no se pudo leer (el vínculo no registra pago a ciegas: podría duplicarlo)."""
    from services.family_payments_db import FamilyPaymentsStore
    store = FamilyPaymentsStore(DATABASE_URL)
    try:
        pagos = await store.listar_pagos_propios(user_id, mes)
    except Exception:
        logger.exception("No pude leer los pagos de Mis Pagos para el vínculo")
        return None
    finally:
        await store.close()
    total: dict[str, float] = {}
    for p in pagos:
        total[p["concepto"]] = total.get(p["concepto"], 0.0) + float(p["amount"])
    return total


async def sugerir_vinculo_fijo(user_id: str, movimientos: list[dict]) -> None:
    """Agrega `vinculo_fijo` a cada transferencia enviada pendiente que se
    parece al pago de un gasto fijo ya cargado en Mis Pagos ese mes
    ({concepto, label, mes, monto_cargado, exacto}). Aceptar ese movimiento
    como gasto contaría el fijo dos veces en el resumen (gastos_fijos +
    gastos_manuales_bot); vincularlo (POST .../vincular) además lo marca
    pagado en Mis Pagos. Muta `movimientos`; nunca levanta -- la sugerencia
    es opcional y no debe romper la lista de pendientes."""
    candidatos = [m for m in movimientos if str(m.get("tipo", "")).strip().lower().endswith("enviada")]
    if not candidatos:
        return
    try:
        fijos = [c for c in await _conceptos_carga_manual_activos(user_id) if c["bucket"] == "fijo"]
        if not fijos:
            return
        cache: dict[str, dict] = {}
        for mov in candidatos:
            mes = _mes_del_movimiento(mov)
            if mes not in cache:
                cache[mes] = await _estados_cargas_manuales_postgres(
                    user_id, [c["concept"] for c in fijos], mes)
            monto_mov = abs(_limpiar_numero(str(mov["monto"])))
            if monto_mov <= 0:
                continue
            mejor = None
            for c in fijos:
                cargado = cache[mes][c["concept"]]["monto"]
                if cargado <= 1:  # sin cargar (o placeholder de $1)
                    continue
                dif = abs(cargado - monto_mov) / cargado
                if dif <= _TOLERANCIA_VINCULO_FIJO and (mejor is None or dif < mejor[0]):
                    mejor = (dif, c, cargado)
                elif mejor is not None and dif == mejor[0]:
                    mejor = (dif, None, cargado)  # empate: ambiguo, no sugerir
            if mejor and mejor[1]:
                mov["vinculo_fijo"] = {
                    "concepto": mejor[1]["concept"], "label": mejor[1]["label"], "mes": mes,
                    "monto_cargado": mejor[2], "exacto": mejor[2] == round(monto_mov),
                }
    except Exception:
        logger.exception("sugerir_vinculo_fijo falló; los pendientes se muestran sin sugerencia")


@router.get("/api/cargas/manual")
async def estado_carga_manual(concepto: str, mes: Optional[str] = None,
                              _auth: Optional[str] = Depends(require_auth)):
    return await _estado_carga_manual(concepto, mes or mes_actual(), _auth)


@router.post("/api/cargas/manual")
async def cargar_manual(body: CargaManualNueva, _auth: Optional[str] = Depends(require_auth)):
    return await _guardar_carga_manual(body.concepto, body.mes, body.monto, body.accion, _auth)


async def _estado_sueldo(
    mes: str, actor_email: Optional[str] = None,
) -> dict:
    """Compatibilidad interna y HTTP para clientes anteriores."""
    return await _estado_carga_manual("sueldo", mes, actor_email)


@router.get("/api/cargas/sueldo")
async def estado_sueldo(mes: Optional[str] = None,
                        _auth: Optional[str] = Depends(require_auth)):
    return await _estado_sueldo((mes or mes_actual()).lower(), _auth)


@router.post("/api/cargas/sueldo")
async def cargar_sueldo(body: SueldoNuevo, _auth: Optional[str] = Depends(require_auth)):
    try:
        return await _guardar_carga_manual("sueldo", body.mes, body.monto, body.accion, _auth)
    except HTTPException as exc:
        # Mantener el contrato de conflicto del endpoint legado para clientes
        # que todavía muestran sus botones a partir de "sueldo_existente".
        if exc.status_code == 409 and isinstance(exc.detail, dict):
            raise HTTPException(status_code=409, detail={
                "error": "sueldo_existente", "monto": exc.detail["monto"],
            }) from exc
        raise


@router.get("/api/cargas/conceptos")
async def listar_conceptos_carga(_auth: Optional[str] = Depends(require_auth)):
    user_id = _user_id_cargas_manuales(_auth)
    return await _conceptos_carga_manual_activos(user_id)


@router.post("/api/cargas/conceptos")
async def crear_concepto_carga(body: ConceptoCargaNuevo,
                               _auth: Optional[str] = Depends(require_auth)):
    if body.bucket not in ("fijo", "ingreso"):
        raise HTTPException(status_code=422, detail="bucket debe ser 'fijo' o 'ingreso'.")
    user_id = _user_id_cargas_manuales(_auth)
    store = ManualChargeConceptsStore(DATABASE_URL)
    try:
        try:
            await store.crear(user_id, body.concepto, body.label, body.bucket,
                               due_day=body.due_day, ajustar_habil=body.ajustar_habil)
        except ConceptoDuplicadoError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    finally:
        await store.close()
    return {"ok": True, "concepto": body.concepto.strip().lower()}


@router.patch("/api/cargas/conceptos/{concepto}")
async def editar_concepto_carga(concepto: str, body: ConceptoCargaEdicion,
                                _auth: Optional[str] = Depends(require_auth)):
    if body.bucket is not None and body.bucket not in ("fijo", "ingreso"):
        raise HTTPException(status_code=422, detail="bucket debe ser 'fijo' o 'ingreso'.")
    user_id = _user_id_cargas_manuales(_auth)
    store = ManualChargeConceptsStore(DATABASE_URL)
    # model_fields_set (pydantic v2, no exclude_unset en el dict): due_day
    # es legítimamente nullable (sacarle el vencimiento a un concepto), así
    # que hace falta distinguir "no vino en el body" (no tocar) de "vino
    # como null" (limpiarlo) -- ver _SIN_CAMBIO en manual_charge_concepts_db.
    campos_body = body.model_fields_set
    try:
        kwargs = {}
        if "due_day" in campos_body:
            kwargs["due_day"] = body.due_day
        if "ajustar_habil" in campos_body:
            kwargs["ajustar_habil"] = body.ajustar_habil
        encontrado = await store.renombrar(user_id, concepto, label=body.label, bucket=body.bucket, **kwargs)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    finally:
        await store.close()
    if not encontrado:
        raise HTTPException(status_code=404, detail="Concepto de carga manual no configurado para esta cuenta.")
    return {"ok": True}


@router.delete("/api/cargas/conceptos/{concepto}")
async def archivar_concepto_carga(concepto: str,
                                  _auth: Optional[str] = Depends(require_auth)):
    user_id = _user_id_cargas_manuales(_auth)
    store = ManualChargeConceptsStore(DATABASE_URL)
    try:
        encontrado = await store.archivar(user_id, concepto)
    finally:
        await store.close()
    if not encontrado:
        raise HTTPException(status_code=404, detail="Concepto de carga manual no configurado para esta cuenta.")
    return {"ok": True}
