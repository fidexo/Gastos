# webapp/backend/tarjetas.py
"""Rutas de /api/tarjetas -- segunda tajada de H4 (auditoría 7-sep-26, ver
webapp/backend/diccionario.py para el criterio general de extracción).
Autocontenido salvo por el lazy import de
services.pdf_estado_cuenta::_registrar_familia_lump_sum en
tarjetas_clasificar (ya era lazy en main.py, se mantiene igual acá)."""
from types import SimpleNamespace
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException

from config import DATABASE_URL
from finance.utils import mes_a_serial as _mes_a_serial, limpiar_numero as _limpiar_numero
from webapp.backend.auth import require_auth
from webapp.backend.schemas import TarjetaClasificar, TarjetaRenombrar
from webapp.backend.shared_ledger_pg import require_user_id as require_ledger_user_id, _svc as _ledger_svc

router = APIRouter()


@router.post("/api/tarjetas/clasificar")
async def tarjetas_clasificar(
    body: TarjetaClasificar, user_id: str = Depends(require_ledger_user_id),
    _auth: Optional[str] = Depends(require_auth),
):
    """Resuelve un identificador de tarjeta que quedó en
    pendientes_clasificar (ver POST /api/pdf/resumen): "es mía" (no manda
    persona_user_id ni persona_nombre_nueva -- se linkea al propio
    usuario), "es de alguien ya conocido" (persona_user_id, de
    GET /api/ledger/relaciones) o "es de alguien nuevo" (persona_nombre_
    nueva, crea un placeholder vía crear_persona_bilateral, mismo mecanismo
    que "Agregar persona" en Compartido). Una vez tageado, el próximo PDF
    con ese mismo identificador se resuelve solo.

    Bug real (26-ago-26): tagear una tarjeta que había quedado PENDIENTE al
    importar el PDF nunca escribía su lump-sum en GASTOS TC -- ese lump-sum
    solo se genera durante el import mismo (_registrar_familia_lump_sum),
    y en el momento del import la tarjeta todavía no tenía dueño. Acá se
    escribe RETROACTIVO, usando el monto/mes que quedaron guardados en
    card_pending (ver tagear_card_signature). Si "es mía" (persona_user_id
    == user_id), no hay nada que lumpear -- ese caso queda como gap
    conocido: los consumos itemizados del titular tampoco se guardaron en
    su momento (no se persiste el detalle línea por línea de un bloque
    pendiente), habría que resubir el PDF para recuperarlos."""
    if body.persona_user_id and body.persona_nombre_nueva:
        raise HTTPException(status_code=422, detail="Mandá persona_user_id O persona_nombre_nueva, no ambos.")
    persona_user_id = body.persona_user_id or user_id
    if body.persona_nombre_nueva:
        persona_user_id, _group_id = await _ledger_svc().crear_persona_bilateral(
            user_id, body.persona_nombre_nueva)
    pendiente = await _ledger_svc().tagear_card_signature(user_id, body.banco, body.identificador, persona_user_id)
    if pendiente and persona_user_id != user_id and pendiente.get("mes_str"):
        from services.pdf_estado_cuenta import _registrar_familia_lump_sum
        nombre_corto = await _ledger_svc().nombre_persona(user_id, persona_user_id)
        if nombre_corto:
            identidad = SimpleNamespace(mes_a_serial=_mes_a_serial, limpiar_numero=_limpiar_numero)
            await _registrar_familia_lump_sum(
                identidad, body.banco, pendiente["mes_str"],
                [(nombre_corto, pendiente["monto_texto"], persona_user_id)], actor_email=_auth)
    return {"ok": True, "persona_user_id": persona_user_id}


@router.get("/api/tarjetas/pendientes")
async def tarjetas_pendientes(user_id: str = Depends(require_ledger_user_id)):
    """Identificadores de tarjeta vistos en un PDF que todavía no se
    clasificaron (ver POST /api/pdf/resumen, `marcar_card_pendiente`) --
    persistido en fincheck.card_pending, a diferencia de la respuesta del
    upload (que solo vive en memoria del frontend mientras esa pantalla
    sigue abierta). Repuebla la pantalla de clasificación aunque el
    usuario haya salido de Registros desde que subió el PDF (bug real
    reportado por Martin, 26-ago-26)."""
    return {"pendientes": await _ledger_svc().listar_card_pendientes(user_id)}


@router.get("/api/tarjetas/signatures")
async def tarjetas_signatures(user_id: str = Depends(require_ledger_user_id)):
    """Todas las tarjetas ya clasificadas (incluidas las propias) -- pedido
    de Martin (26-ago-26): poder corregir una asignación equivocada, no
    solo cargarla una vez. Reasignar usa el mismo POST /api/tarjetas/
    clasificar de siempre."""
    return {"signatures": await _ledger_svc().listar_card_signatures(user_id)}


@router.get("/api/tarjetas")
async def tarjetas_propias(user_id: str = Depends(require_ledger_user_id)):
    """Tarjetas propias con la etiqueta mostrada resuelta (nickname si lo
    personalizó, si no issuer+network) -- pedido de Martin (2-sep-26):
    distinguir su Visa de la de Dani en Cuotas/Vencimientos/Registros,
    donde antes solo se veía la red pelada."""
    from services.personal_data_db import PersonalDataStore
    store = PersonalDataStore(DATABASE_URL)
    try:
        return {"tarjetas": await store.listar_tarjetas(user_id)}
    finally:
        await store.close()


@router.patch("/api/tarjetas/{card_id}")
async def tarjetas_renombrar(
    card_id: str, body: TarjetaRenombrar, user_id: str = Depends(require_ledger_user_id),
):
    from services.personal_data_db import PersonalDataStore
    store = PersonalDataStore(DATABASE_URL)
    try:
        ok = await store.renombrar_tarjeta(user_id, card_id, body.nickname)
    finally:
        await store.close()
    if not ok:
        raise HTTPException(status_code=404, detail="Tarjeta no encontrada.")
    return {"ok": True}
