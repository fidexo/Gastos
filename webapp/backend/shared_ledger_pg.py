"""Ledger compartido sobre Postgres (reemplazo de Splitwise).

Desde el corte final del 20-ago-26 sirve el contrato productivo completo
bajo `/api/ledger`; el router histórico de Sheets ya no se monta.

Simplificación real respecto a la versión Sheets: `_replicar_ledger`/
`_migrar_ledger_inicial`/`_retirar_de_cuentas_ledger`/sincronizaciones
existían SOLO porque Sheets duplica el ledger en dos spreadsheets
distintos (uno por cuenta). Con RLS sobre una fila `shared_expenses`
compartida, Martin y Dani ven la MISMA fila -- no hay nada que replicar.
Motor de cálculo: finance/split_ledger.py y finance/ledger_periodos.py,
sin tocar (funciones puras, ya las usaba la versión Sheets).
"""
import asyncio
import logging
import re
import time
from datetime import date, datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request

from config import DATABASE_URL, actor_email_webapp
from finance.split_ledger import (
    clasificar_movimientos_saldados, compute_shares, escalar_splits_exacto,
    repartir_por_periodo, transferencias_persona, validar_gasto,
)
from finance.ledger_periodos import (
    crear_ocurrencias, fecha_a_periodo, fecha_en_periodo, periodo_a_fecha, periodo_actual,
    resumen_periodos_persona, saldos_abiertos, sumar_periodo,
)
from services.shared_ledger_db import (
    BloqueoGrupoTimeout,
    CierreActivoExistente,
    CierrePeriodoSiguienteCerrado,
    ConflictoIdempotencia,
    ConflictoVersion,
    ConexionIntegranteError,
    EmailIntegranteEnUso,
    PeriodoCerradoConcurrente,
    SinGastosParaCerrar,
    SharedLedgerStore,
    resolver_actor_user_id,
    source_ref_ledger_para_transaccion,
    _fmt_ar,
)
from services.identidad import presentar_identidad
from webapp.backend import auth
from webapp.backend.auth import AUTH_ENABLED, _status_activo, es_admin
from webapp.backend.schemas import (
    LedgerGastoNuevo, LedgerLiquidacion, LedgerIntegrante, LedgerIntegranteEmail,
    LedgerRecurrenciaNueva, LedgerCierreMes,
)

router = APIRouter(prefix="/api/ledger", tags=["ledger-postgres"])
logger = logging.getLogger(__name__)

_store = SharedLedgerStore(DATABASE_URL) if DATABASE_URL else None


async def require_user_id(request: Request) -> str:
    """Mismo gate que require_auth (webapp/backend/auth.py), pero devuelve
    el user_id de Postgres -- necesario para set_request_context/RLS, no
    tiene sentido resolver por email como hace el ledger de Sheets."""
    if not AUTH_ENABLED:
        raise HTTPException(status_code=503, detail="Auth no habilitado.")
    login_user_id = request.session.get("user_id")
    if not login_user_id:
        raise HTTPException(status_code=401, detail="No autenticado.")
    if not await _status_activo(login_user_id):
        raise HTTPException(status_code=401, detail="Sesión revocada.")
    login_email = str(request.session.get("email") or "").strip().lower()
    actor_email = actor_email_webapp(login_email)
    if actor_email != login_email:
        # La sesión sigue validándose/revocándose con el UUID de quien
        # inició sesión; RLS y datos usan el UUID del titular delegado.
        return resolver_actor_user_id(actor_email)
    return login_user_id


async def require_user_id_lectura(
    ver_como: Optional[str] = None, actor_id: str = Depends(require_user_id),
) -> str:
    """Como require_user_id, pero un admin puede pasar ?ver_como=<email> para
    LEER el ledger de otro usuario (ej. probar la vista de Dani sin tener su
    sesión). Sólo se usa en los endpoints GET de este router -- los de
    escritura (POST/PATCH/DELETE) siguen con require_user_id sin este
    parámetro, así que "ver como" nunca puede escribir en el ledger real de
    otra persona. `actor_id` pasa por Depends() (no una llamada directa) a
    propósito -- así dependency_overrides[require_user_id] en los tests
    sigue funcionando para este dependency también."""
    if not ver_como:
        return actor_id
    if not await es_admin(actor_id):
        raise HTTPException(status_code=403, detail="Sólo un administrador puede ver el ledger de otro usuario.")
    target_id = await auth.user_id_por_email(actor_id, ver_como)
    if not target_id:
        raise HTTPException(status_code=404, detail=f"No encontré un usuario activo con el mail '{ver_como}'.")
    return target_id


def _svc() -> SharedLedgerStore:
    if not _store:
        raise HTTPException(status_code=503, detail="DATABASE_URL no configurado.")
    return _store


async def _contexto(
    user_id: str, contraparte_user_id: Optional[str] = None,
) -> tuple[str, dict[str, str], dict[str, str]]:
    try:
        group_id, persona_por_user_id, user_id_por_persona = await _svc().group_y_personas(
            user_id, contraparte_user_id=contraparte_user_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    if not group_id:
        detalle = (f"No encontré una relación activa con '{contraparte_user_id}'." if contraparte_user_id
                   else "No pertenecés a ningún grupo del ledger todavía.")
        raise HTTPException(status_code=404, detail=detalle)
    return group_id, persona_por_user_id, user_id_por_persona


async def compartir_movimiento_pendiente(
    *, user_id: str, compartido_con: str, descripcion: str, categoria: str,
    monto_total: float, valor_compartido: float, fecha: date,
    recurrencia_tipo: str = "unico", cantidad: Optional[int] = None,
    source_ref: str, periodo: Optional[str] = None,
) -> dict:
    """Comparte un gasto que YA se cargó como propio (GASTOS BOT/GASTOS TC/
    MAILS_*) con `compartido_con`, sobre el ledger de Postgres -- reemplaza
    a `services/ledger.py::intentar_entrada_compartida` (ya retirado) para el único
    caller vivo que le quedaba (`aceptar_movimiento`, ver ese archivo; la
    carpeta `handlers/` del bot ya no existe, se borró el 20-oct-26).

    El pagador es SIEMPRE `user_id` (quien acepta el pendiente es quien
    pagó el total) -- a diferencia del ledger de Sheets, acá no hace falta
    resolver "quién es el pagador" desde config. `valor_compartido` es
    SIEMPRE un monto absoluto en pesos correspondiente a `compartido_con`
    (ya resuelto desde %/$ por `_compartido_final`, webapp/backend/
    servicios.py) -- entra como modo "exacto", nunca "porcentaje": no hace
    falta preservar esa distinción, el monto exacto ya está calculado.

    `source_ref` (ej. f"movimiento:{id_mov}") da la MISMA idempotencia que
    tenía el sistema viejo (`id_estable`) -- reintentar con el mismo id
    nunca duplica, ni en el caso simple (`crear_gasto`) ni en el
    recurrente (`crear_recurrencia_con_gastos`, ver su docstring)."""
    group_id, persona_por_user_id, _ = await _contexto(user_id, compartido_con)
    splits_originales = {user_id: monto_total - valor_compartido, compartido_con: valor_compartido}
    participantes = [user_id, compartido_con]
    mov = {
        "descripcion": descripcion, "categoria": categoria, "monto": monto_total,
        "pagado_por": user_id, "participantes": participantes, "modo": "exacto", "splits": splits_originales,
    }
    activos = await _integrantes_activos(group_id, user_id, persona_por_user_id)
    error = validar_gasto(mov, activos)
    if error:
        raise HTTPException(status_code=422, detail=error)

    pagado_por_uid = user_id
    participantes_uids = participantes
    # Volver a aceptar tras un /deshacer viejo: el alta libera la deuda
    # borrada que tenía este mismo source_ref, en su misma transacción (ver
    # SharedLedgerStore._liberar_source_ref_inactivo_con_cursor).
    liberar = source_ref.startswith("movimiento:")

    async def _periodo_abierto() -> str:
        # Mes cerrado (11-dic-26, decisión de Martin): no se reabre; la deuda
        # va al primer mes posterior al último cierre, con el mes original en
        # el nombre para que quede claro de dónde viene.
        from services.deshacer_carga_db import periodo_destino_ajuste
        return periodo_destino_ajuste(await _svc().periodos_cerrados(group_id, "ARS", user_id))

    if recurrencia_tipo == "unico":
        # `periodo` explícito: consumo de tarjeta, va al mes en que cierra su
        # resumen (periodo_compartido_tarjeta); occurred_on queda la fecha real.
        # En una serie, `periodo` es el mes de la primera cuota.
        periodo = periodo or fecha_a_periodo(fecha)
        if await _svc().existe_cierre_activo(group_id, periodo, "ARS", user_id):
            original, periodo = periodo, await _periodo_abierto()
            descripcion = f"{descripcion} (de {original})"

        # (13-sep-26: retornar_insertado corrige el "si se vuelve un
        # problema real" que este mismo comentario anotaba el 9-sep-26 --
        # un caller nuevo, webapp/backend/gastos.py::crear_gasto, ahora
        # depende de que creado_ahora refleje la realidad para no empujar
        # una segunda entrada de /deshacer en un retry idempotente.)
        expense_id, creado_ahora = await _svc().crear_gasto(
            group_id=group_id, user_id=user_id, descripcion=descripcion, categoria=categoria,
            moneda="ARS", monto=monto_total, occurred_on=fecha, pagado_por_user_id=pagado_por_uid,
            participantes_user_ids=participantes_uids, modo="exacto",
            splits_por_user_id=_splits_por_user_id(mov),
            periodo=periodo, origen="registros", source_ref=source_ref,
            retornar_insertado=True, liberar_inactivo=liberar,
        )
        return {"id": expense_id, "recurrente": False, "creado_ahora": creado_ahora}

    tipo_pg = "fija" if recurrencia_tipo == "fija" else "mensual"
    # Serie de tarjeta (30-nov-26): arranca en el mes de cierre del resumen
    # que trae la primera cuota, mismo corte que un gasto único.
    mes_inicio = periodo or fecha_a_periodo(fecha)

    def _armar_gastos(mes_inicio: str) -> list[dict]:
        serie = {
            "id": "tmp", "tipo": tipo_pg, "descripcion_base": descripcion, "mes_inicio": mes_inicio,
            "cantidad": cantidad if tipo_pg == "fija" else None, "monto": monto_total, "monto_tipo": "cuota",
            "categoria": categoria, "pagado_por": user_id, "participantes": participantes,
            "modo": "exacto", "splits": splits_originales, "numero_inicial": 1, "numero_total": None,
        }
        gastos = []
        for oc in crear_ocurrencias(serie):
            mov_oc = {**mov, "descripcion": oc["descripcion"], "monto": oc["monto"]}
            gastos.append({
                "descripcion": oc["descripcion"], "monto": oc["monto"],
                "occurred_on": _fecha(fecha_en_periodo(oc["periodo"])), "periodo": oc["periodo"],
                "occurrence_n": oc.get("ocurrencia_n"), "occurrences_total": oc.get("ocurrencias_total"),
                "splits_por_user_id": _splits_por_user_id(mov_oc),
            })
        return gastos

    gastos = _armar_gastos(mes_inicio)
    periodos = list(dict.fromkeys(gasto["periodo"] for gasto in gastos))
    if await _svc().existe_cierre_activo(group_id, periodos, "ARS", user_id):
        # Alguna cuota cae en un mes cerrado: la serie arranca después del
        # último cierre (mismo criterio que el gasto único).
        mes_inicio = max(mes_inicio, await _periodo_abierto(), key=periodo_a_fecha)
        gastos = _armar_gastos(mes_inicio)

    resultado = await _svc().crear_recurrencia_con_gastos(
        group_id=group_id, user_id=user_id, descripcion=descripcion, categoria=categoria,
        moneda="ARS", pagado_por_user_id=pagado_por_uid, participantes_user_ids=participantes_uids,
        modo="exacto", splits_persona=splits_originales, recurrence_type=tipo_pg,
        total_occurrences=cantidad if tipo_pg == "fija" else None,
        amount=monto_total, amount_type="cuota", start_period=mes_inicio, gastos=gastos,
        source_ref=source_ref, liberar_inactivo=liberar,
    )
    return {
        "id": resultado["recurrence_id"], "recurrente": True,
        "creado_ahora": resultado["creado_ahora"], "primera_expense_id": resultado["primera_expense_id"],
    }


async def _sincronizar_serie(
    group_id: str, ledger_ref: str, user_id: str, accion: str, *,
    compartido_con: Optional[str] = None, monto_total: float = 0.0,
    valor_compartido: Optional[float] = None, categoria: str = "",
) -> bool:
    """Gasto aceptado en cuotas desde Registros: su deuda es una SERIE cuyas
    ocurrencias no llevan el source_ref (8-dic-26). Aplica la acción de
    Movimientos a las cuotas de meses ABIERTOS con las mismas operaciones
    "esta y las siguientes" de Compartido; las cerradas no se tocan.
    False si no hay serie (el caller sigue con su camino de gasto suelto).

    accion: "papelera" | "restaurar" | "quitar" (dejar de compartir) |
    "editar" (mismo reparto = no-op; reparto nuevo = edita las abiertas)."""
    svc = _svc()
    serie = await svc.serie_por_source_ref(group_id, ledger_ref, user_id)
    if not serie:
        return False
    activa, borrada = serie["primera_activa"], serie["primera_borrada"]
    if accion in ("papelera", "quitar"):
        if activa:
            await svc.marcar_papelera_gastos_futuros(str(activa["id"]), user_id)
        return True
    if accion == "restaurar" or (accion == "editar" and not activa and borrada):
        # "editar" sin cuotas activas = volver a compartir después de
        # "No compartido": se restaura el último lote en vez de crear otra deuda.
        if borrada:
            await svc.restaurar_gastos_futuros(str(borrada["id"]), user_id)
        if accion == "restaurar":
            return True
        serie = await svc.serie_por_source_ref(group_id, ledger_ref, user_id)
        activa = serie["primera_activa"]
    if abs(float(serie["amount"]) - monto_total) >= 0.005:
        raise HTTPException(
            status_code=409,
            detail="Este gasto se compartió en cuotas: cambiá el monto desde Compartido.")
    parte = (serie.get("splits") or {}).get(compartido_con)
    if parte is not None and abs(float(parte) - float(valor_compartido)) < 0.005:
        return True
    if not activa:
        raise HTTPException(
            status_code=409,
            detail="Todas las cuotas de este gasto están en meses cerrados; no se puede cambiar el reparto.")
    splits = {user_id: monto_total - float(valor_compartido), compartido_con: float(valor_compartido)}
    mov = {"monto": monto_total, "modo": "exacto", "splits": splits,
           "pagado_por": user_id, "participantes": [user_id, compartido_con]}
    versiones = await svc.obtener_versiones_gastos_futuros(str(activa["id"]), user_id)
    try:
        await svc.editar_gastos_futuros(
            expense_id=str(activa["id"]), user_id=user_id, versiones_esperadas=versiones,
            descripcion_base=re.sub(r"\s*\(\d+/\d+\)\s*$", "", activa["description"]),
            categoria=activa["category"] or categoria, moneda=activa["currency"], monto=monto_total,
            occurred_on=activa["occurred_on"], pagado_por_user_id=user_id,
            participantes_user_ids=[user_id, compartido_con], modo="exacto",
            splits_por_user_id=_splits_por_user_id(mov), splits_persona=splits,
        )
    except ConflictoVersion:
        raise HTTPException(status_code=409, detail="Las cuotas cambiaron en otra cuenta. Recargá y reintentá.")
    return True


async def sincronizar_gasto_manual(
    *, user_id: str, source_ref: str, compartido_con_anterior: Optional[str],
    compartido_con: Optional[str], descripcion: str, categoria: str,
    monto_total: float, valor_compartido: Optional[float], fecha: date,
    papelera: Optional[bool] = None, conservar_periodo: bool = False,
    periodo_nuevo: Optional[str] = None,
) -> None:
    """`conservar_periodo`: gasto de tarjeta, cuyo período del ledger sale de
    la fecha real del consumo y no del mes del resumen que guarda la
    transacción personal -- editar otro campo no debe moverlo.
    Mantiene el gasto manual personal y su deuda del ledger correlacionados.

    Bug real encontrado al auditar el diff (23-sep-26): la versión original
    archivaba la deuda DOS VECES al sacar el compartido -- una vez acá abajo
    por "cambió de contraparte" y otra por el chequeo redundante
    `compartido_con is None` en el bloque siguiente, sobre el mismo group_id
    (via el fallback `compartido_con or compartido_con_anterior`). Cuando el
    compartido se saca por completo, ya no queda ninguna contraparte nueva
    con la que sincronizar -- se retorna apenas se archiva la deuda vieja."""
    ledger_ref = source_ref_ledger_para_transaccion(source_ref)
    # Auditoría 12-dic-26 (rendimiento): la misma contraparte se resolvía
    # hasta 3 veces (4 consultas cada una). Se reusa solo dentro de esta
    # operación; las escrituras vuelven a validar integrantes y bloquean el grupo.
    contextos: dict[str, tuple[str, dict[str, str], dict[str, str]]] = {}

    async def _contexto_local(contraparte: str):
        if contraparte not in contextos:
            contextos[contraparte] = await _contexto(user_id, contraparte)
        return contextos[contraparte]

    async def _armar_y_validar(group_id_destino: str, personas: dict[str, str]) -> dict:
        participantes = [user_id, compartido_con]
        mov = {
            "descripcion": descripcion, "categoria": categoria, "monto": monto_total,
            "pagado_por": user_id, "participantes": participantes, "modo": "exacto",
            "splits": {user_id: monto_total - float(valor_compartido), compartido_con: float(valor_compartido)},
        }
        error = validar_gasto(mov, await _integrantes_activos(group_id_destino, user_id, personas))
        if error:
            raise HTTPException(status_code=422, detail=error)
        return mov

    try:
        if compartido_con_anterior and compartido_con_anterior != compartido_con:
            group_id, _, _ = await _contexto_local(compartido_con_anterior)
            if compartido_con and papelera is None:
                # Un 422 es determinista: validar ANTES de archivar la deuda
                # vieja, o quedaría archivada sin reemplazo y reintentar no lo arregla.
                nuevo_group, personas_nuevo, _ = await _contexto_local(compartido_con)
                await _armar_y_validar(nuevo_group, personas_nuevo)
            if conservar_periodo and compartido_con:
                # La deuda nueva hereda la fecha REAL de la vieja (no el mes
                # del resumen); se valida el cierre ANTES de archivar la vieja.
                vieja = await _svc().fecha_de_gasto_por_source_ref(group_id, ledger_ref, user_id)
                if vieja:
                    fecha, periodo_viejo = vieja
                    periodo_nuevo = periodo_viejo or fecha_a_periodo(fecha)
                    nuevo_group, _, _ = await _contexto_local(compartido_con)
                    if await _svc().existe_cierre_activo(
                            nuevo_group, periodo_nuevo, "ARS", user_id):
                        raise HTTPException(
                            status_code=409, detail="Ese periodo ya esta cerrado, no se puede modificar")
            archivado = await _svc().marcar_papelera_gasto_por_source_ref(
                group_id, ledger_ref, user_id)
            if not archivado:
                if compartido_con and papelera is None and await _svc().serie_por_source_ref(
                        group_id, ledger_ref, user_id):
                    raise HTTPException(
                        status_code=409,
                        detail="Este gasto se compartió en cuotas: para pasarlo a otra persona, editalo desde Compartido.")
                if compartido_con or not await _sincronizar_serie(group_id, ledger_ref, user_id, "quitar"):
                    raise HTTPException(status_code=409, detail="No se encontro la deuda compartida original.")
            if not compartido_con:
                return

        if not compartido_con:
            return
        group_id, persona_por_user_id, _ = await _contexto_local(compartido_con)
        if papelera is True:
            if not (await _svc().marcar_papelera_gasto_por_source_ref(group_id, ledger_ref, user_id)
                    or await _sincronizar_serie(group_id, ledger_ref, user_id, "papelera")):
                raise HTTPException(status_code=409, detail="No se encontro la deuda compartida original.")
            return
        if papelera is False:
            if not (await _svc().restaurar_gasto_por_source_ref(group_id, ledger_ref, user_id)
                    or await _sincronizar_serie(group_id, ledger_ref, user_id, "restaurar")):
                raise HTTPException(status_code=409, detail="No se encontro la deuda compartida original.")
            return

        participantes = [user_id, compartido_con]
        mov = await _armar_y_validar(group_id, persona_por_user_id)
        periodo = None if conservar_periodo else fecha_a_periodo(fecha)
        if periodo and await _svc().existe_cierre_activo(group_id, periodo, "ARS", user_id):
            raise HTTPException(status_code=409, detail="Ese periodo ya esta cerrado, no se puede modificar")
        actualizado = await _svc().editar_gasto_por_source_ref(
            group_id=group_id, source_ref=ledger_ref, user_id=user_id,
            descripcion=descripcion, categoria=categoria, moneda="ARS", monto=monto_total,
            occurred_on=None if conservar_periodo else fecha, pagado_por_user_id=user_id,
            participantes_user_ids=participantes, modo="exacto",
            splits_por_user_id=_splits_por_user_id(mov), periodo=periodo,
        )
        if not actualizado:
            # Aceptado en cuotas desde Registros: la deuda es una serie cuyas
            # ocurrencias no llevan este source_ref. Crear un gasto suelto la
            # duplicaba (bug real, 8-dic-26: una cuota contada dos veces en
            # sep-26). Si no cambia la plata (descripción, categoría, fecha),
            # la serie queda como está; si cambia, se edita desde Compartido.
            if await _sincronizar_serie(
                    group_id, ledger_ref, user_id, "editar", compartido_con=compartido_con,
                    monto_total=monto_total, valor_compartido=valor_compartido, categoria=categoria):
                return
            if await _svc().serie_por_source_ref(None, ledger_ref, user_id):
                # La serie existe pero con otra persona (se dejó de compartir y
                # ahora se elige a otra): un alta única perdería las cuotas
                # siguientes (hallazgo Codex 9-dic-26).
                raise HTTPException(
                    status_code=409,
                    detail="Este gasto se compartió en cuotas con otra persona: para pasarlo a alguien más, hacelo desde Compartido.")
            await compartir_movimiento_pendiente(
                user_id=user_id, compartido_con=compartido_con, descripcion=descripcion,
                categoria=categoria, monto_total=monto_total, valor_compartido=float(valor_compartido),
                fecha=fecha, source_ref=ledger_ref, periodo=periodo_nuevo,
            )
    except PeriodoCerradoConcurrente:
        # 24-sep-26 (auditoria post-fix): _gasto_abierto_por_source_ref
        # revalida el cierre bajo el mutex de grupo y levanta esta excepcion
        # en vez de devolver False -- sin este catch quedaba sin capturar y
        # caia en el handler generico de Exception (500 opaco) en vez del
        # 409 legible que ya usan los demas endpoints del ledger.
        raise HTTPException(
            status_code=409,
            detail="Ese período se cerró mientras se sincronizaba -- revisá el cierre antes de reintentar.")


async def _categorias_validas(user_id: str) -> list[str]:
    """fincheck.categories (base + propias) -- mismo criterio que
    _categorias_de en el ledger de Sheets, pero contra Postgres directo
    (las categorías ya viven ahí, migradas en una fase anterior)."""
    await _svc()._ensure_open()
    async with _svc()._pool.connection() as conn, conn.transaction():
        async with conn.cursor() as cur:
            await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
            await cur.execute(
                "SELECT name FROM fincheck.categories WHERE is_base OR user_id = %s", (user_id,)
            )
            return [f["name"] for f in await cur.fetchall()]


def _fecha(texto: str) -> date:
    for patron in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(texto, patron).date()
        except (TypeError, ValueError):
            continue
    raise HTTPException(status_code=422, detail="La fecha debe tener formato AAAA-MM-DD.")


def _proteger_saldo_inicial(fila: dict) -> None:
    origen = str(fila.get("origen") or "").strip().casefold()
    if origen == "saldo_inicial":
        raise HTTPException(status_code=422, detail="El saldo inicial esta protegido.")
    # El carry que crea crear_cierre_con_carry (auditoría 15-nov-26): editarlo
    # o borrarlo a mano cambiaba en silencio una deuda ya cerrada. La única
    # vía es reabrir el cierre (revertir_cierre lo maneja con el mutex).
    if origen == "saldo_favor":
        raise HTTPException(
            status_code=422,
            detail="El saldo trasladado de un cierre esta protegido: reabri el cierre del mes anterior para corregirlo.",
        )


def _splits_por_user_id(mov: dict) -> dict[str, dict]:
    """compute_shares ya resuelve el monto exacto por persona (incluso en
    modo igual/porcentaje, con el redondeo al pagador) -- Postgres exige
    share_amount NOT NULL siempre, así que se precalcula acá antes de
    persistir, no se recalcula del lado de la tabla."""
    shares = compute_shares(mov)
    modo = mov.get("modo") or "igual"
    splits_originales = mov.get("splits") or {}
    salida = {}
    for user_id, monto_share in shares.items():
        salida[user_id] = {
            "amount": monto_share,
            "percentage": splits_originales.get(user_id) if modo == "porcentaje" else None,
        }
    return salida


async def _integrantes_activos(group_id: str, user_id: str, persona_por_user_id: dict[str, str]) -> set[str]:
    miembros = await _svc().miembros(group_id, user_id)
    return {m["user_id"] for m in miembros if m["estado"] == "active"}


def _cierres_a_dicts(cierres_pg: list[dict], persona_por_user_id: dict[str, str]) -> list[dict]:
    """Traduce shared_period_closures (una fila por cierre, con
    counterpart_user_id + closed_by implícito) al shape {periodo,
    persona_a, persona_b, moneda, estado} que espera
    finance.ledger_periodos.resumen_periodos_persona -- ver docstring ahí;
    el par de UUID se ordena para que el lookup sea simétrico."""
    salida = []
    for c in cierres_pg:
        contraparte = str(c["counterpart_user_id"])
        # closed_by no se guarda como persona acá porque no hace falta: el
        # par se arma con CUALQUIER persona del grupo distinta a la
        # contraparte (en un grupo de 2, es determinístico) -- ver nota en
        # resumen_periodos_persona, el "par" es simétrico, no direccional.
        otras_personas = [uid for uid in persona_por_user_id if uid != contraparte]
        persona_a = otras_personas[0] if otras_personas else contraparte
        par = sorted([persona_a, contraparte])
        salida.append({
            "periodo": c["period"], "persona_a": par[0], "persona_b": par[1],
            "moneda": c["currency"], "estado": "activo" if c["reverted_at"] is None else "revertido",
        })
    return salida


def _respuesta_ledger(
    group_id: str, persona_id: str, persona_por_user_id: dict[str, str],
    movs: list[dict], cierres_pg: list[dict],
) -> dict:
    """Construye el contrato HTTP del ledger sin realizar lecturas."""
    activos = [m for m in movs if m["estado"] == "activo"]
    periodos = resumen_periodos_persona(
        activos, persona_id, _cierres_a_dicts(cierres_pg, persona_por_user_id),
    )
    saldos = saldos_abiertos(periodos)
    transferencias = transferencias_persona(saldos, persona_id)
    saldados = clasificar_movimientos_saldados(activos)
    activos = [{**mov, "saldado": saldados.get(mov["id"], False)} for mov in activos]
    return {
        "persona": persona_id,
        "persona_nombre": persona_por_user_id[persona_id],
        "movimientos": [m for m in activos if not m["saldado"]],
        "saldados": [m for m in activos if m["saldado"]],
        "papelera": [m for m in movs if m["estado"] != "activo"],
        "saldos": saldos, "transferencias": transferencias, "periodos": periodos,
        "sincronizados_ahora": [],
    }


def _respuesta_recurrencias(
    group_id: str, persona_por_user_id: dict[str, str], filas: list[dict],
) -> dict:
    """Construye el contrato HTTP de recurrencias sin realizar lecturas."""
    return {"recurrencias": [
        {
            "id": str(f["id"]), "descripcion_base": f["description"], "tipo": f["recurrence_type"],
            "mes_inicio": f.get("start_period"),
            "monto": float(f["amount"]) if f.get("amount") is not None else None,
            "monto_tipo": f.get("amount_type"),
            "moneda": f["currency"], "categoria": f["category"],
            "pagado_por": str(f["paid_by"]),
            "participantes": [str(uid) for uid in f["participant_ids"]],
            "pagado_por_nombre": persona_por_user_id.get(str(f["paid_by"])),
            "participantes_nombres": [persona_por_user_id.get(str(uid)) for uid in f["participant_ids"]],
            "numero_total": f.get("total_occurrences"), "estado": "activa",
        }
        for f in filas
    ]}


@router.get("")
async def ledger(persona: Optional[str] = None, user_id: str = Depends(require_user_id_lectura)):
    t_contexto = time.perf_counter()
    group_id, persona_por_user_id, _ = await _contexto(user_id, persona)
    contexto_ms = (time.perf_counter() - t_contexto) * 1000
    # Perfilado 9-sep-26: movimientos y cierres son lecturas independientes
    # (ninguna depende del resultado de la otra) -- se esperaban una detrás
    # de otra, pagando la latencia cross-region dos veces.
    async def medir(lectura):
        inicio = time.perf_counter()
        resultado = await lectura
        return resultado, (time.perf_counter() - inicio) * 1000

    (movs, movimientos_ms), (cierres_pg, cierres_ms) = await asyncio.gather(
        medir(_svc().listar_movimientos(group_id, user_id, incluir_papelera=True)),
        medir(_svc().listar_cierres(group_id, user_id)),
    )
    t_procesamiento = time.perf_counter()
    respuesta = _respuesta_ledger(group_id, user_id, persona_por_user_id, movs, cierres_pg)
    procesamiento_ms = (time.perf_counter() - t_procesamiento) * 1000
    logger.info(
        "ledger_timing contexto=%.2fms movimientos=%.2fms cierres=%.2fms "
        "procesamiento=%.2fms gastos=%d pagos=%d cierres_count=%d periodos=%d pool=%s",
        contexto_ms, movimientos_ms, cierres_ms, procesamiento_ms,
        sum(not m.get("es_pago", False) for m in movs),
        sum(bool(m.get("es_pago", False)) for m in movs),
        len(cierres_pg), len(respuesta["periodos"]), _svc().pool_stats(),
    )
    return respuesta


@router.get("/compartido")
async def ledger_compartido(user_id: str = Depends(require_user_id_lectura)):
    inicio = time.perf_counter()
    t_carga = time.perf_counter()
    snapshot = await _svc().cargar_compartido_completo(user_id)
    carga_ms = (time.perf_counter() - t_carga) * 1000
    t_procesamiento = time.perf_counter()
    por_persona = {}
    for relacion in snapshot["relaciones"]:
        contraparte_id = relacion["user_id"]
        try:
            group_id = relacion["group_id"]
            datos = snapshot["por_group_id"][group_id]
            por_persona[contraparte_id] = {
                "ledger": _respuesta_ledger(
                    group_id, user_id, datos["persona_por_user_id"],
                    datos["movimientos"], datos["cierres"],
                ),
                "recurrencias": _respuesta_recurrencias(
                    group_id, datos["persona_por_user_id"], datos["recurrencias"],
                )["recurrencias"],
            }
        except Exception as exc:
            logger.exception("No se pudo construir Compartido para group_id=%s", relacion.get("group_id"))
            por_persona[contraparte_id] = {"error": str(exc) or exc.__class__.__name__}
    procesamiento_ms = (time.perf_counter() - t_procesamiento) * 1000
    logger.info(
        "compartido_timing carga=%.2fms procesamiento=%.2fms total=%.2fms relaciones=%d pool=%s",
        carga_ms, procesamiento_ms, (time.perf_counter() - inicio) * 1000,
        len(snapshot["relaciones"]), _svc().pool_stats(),
    )
    return {"relaciones": snapshot["relaciones"], "por_persona": por_persona}


@router.get("/integrantes")
async def ledger_integrantes(persona: Optional[str] = None, user_id: str = Depends(require_user_id_lectura)):
    group_id, _, _ = await _contexto(user_id, persona)
    miembros = await _svc().miembros(group_id, user_id)
    return {"integrantes": [{"user_id": m["user_id"], "full_name": m["full_name"], "first_name": m["first_name"],
                              "nombre": m["full_name"],
                              "estado": "activo" if m["estado"] == "active" else "archivado",
                              "claimed": m["claimed"], "expected_email": m["expected_email"]}
                             for m in miembros]}


@router.get("/relaciones")
async def ledger_relaciones(user_id: str = Depends(require_user_id_lectura)):
    return {"relaciones": await _svc().listar_relaciones(user_id)}


@router.get("/sincronizaciones")
async def ledger_sincronizaciones(user_id: str = Depends(require_user_id_lectura)):
    return {"sincronizaciones_pendientes": []}


@router.post("/gastos")
async def ledger_crear_gasto(
    g: LedgerGastoNuevo, persona: Optional[str] = None, user_id: str = Depends(require_user_id),
):
    group_id, persona_por_user_id, _ = await _contexto(user_id, persona)
    fecha = _fecha(g.fecha)
    periodo = fecha_a_periodo(fecha)
    moneda = g.moneda.upper()
    cierre_activo, categorias_validas, activos = await asyncio.gather(
        _svc().existe_cierre_activo(group_id, periodo, moneda, user_id),
        _categorias_validas(user_id),
        _integrantes_activos(group_id, user_id, persona_por_user_id),
    )
    if cierre_activo:
        raise HTTPException(
            status_code=409, detail="Ese periodo ya esta cerrado, no se puede modificar")
    mov = {
        "descripcion": g.descripcion.strip(), "categoria": g.categoria.strip(), "monto": g.monto,
        "moneda": moneda, "pagado_por": g.pagado_por, "participantes": g.participantes,
        "modo": g.modo, "splits": g.splits, "es_pago": False,
    }
    if user_id not in {g.pagado_por, *g.participantes}:
        raise HTTPException(status_code=403, detail="Sólo podés cargar gastos donde participás.")
    if g.categoria.strip() not in categorias_validas:
        raise HTTPException(status_code=422, detail=f"Categoría '{g.categoria}' no reconocida.")
    error = validar_gasto(mov, activos)
    if error:
        raise HTTPException(status_code=422, detail=error)

    pagado_por_uid = g.pagado_por
    participantes_uids = g.participantes
    try:
        expense_id = await _svc().crear_gasto(
            group_id=group_id, user_id=user_id, descripcion=mov["descripcion"], categoria=mov["categoria"],
            moneda=mov["moneda"], monto=mov["monto"], occurred_on=fecha, pagado_por_user_id=pagado_por_uid,
            participantes_user_ids=participantes_uids, modo=g.modo,
            splits_por_user_id=_splits_por_user_id(mov),
            periodo=periodo, origen="webapp",
        )
    except BloqueoGrupoTimeout:
        raise HTTPException(status_code=503, detail="El grupo esta ocupado. Reintenta en unos segundos.")
    return {"id": expense_id, "descripcion": mov["descripcion"], "monto": mov["monto"],
            "sincronizaciones_pendientes": []}


@router.put("/gastos/{id_mov}")
async def ledger_editar(
    id_mov: str, g: LedgerGastoNuevo, persona: Optional[str] = None,
    user_id: str = Depends(require_user_id),
):
    group_id, persona_por_user_id, _ = await _contexto(user_id, persona)
    fila = await _svc().obtener_gasto(id_mov, user_id)
    if not fila or str(fila["group_id"]) != group_id:
        raise HTTPException(status_code=404, detail=f"No encontré el movimiento '{id_mov}'.")
    _proteger_saldo_inicial(fila)
    if g.alcance not in ("solo", "futuras"):
        raise HTTPException(status_code=422, detail="El alcance debe ser solo o futuras.")
    if fila.get("period") and fila.get("currency"):
        cierre_activo, categorias_validas, activos = await asyncio.gather(
            _svc().existe_cierre_activo(
                group_id, fila["period"], fila["currency"], user_id),
            _categorias_validas(user_id),
            _integrantes_activos(group_id, user_id, persona_por_user_id),
        )
    else:
        cierre_activo = False
        categorias_validas, activos = await asyncio.gather(
            _categorias_validas(user_id),
            _integrantes_activos(group_id, user_id, persona_por_user_id),
        )
    if cierre_activo:
        raise HTTPException(status_code=409, detail="Ese periodo ya esta cerrado, no se puede modificar")
    fecha = _fecha(g.fecha)
    mov = {
        "descripcion": g.descripcion.strip(), "categoria": g.categoria.strip(), "monto": g.monto,
        "moneda": g.moneda.upper(), "pagado_por": g.pagado_por, "participantes": g.participantes,
        "modo": g.modo, "splits": g.splits,
    }
    if g.categoria.strip() not in categorias_validas:
        raise HTTPException(status_code=422, detail=f"Categoría '{g.categoria}' no reconocida.")
    error = validar_gasto(mov, activos)
    if error:
        raise HTTPException(status_code=422, detail=error)
    if user_id not in {g.pagado_por, *g.participantes}:
        raise HTTPException(status_code=422, detail="No podés quitarte de un gasto desde tu propia cuenta.")

    version_esperada = int(g.version) if g.version and g.version.isdigit() else fila["version"]
    try:
        editar_futuras = g.alcance == "futuras" and bool(fila.get("recurrence_id"))
        editar = _svc().editar_gastos_futuros if editar_futuras else _svc().editar_gasto
        kwargs = dict(
            expense_id=id_mov, user_id=user_id,
            categoria=mov["categoria"], moneda=mov["moneda"],
            monto=mov["monto"], occurred_on=fecha, pagado_por_user_id=g.pagado_por,
            participantes_user_ids=g.participantes, modo=g.modo,
            splits_por_user_id=_splits_por_user_id(mov),
        )
        if editar_futuras:
            versiones_esperadas = await _svc().obtener_versiones_gastos_futuros(id_mov, user_id)
            versiones_esperadas[id_mov] = version_esperada
            kwargs["versiones_esperadas"] = versiones_esperadas
            kwargs["descripcion_base"] = re.sub(r"\s*(?:\(\d+/\d+\)|[a-z]{3}-\d{2})\s*$", "", mov["descripcion"], flags=re.I)
            kwargs["splits_persona"] = g.splits if g.modo != "igual" else None
        else:
            kwargs.update(
                version_esperada=version_esperada,
                descripcion=mov["descripcion"],
                periodo=fecha_a_periodo(fecha),
            )
        editados = await editar(**kwargs)
    except ConflictoVersion:
        raise HTTPException(status_code=409, detail="El gasto cambió en la otra cuenta. Recargá antes de guardarlo.")
    except PeriodoCerradoConcurrente:
        raise HTTPException(
            status_code=409,
            detail="Ese período se cerró mientras lo editabas -- revisá el cierre antes de reintentar.")
    return {"ok": True, "id": id_mov, "editados": editados or 1, "sincronizaciones_pendientes": []}


async def _movimiento_modificable(
    id_mov: str, alcance: str, persona: Optional[str], user_id: str,
) -> tuple[dict, bool]:
    """(fila, es_settlement) de un gasto o pago que se va a borrar/restaurar,
    con las mismas validaciones de siempre. Las tres lecturas iniciales son
    independientes y van en paralelo (auditoría perf 19-28 nov-26: eran
    secuenciales, ~0,7 s por viaje a Supabase)."""
    (group_id, _, _), gasto, settlement = await asyncio.gather(
        _contexto(user_id, persona),
        _svc().obtener_gasto(id_mov, user_id),
        _svc().obtener_settlement(id_mov, user_id),
    )
    fila = gasto or settlement
    es_settlement = not gasto and bool(settlement)
    if not fila or str(fila["group_id"]) != group_id:
        raise HTTPException(status_code=404, detail=f"No encontré el movimiento '{id_mov}'.")
    _proteger_saldo_inicial(fila)
    if alcance not in ("solo", "futuras"):
        raise HTTPException(status_code=422, detail="El alcance debe ser solo o futuras.")
    if es_settlement and alcance != "solo":
        raise HTTPException(status_code=422, detail="Los pagos no admiten alcance futuras.")
    if fila.get("period") and fila.get("currency") and await _svc().existe_cierre_activo(
        group_id, fila["period"], fila["currency"], user_id,
    ):
        raise HTTPException(status_code=409, detail="Ese periodo ya esta cerrado, no se puede modificar")
    return fila, es_settlement


@router.delete("/gastos/{id_mov}")
async def ledger_eliminar(
    id_mov: str, alcance: str = "solo", persona: Optional[str] = None,
    user_id: str = Depends(require_user_id),
):
    fila, es_settlement = await _movimiento_modificable(id_mov, alcance, persona, user_id)
    try:
        if es_settlement:
            await _svc().marcar_papelera_settlement(id_mov, user_id)
            eliminados = 1
        elif alcance == "futuras" and fila.get("recurrence_id"):
            eliminados = await _svc().marcar_papelera_gastos_futuros(id_mov, user_id)
        else:
            await _svc().marcar_papelera_gasto(id_mov, user_id)
            eliminados = 1
    except PeriodoCerradoConcurrente:
        raise HTTPException(
            status_code=409,
            detail="Ese período se cerró justo ahora -- revisá el cierre antes de reintentar.")
    return {"ok": True, "id": id_mov, "eliminados": eliminados, "sincronizaciones_pendientes": []}


@router.post("/gastos/{id_mov}/restaurar")
async def ledger_restaurar(
    id_mov: str, alcance: str = "solo", persona: Optional[str] = None,
    user_id: str = Depends(require_user_id),
):
    fila, es_settlement = await _movimiento_modificable(id_mov, alcance, persona, user_id)
    try:
        if es_settlement:
            await _svc().restaurar_settlement(id_mov, user_id)
            restaurados = 1
        elif alcance == "futuras" and fila.get("recurrence_id"):
            restaurados = await _svc().restaurar_gastos_futuros(id_mov, user_id)
        else:
            await _svc().restaurar_gasto(id_mov, user_id)
            restaurados = 1
    except PeriodoCerradoConcurrente:
        raise HTTPException(
            status_code=409,
            detail="Ese período se cerró justo ahora -- revisá el cierre antes de reintentar.")
    return {"ok": True, "id": id_mov, "restaurados": restaurados, "sincronizaciones_pendientes": []}


@router.post("/liquidar")
async def ledger_liquidar(
    p: LedgerLiquidacion, persona: Optional[str] = None, user_id: str = Depends(require_user_id),
):
    if p.de == p.a:
        raise HTTPException(status_code=422, detail="Una persona no puede pagarse a sí misma.")
    if p.monto <= 0:
        raise HTTPException(status_code=422, detail="El importe debe ser mayor a 0.")
    group_id, persona_por_user_id, _ = await _contexto(user_id, persona)
    if user_id not in {p.de, p.a}:
        raise HTTPException(status_code=403, detail="Sólo podés registrar pagos donde participás.")
    activos = await _integrantes_activos(group_id, user_id, persona_por_user_id)
    if p.de not in activos or p.a not in activos:
        raise HTTPException(status_code=422, detail="El pago requiere integrantes activos.")
    idempotency_key = (p.idempotency_key or "").strip()
    if not idempotency_key:
        raise HTTPException(status_code=422, detail="Falta la clave de idempotencia del pago.")
    fecha = _fecha(p.fecha)
    paid_by_user_id = p.de
    paid_to_user_id = p.a
    try:
        pagos = await _svc().obtener_pago_idempotente(
            group_id=group_id, user_id=user_id, idempotency_key=idempotency_key,
            paid_by_user_id=paid_by_user_id, paid_to_user_id=paid_to_user_id,
            amount=p.monto, currency=p.moneda.upper(), occurred_on=fecha,
        )
    except ConflictoIdempotencia:
        raise HTTPException(
            status_code=409,
            detail="La clave de idempotencia ya pertenece a otro pago.",
        )
    if pagos:
        return {
            "pagos": pagos, "de": p.de, "a": p.a, "monto": p.monto,
            "moneda": p.moneda.upper(), "periodo": pagos[0]["periodo"],
            "sincronizaciones_pendientes": [],
        }

    movs, cierres_pg = await asyncio.gather(
        _svc().listar_movimientos(group_id, user_id, incluir_papelera=False),
        _svc().listar_cierres(group_id, user_id),
    )
    resumen = resumen_periodos_persona(movs, p.a, _cierres_a_dicts(cierres_pg, persona_por_user_id))
    periodos_abiertos = sorted(
        [r for r in resumen if r["persona"] == p.de
         and r["moneda"] == p.moneda.upper() and not r["cerrado"] and float(r["saldo"]) >= 0.005],
        key=lambda r: periodo_a_fecha(r["periodo"]),
    )
    deuda_pendiente = sum(float(r["saldo"]) for r in periodos_abiertos)
    if p.monto > deuda_pendiente + 0.005 and not p.confirmar_excedente:
        raise HTTPException(status_code=409, detail={
            "codigo": "pago_supera_saldo", "saldo": deuda_pendiente, "excedente": p.monto - deuda_pendiente,
        })
    partes = [
        {"periodo": parte["periodo"] or periodo_actual(), "monto": parte["monto"]}
        for parte in repartir_por_periodo(periodos_abiertos, p.monto)
    ]
    # Excedente (18-sep-26, auditoria cruzada, bug real): el remanente que
    # no cubre ningun periodo_abierto conocido cae en periodo_actual() sin
    # pasar por el filtro "not cerrado" de periodos_abiertos -- si ese
    # periodo ya esta cerrado para esta contraparte/moneda, el settlement
    # se colaba igual. Solo hace falta chequear los periodos nuevos que
    # repartir_por_periodo agrego (el propio periodos_abiertos ya viene
    # filtrado por cierre desde resumen_periodos_persona).
    periodos_conocidos = {r["periodo"] for r in periodos_abiertos}
    periodos_nuevos = {parte["periodo"] for parte in partes} - periodos_conocidos
    if periodos_nuevos:
        cierres_nuevos = await asyncio.gather(*(
            _svc().existe_cierre_activo(group_id, periodo, p.moneda.upper(), user_id)
            for periodo in periodos_nuevos
        ))
        if any(cierres_nuevos):
            raise HTTPException(
                status_code=409, detail="Ese periodo ya esta cerrado, no se puede modificar")
    try:
        pagos = await _svc().crear_settlements(
            group_id=group_id, user_id=user_id, paid_by_user_id=paid_by_user_id,
            paid_to_user_id=paid_to_user_id, currency=p.moneda.upper(),
            occurred_on=fecha, partes=partes, idempotency_key=idempotency_key,
        )
    except ConflictoIdempotencia:
        raise HTTPException(
            status_code=409,
            detail="La clave de idempotencia ya pertenece a otro pago.",
        )
    except PeriodoCerradoConcurrente:
        raise HTTPException(
            status_code=409,
            detail="Ese período se cerró justo ahora -- revisá el cierre antes de reintentar.")
    except BloqueoGrupoTimeout:
        raise HTTPException(status_code=503, detail="El grupo esta ocupado. Reintenta en unos segundos.")
    return {"pagos": pagos, "de": p.de, "a": p.a, "monto": p.monto, "moneda": p.moneda.upper(),
            "periodo": pagos[0]["periodo"] if pagos else periodo_actual(),
            "sincronizaciones_pendientes": []}


@router.post("/cierres")
async def ledger_cerrar_mes(
    body: LedgerCierreMes, persona: Optional[str] = None, user_id: str = Depends(require_user_id),
):
    group_id, persona_por_user_id, _ = await _contexto(user_id, persona)
    actor = user_id
    if actor == body.persona:
        raise HTTPException(status_code=422, detail="Elegí una contraparte válida.")
    counterpart_uid = body.persona if body.persona in persona_por_user_id else None
    if not counterpart_uid:
        raise HTTPException(status_code=422, detail="La persona no pertenece al perfil seleccionado.")
    try:
        if periodo_a_fecha(body.periodo) > periodo_a_fecha(periodo_actual()):
            raise HTTPException(status_code=422, detail="No se puede cerrar un mes futuro.")
    except ValueError:
        raise HTTPException(status_code=422, detail="El período debe tener formato mmm-aa.")

    try:
        _, _, saldo = await _svc().crear_cierre_con_carry(
            group_id=group_id, user_id=user_id, currency=body.moneda.upper(),
            counterpart_user_id=counterpart_uid, period=body.periodo,
        )
        saldo_favor = abs(float(saldo)) if abs(float(saldo)) >= 0.005 else 0
    except CierreActivoExistente:
        raise HTTPException(status_code=409, detail="Ese período ya tiene un cierre activo.")
    except CierrePeriodoSiguienteCerrado:
        raise HTTPException(
            status_code=409,
            detail=f"El mes siguiente ({sumar_periodo(body.periodo, 1)}) ya está cerrado -- "
                   "cerrá los meses en orden cronológico.")
    except SinGastosParaCerrar:
        raise HTTPException(status_code=409, detail="No hay gastos para cerrar en ese mes.")
    except BloqueoGrupoTimeout:
        raise HTTPException(status_code=503, detail="El grupo esta ocupado. Reintenta en unos segundos.")
    return {"ok": True, "periodo": body.periodo, "saldo_a_favor": saldo_favor,
            "periodo_siguiente": sumar_periodo(body.periodo, 1) if saldo_favor else None}


@router.post("/cierres/revertir")
async def ledger_cerrar_mes_revertir(
    body: LedgerCierreMes, persona: Optional[str] = None, user_id: str = Depends(require_user_id),
):
    group_id, persona_por_user_id, _ = await _contexto(user_id, persona)
    actor = user_id
    if actor == body.persona:
        raise HTTPException(status_code=422, detail="Elegí una contraparte válida.")
    contraparte_uid = body.persona if body.persona in persona_por_user_id else None
    if not contraparte_uid:
        raise HTTPException(status_code=422, detail="La persona no pertenece al perfil seleccionado.")
    cierres = await _svc().listar_cierres(group_id, user_id)
    # El cierre puede haberlo hecho la contraparte (entonces yo soy su
    # counterpart_user_id): es el mismo cierre del par, también se reabre.
    cierres_coincidentes = [
        c for c in cierres
        if contraparte_uid in (str(c["counterpart_user_id"]), str(c.get("closed_by")))
        and c["period"] == body.periodo and c["currency"] == body.moneda.upper()
    ]
    if not cierres_coincidentes:
        raise HTTPException(status_code=404, detail="No encontré ese cierre.")
    cierre = next((c for c in cierres_coincidentes if c["reverted_at"] is None), None)
    if not cierre:
        raise HTTPException(status_code=409, detail="Ese cierre ya fue revertido.")
    try:
        carry_id = await _svc().revertir_cierre(str(cierre["id"]), user_id, group_id)
    except CierrePeriodoSiguienteCerrado:
        raise HTTPException(
            status_code=409,
            detail=f"El mes siguiente ({sumar_periodo(body.periodo, 1)}) está cerrado y ya "
                   "incluye el saldo trasladado -- reabrilo primero.")
    except BloqueoGrupoTimeout:
        raise HTTPException(status_code=503, detail="El grupo esta ocupado. Reintenta en unos segundos.")
    return {"ok": True, "periodo": body.periodo, "carry_eliminado": bool(carry_id)}


@router.get("/recurrencias")
async def ledger_recurrencias(persona: Optional[str] = None, user_id: str = Depends(require_user_id_lectura)):
    t_contexto = time.perf_counter()
    group_id, persona_por_user_id, _ = await _contexto(user_id, persona)
    contexto_ms = (time.perf_counter() - t_contexto) * 1000
    t_lectura = time.perf_counter()
    filas = await _svc().listar_recurrencias(group_id, user_id)
    logger.info(
        "recurrencias_timing contexto=%.2fms lectura=%.2fms filas=%d pool=%s",
        contexto_ms, (time.perf_counter() - t_lectura) * 1000, len(filas), _svc().pool_stats(),
    )
    return _respuesta_recurrencias(group_id, persona_por_user_id, filas)


@router.post("/recurrencias")
async def ledger_crear_recurrencia(
    g: LedgerRecurrenciaNueva, persona: Optional[str] = None,
    user_id: str = Depends(require_user_id),
):
    group_id, persona_por_user_id, _ = await _contexto(user_id, persona)
    if g.tipo not in ("fija", "mensual"):
        raise HTTPException(status_code=422, detail="La recurrencia debe ser fija o mensual.")
    if g.monto_tipo not in ("cuota", "total"):
        raise HTTPException(status_code=422, detail="El tipo de importe debe ser cuota o total.")
    if g.tipo == "fija" and (g.cantidad is None or g.cantidad < 1):
        raise HTTPException(status_code=422, detail="Indicá una cantidad de cuotas válida.")
    if g.tipo == "fija" and g.numero_total is not None:
        ultima_cuota = g.numero_inicial + g.cantidad - 1
        if ultima_cuota > g.numero_total:
            raise HTTPException(
                status_code=422,
                detail=f"La cuota {ultima_cuota} supera el total declarado ({g.numero_total}).",
            )
    try:
        periodo_a_fecha(g.mes_inicio)
    except (ValueError, TypeError):
        raise HTTPException(status_code=422, detail="El mes inicial debe tener formato mmm-aa.")
    if user_id not in {g.pagado_por, *g.participantes}:
        raise HTTPException(status_code=403, detail="Sólo podés crear recurrencias donde participás.")

    categorias_validas, activos = await asyncio.gather(
        _categorias_validas(user_id),
        _integrantes_activos(group_id, user_id, persona_por_user_id),
    )
    if g.categoria.strip() not in categorias_validas:
        raise HTTPException(status_code=422, detail=f"Categoría '{g.categoria}' no reconocida.")

    serie = {
        "id": "tmp", "tipo": g.tipo, "descripcion_base": g.descripcion.strip(),
        "mes_inicio": g.mes_inicio.strip().lower(), "cantidad": g.cantidad if g.tipo == "fija" else None,
        "monto": g.monto, "monto_tipo": g.monto_tipo, "categoria": g.categoria.strip(),
        "pagado_por": g.pagado_por, "participantes": g.participantes, "modo": g.modo, "splits": g.splits,
        "numero_inicial": g.numero_inicial, "numero_total": g.numero_total,
    }

    def _splits_de_ocurrencia(monto_ocurrencia: float) -> dict:
        # monto_tipo="total" divide g.monto entre las cuotas (importes_cuotas)
        # -- en modo "exacto" los splits entrados suman al TOTAL, no al monto
        # de una cuota sola, así que hay que reescalarlos igual que al monto
        # (ver escalar_splits_exacto) o validar_gasto los rechaza siempre que
        # cantidad > 1. "igual"/"porcentaje" no dependen del monto absoluto.
        if g.modo == "exacto" and g.monto_tipo == "total":
            return escalar_splits_exacto(g.splits, g.monto, monto_ocurrencia)
        return g.splits

    ocurrencias = crear_ocurrencias(serie)
    for oc in ocurrencias:
        mov = {"descripcion": oc["descripcion"], "categoria": serie["categoria"], "monto": oc["monto"],
               "pagado_por": g.pagado_por, "participantes": g.participantes, "modo": g.modo,
               "splits": _splits_de_ocurrencia(oc["monto"])}
        error = validar_gasto(mov, activos)
        if error:
            raise HTTPException(status_code=422, detail=error)

    gastos = []
    for oc in ocurrencias:
        mov = {"descripcion": oc["descripcion"], "categoria": serie["categoria"], "monto": oc["monto"],
               "pagado_por": g.pagado_por, "participantes": g.participantes, "modo": g.modo,
               "splits": _splits_de_ocurrencia(oc["monto"])}
        gastos.append({
            "descripcion": oc["descripcion"], "monto": oc["monto"],
            "occurred_on": _fecha(fecha_en_periodo(oc["periodo"])), "periodo": oc["periodo"],
            "occurrence_n": oc.get("ocurrencia_n"), "occurrences_total": oc.get("ocurrencias_total"),
            "splits_por_user_id": _splits_por_user_id(mov),
        })
    try:
        resultado = await _svc().crear_recurrencia_con_gastos(
            group_id=group_id, user_id=user_id, descripcion=serie["descripcion_base"], categoria=serie["categoria"],
            moneda=g.moneda.upper(), pagado_por_user_id=g.pagado_por,
            participantes_user_ids=g.participantes, modo=g.modo,
            splits_persona=g.splits if g.modo != "igual" else None, recurrence_type=g.tipo,
            total_occurrences=g.cantidad if g.tipo == "fija" else None,
            amount=g.monto, amount_type=g.monto_tipo, start_period=serie["mes_inicio"],
            gastos=gastos,
        )
    except BloqueoGrupoTimeout:
        raise HTTPException(status_code=503, detail="El grupo esta ocupado. Reintenta en unos segundos.")
    return {"id": resultado["recurrence_id"], "ocurrencias_creadas": len(gastos), "sincronizaciones_pendientes": []}


@router.post("/integrantes")
async def ledger_agregar_integrante(body: LedgerIntegrante, user_id: str = Depends(require_user_id)):
    nombre = body.nombre.strip()
    if not nombre:
        raise HTTPException(status_code=422, detail="El nombre es obligatorio.")
    # Sólo admin puede reservar expected_email -- ver auth.py::es_admin.
    # Cualquier otro usuario puede seguir agregando integrantes SIN
    # expected_email (placeholder sin reclamo por mail, comportamiento de
    # siempre), sólo se restringe reservar el mail de una víctima.
    if body.expected_email and not await es_admin(user_id):
        raise HTTPException(status_code=403, detail="Sólo un administrador puede reservar el mail de un integrante.")
    try:
        persona_id, group_id = await _svc().crear_persona_bilateral(
            user_id, nombre, body.expected_email,
        )
    except EmailIntegranteEnUso:
        raise HTTPException(status_code=409, detail="Ese mail ya está en uso por otra persona.")
    except ConexionIntegranteError as exc:
        raise HTTPException(status_code=409, detail=exc.motivo)
    identidad = presentar_identidad(persona_id, nombre)
    return {"ok": True, **identidad, "nombre": identidad["full_name"],
            "id": identidad["user_id"], "group_id": group_id}


@router.post("/integrantes/{persona_user_id}/archivar")
async def ledger_archivar_integrante(
    persona_user_id: str, persona: Optional[str] = None, user_id: str = Depends(require_user_id),
):
    group_id, persona_por_user_id, _ = await _contexto(user_id, persona)
    if persona_user_id == user_id:
        raise HTTPException(status_code=409, detail="No podés archivar tu propio integrante.")
    if persona_user_id not in persona_por_user_id:
        raise HTTPException(status_code=404, detail=f"No encontré el integrante '{persona_user_id}'.")
    movs, cierres_pg = await asyncio.gather(
        _svc().listar_movimientos(group_id, user_id, incluir_papelera=False),
        _svc().listar_cierres(group_id, user_id),
    )
    saldos = saldos_abiertos(resumen_periodos_persona(
        movs, user_id, _cierres_a_dicts(cierres_pg, persona_por_user_id)))
    pendiente = any(abs(float(por.get(persona_user_id, 0))) > 0.005 for por in saldos.values())
    if pendiente:
        raise HTTPException(status_code=409, detail="No podés archivar a alguien con saldo pendiente.")
    await _svc().archivar_integrante(group_id, persona_user_id, user_id)
    return {"ok": True, "user_id": persona_user_id, "full_name": persona_por_user_id[persona_user_id]}


@router.post("/integrantes/{persona_user_id}/reactivar")
async def ledger_reactivar_integrante(
    persona_user_id: str, persona: Optional[str] = None, user_id: str = Depends(require_user_id),
):
    group_id, persona_por_user_id, _ = await _contexto(user_id, persona)
    if persona_user_id not in persona_por_user_id:
        raise HTTPException(status_code=404, detail=f"No encontré el integrante '{persona_user_id}'.")
    await _svc().reactivar_integrante(group_id, persona_user_id, user_id)
    return {"ok": True, "user_id": persona_user_id, "full_name": persona_por_user_id[persona_user_id]}


@router.patch("/integrantes/{persona_user_id}/email")
async def ledger_asignar_email_integrante(
    persona_user_id: str, body: LedgerIntegranteEmail, persona: Optional[str] = None,
    user_id: str = Depends(require_user_id),
):
    """Completa o cambia el expected_email de un integrante ya creado sólo
    con nombre (0019 lo declaraba opcional "se puede completar después",
    pero nunca hubo un endpoint para hacerlo -- pedido real de Martin,
    26-ago-26). Mismo gate de admin que crear el integrante -- ver
    ledger_agregar_integrante."""
    if not await es_admin(user_id):
        raise HTTPException(status_code=403, detail="Sólo un administrador puede asignar el mail de un integrante.")
    _, persona_por_user_id, _ = await _contexto(user_id, persona)
    if persona_user_id == user_id:
        raise HTTPException(status_code=409, detail="No podés asignarte un mail a vos mismo.")
    if persona_user_id not in persona_por_user_id:
        raise HTTPException(status_code=404, detail=f"No encontré el integrante '{persona_user_id}'.")
    try:
        resultado = await _svc().asignar_email_integrante(
            user_id, persona_user_id, body.expected_email, body.confirmar_conexion,
        )
    except EmailIntegranteEnUso:
        raise HTTPException(status_code=409, detail="Ese mail ya está en uso por otra persona.")
    if resultado["resultado"] == "confirmation_required":
        return {
            "ok": False, "confirmation_required": True,
            "user_id": persona_user_id,
            "full_name": persona_por_user_id[persona_user_id],
            "real_user_id": resultado["real_user_id"],
            "real_name": resultado["real_display_name"],
        }
    return {
        "ok": True, "confirmation_required": False,
        "request_pending": resultado["resultado"] == "request_pending",
        "connection_request_id": resultado["connection_request_id"],
        "user_id": persona_user_id,
        "full_name": persona_por_user_id[persona_user_id],
        "real_name": resultado["real_display_name"],
        "expected_email": body.expected_email if resultado["resultado"] == "updated" else None,
    }


@router.get("/conexiones")
async def ledger_conexiones(user_id: str = Depends(require_user_id)):
    return {"conexiones": await _svc().listar_conexiones(user_id)}


@router.post("/conexiones/{request_id}/aceptar")
async def ledger_aceptar_conexion(request_id: str, user_id: str = Depends(require_user_id)):
    try:
        await _svc().aceptar_conexion(request_id, user_id)
    except ConexionIntegranteError as exc:
        raise HTTPException(
            status_code=409,
            detail=(
                "No se puede conectar automaticamente: "
                f"{exc.motivo}. Contacta a un administrador para revisarlo a mano."
            ),
        )
    return {"ok": True, "status": "accepted"}


@router.post("/conexiones/{request_id}/rechazar")
async def ledger_rechazar_conexion(request_id: str, user_id: str = Depends(require_user_id)):
    try:
        await _svc().rechazar_conexion(request_id, user_id)
    except ConexionIntegranteError as exc:
        raise HTTPException(status_code=409, detail=exc.motivo)
    return {"ok": True, "status": "declined"}


@router.get("/actividad")
async def ledger_actividad(persona: str, user_id: str = Depends(require_user_id_lectura)):
    """Equivalente Postgres de GET /api/ledger/actividad (Sheets, del
    webapp/backend/ledger.py ya retirado) -- misma UX (revertir cualquier alta o
    cierre reciente con una contraparte puntual, no solo el último).

    Simplificación real respecto a la versión Sheets: en vez de leer un
    log de auditoría inmutable (LEDGER_AUDITORIA), esto lee el estado
    ACTUAL de shared_expenses/shared_settlements/shared_period_closures
    y usa `created_at`/`closed_at` como timestamp de "cuándo se dio de
    alta" -- funciona porque editar un gasto no toca `created_at` (solo
    `updated_at`), así que sigue capturando exactamente "alta" y "cierre"
    (nunca "edición"), igual que el docstring de la versión Sheets pide a
    propósito. Pierde la distinción entre "cerrado" y "cerrado y luego
    revertido" como DOS eventos separados (acá es una sola fila mutable,
    no un log) -- se muestra como un único evento con el estado actual."""
    actor = user_id
    if actor == persona:
        raise HTTPException(status_code=422, detail="Elegí una contraparte válida.")
    group_id, persona_por_user_id, _ = await _contexto(user_id, persona)

    movs, cierres = await asyncio.gather(
        _svc().listar_movimientos(group_id, user_id, incluir_papelera=True),
        _svc().listar_cierres(group_id, user_id),
    )
    actividad = []
    for mov in movs:
        personas_mov = {mov["pagado_por"], *mov["participantes"]}
        if persona not in personas_mov or actor not in personas_mov or not mov.get("creado_en"):
            continue
        actividad.append({
            "timestamp": mov["creado_en"],
            "tipo": "pago" if mov["es_pago"] else "gasto",
            "descripcion": mov["descripcion"], "monto": mov["monto"], "moneda": mov["moneda"],
            "revertible": mov["estado"] == "activo",
            "revert": {"tipo": "papelera", "id": mov["id"]},
        })

    for c in cierres:
        if {str(c["counterpart_user_id"]), str(c["closed_by"])} != {persona, actor}:
            continue
        revertido = c["reverted_at"] is not None
        periodo = c["period"]
        actividad.append({
            "timestamp": (c["reverted_at"] or c["closed_at"]).isoformat(),
            "tipo": "cierre_revertido" if revertido else "cierre",
            "descripcion": f"Reabrió {periodo}" if revertido else f"Cerró {periodo}, trasladó a {sumar_periodo(periodo, 1)}",
            "monto": float(c["net_amount"]), "moneda": c["currency"],
            "revertible": not revertido,
            "revert": {"tipo": "cierre", "periodo": periodo, "persona": persona, "moneda": c["currency"]},
        })

    actividad.sort(key=lambda a: a["timestamp"], reverse=True)
    actividad = actividad[:15]
    # El orden ya usó el ISO crudo (compara bien como string) -- recién acá,
    # después de ordenar, se pasa a hora de Argentina para mostrar (ago-20,
    # pedido de Martin). Si se formateara antes, "dd/mm" no ordena
    # cronológicamente y el orden quedaría roto.
    for item in actividad:
        item["timestamp"] = _fmt_ar(datetime.fromisoformat(item["timestamp"]))
    return {"actividad": actividad}
