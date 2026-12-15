# webapp/backend/gastos.py
"""CRUD de gastos/gastos-tc/mails/papelera (H4, auditoría 7/8-sep-26, octava
tajada) -- el bloque más grande que quedaba en main.py después de las 7
tajadas anteriores. Se pudo cortar recién ahora porque _compartido_final
(la única pieza que compartía con aceptar_movimiento, que se queda en
main.py sin corte natural) se movió a servicios.py -- mismo criterio que el
resto de H4. Los helpers de este archivo (_listar_transacciones_pg,
_valor_final_gasto, _actualizar_transaccion_pg, _papelera_transaccion_pg,
_actualizar_compartido_pg, _hoja_mail_de_banco) son exclusivos de estas 16
rutas -- ningún otro endpoint de main.py los llama."""
import asyncio
import logging
import re
import secrets
from datetime import date, timedelta
from types import SimpleNamespace
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException

from config import DATABASE_URL
from finance.utils import norm as _norm, mes_a_serial as _mes_a_serial, limpiar_numero as _limpiar_numero
from services.cambios import push_cambio
from services.payment_rails import payment_rail_desde_medio
from services.shared_ledger_db import _fmt_ar
from services.personal_data_mirror import (
    agregar_palabra_diccionario, actualizar_categoria_diccionario, cargar_diccionario_bot,
)

from webapp.backend.auth import require_auth
from webapp.backend.schemas import GastoNuevo, GastoCreado, ModificarCampo, ModificarCompartido, GastoFila
from webapp.backend.servicios import (
    claude,
    HOJA_GASTOS_APP, HOJA_GASTOS_TC, HOJA_STAGING_POR_BANCO,
    actor_email_personal as _actor_email_personal,
    user_id_postgres as _user_id_postgres,
    listar_categorias_postgres as _listar_categorias_postgres,
    periodo_etiqueta as _periodo_etiqueta,
    monto_con_signo as _monto_con_signo,
    fecha_fila as _fecha_fila,
    compartido_final as _compartido_final,
    _bot_data_fresco,
)

logger = logging.getLogger(__name__)

router = APIRouter()


@router.post("/api/gastos", response_model=GastoCreado)
async def crear_gasto(g: GastoNuevo, _auth: Optional[str] = Depends(require_auth)):
    user_id = _user_id_postgres(_auth)
    identidad = SimpleNamespace(_detected_movements_user_id=user_id)
    categoria = g.categoria
    categorias_validas = await _listar_categorias_postgres(_auth)
    if categoria and categoria not in categorias_validas:
        # CATEGORÍAS lee por igualdad exacta de texto (SUMPRODUCT/SUMIFS, ver
        # skill mapa-hojas) -- una categoría con un typo no rompe la carga,
        # pero desaparece en silencio de los totales de esa hoja.
        raise HTTPException(status_code=422, detail=f"Categoría '{categoria}' no reconocida. Válidas: {categorias_validas}")
    metodo = "manual"
    palabra_candidata = None
    if not categoria:
        diccionario_bot = await cargar_diccionario_bot(user_id)
        resultado = await claude.clasificar_gasto(
            g.descripcion, diccionario_bot=diccionario_bot, sheets_service=identidad)
        metodo = resultado["metodo"]
        palabra_candidata = resultado.get("palabra_candidata")
        if resultado.get("categoria_invalida"):
            # La palabra del diccionario apunta a una categoría propia
            # archivada: el front ofrece reactivarla y reintentar, en vez de
            # guardar el gasto en "Desconocido" en silencio.
            raise HTTPException(
                status_code=422,
                detail={
                    "error": "categoria_archivada",
                    "categoria": resultado["categoria_invalida"],
                    "mensaje": f"La categoría '{resultado['categoria_invalida']}' está archivada.",
                },
            )
        if resultado["categoria"]:
            categoria = resultado["categoria"]
        else:
            # Sin match local: el front debe ofrecerle elegir categoría a
            # mano (mismo caso que la botonera del bot) antes de reintentar
            # este POST con categoria ya seteada.
            raise HTTPException(
                status_code=422,
                detail={
                    "error": "sin_categoria",
                    "palabra_candidata": palabra_candidata,
                    "mensaje": "No reconozco este gasto -- elegí la categoría y reintentá con 'categoria' seteada.",
                },
            )

        if categoria not in categorias_validas:
            # Caso típico: la palabra del diccionario apunta a una categoría
            # propia archivada. El front ofrece reactivarla y reintentar.
            raise HTTPException(
                status_code=422,
                detail={
                    "error": "categoria_archivada",
                    "categoria": categoria,
                    "mensaje": f"Categoría '{categoria}' producida por el clasificador no está activa.",
                },
            )

    valor_compartido_entrada = (
        50 if g.compartido and "compartido_tipo" not in g.model_fields_set
        and "compartido_valor" not in g.model_fields_set else g.compartido_valor
    )
    compartido_tipo, compartido_valor, compartido_con = _compartido_final(
        g.compartido, g.compartido_con, g.compartido_tipo, valor_compartido_entrada,
        _limpiar_numero(g.monto))

    from services.personal_data_db import PersonalDataStore
    monto_final = _limpiar_numero(g.monto)
    try:
        occurred_on = date(1899, 12, 30) + timedelta(
            days=_mes_a_serial(g.mes))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=f"Mes invalido: {g.mes}") from exc
    store = PersonalDataStore(DATABASE_URL)
    try:
        payment_rail = payment_rail_desde_medio(g.medio_pago)
        # Extrae la red de "Tarjeta (X)" sin hardcodear qué X existen --
        # cualquier tarjeta que el usuario ya tenga cargada resuelve sola
        # vía resolver_card_alias (aprendida o por match directo de red),
        # sin necesidad de sumar una entrada acá por cada tarjeta nueva
        # (14-sep-26, auditoría cruzada: "Tarjeta (Amex)" no resolvía nada
        # con el diccionario fijo de 2 entradas de antes).
        _match_tarjeta = re.match(r"^Tarjeta \((.+)\)$", g.medio_pago.strip())
        card_alias = _match_tarjeta.group(1).upper() if _match_tarjeta else None
        category_id, card_id = await asyncio.gather(
            store.resolver_categoria(user_id, categoria),
            store.resolver_card_alias(user_id, card_alias, "BNA")
            if card_alias else asyncio.sleep(0, result=None),
        )
        # idempotency_key (opcional, retrocompatible): sin ella, un
        # source_ref aleatorio nunca puede disparar ON CONFLICT -- un
        # doble-submit (doble click, reintento de red) crea dos gastos
        # idénticos en vez de que el segundo intento actualice el primero.
        source_ref = (
            f"app:{g.idempotency_key.strip()}" if g.idempotency_key and g.idempotency_key.strip()
            else f"app:{secrets.token_hex(16)}"
        )
        resultado = await store.upsert_transaccion_con_resultado(
            user_id=user_id, source="gastos_bot",
            source_ref=source_ref,
            occurred_on=occurred_on,
            description=g.descripcion.strip().capitalize(), monto_con_signo=monto_final,
            category_id=category_id,
            shared_type={"%": "percentage", "$": "amount"}.get(compartido_tipo),
            shared_value=compartido_valor if compartido_tipo in {"%", "$"} else None,
            shared_with_user_id=compartido_con if compartido_tipo in {"%", "$"} else None,
            card_id=card_id, payment_rail=payment_rail,
        )
    finally:
        await store.close()
    fila = resultado.transaction_id

    # /deshacer (13-sep-26, hallazgo de auditoría: "Cargar gasto" nunca
    # empujaba una entrada de undo, a diferencia de aceptar_movimiento) --
    # mismo tipo "gasto_bot" que ya sabe archivar services/undo.py, sin
    # inventar uno nuevo. resultado.insertado (RETURNING xmax=0) evita una
    # segunda entrada si un reintento con el mismo idempotency_key vuelve a
    # pasar por acá y el upsert solo pisa la fila ya existente.
    #
    # advertencia, no 500 (14-sep-26, auditoría cruzada -- residual del
    # hallazgo del 13-sep-26: el gasto YA está guardado arriba; si este
    # push_cambio falla, devolver error dejaría al usuario creyendo que
    # nada se cargó. Best-effort a propósito, sin reconciliación en
    # background: un reintento con el mismo idempotency_key no vuelve a
    # intentar este push (resultado.insertado da False la segunda vez),
    # así que ese gasto puntual puede quedar fuera de /deshacer -- se
    # avisa en vez de ocultarlo.
    #
    # Determinístico, no random (14-oct-26, auditoría cruzada Claude+Codex,
    # mismo bug real ya corregido en aceptar_movimiento -- webapp/backend/
    # main.py, 16-sep-26, auditoría cruzada): token_hex(4) generaba un
    # grupo nuevo en cada intento. Si el primer push_cambio (undo del gasto)
    # tenía éxito pero el segundo (undo de la deuda compartida, más abajo)
    # fallaba, un reintento con el mismo idempotency_key no repite el
    # primer push_cambio (resultado.insertado da False) pero sí el segundo
    # -- con un grupo distinto, las dos entradas de /deshacer quedaban
    # separadas. `fila` (transaction_id) es estable entre reintentos porque
    # el upsert de arriba lo es cuando viene idempotency_key.
    grupo = f"gasto_bot:{fila}" if compartido_con else None
    advertencia = None
    if resultado.insertado:
        try:
            await push_cambio(await _bot_data_fresco(user_id), {
                "tipo": "gasto_bot", "hoja": HOJA_GASTOS_APP,
                "descripcion": g.descripcion.strip().capitalize(), "monto": monto_final,
                "transaction_id": fila,
                "actor_email": _actor_email_personal(_auth),
            }, grupo=grupo)
        except Exception as exc:
            logger.error("No pude registrar el undo del gasto %s: %s", fila, exc)
            advertencia = "El gasto se guardó, pero no quedó en /deshacer."

    # Deuda real compartida (13-sep-26, hallazgo de auditoría: el toggle
    # "¿Es compartido?" de acá solo guardaba shared_type/shared_value en la
    # transacción personal -- datos que solo lee el resumen propio, nunca
    # el saldo real que ve CompartidoCard.jsx (fincheck.shared_expenses).
    # Reusa compartir_movimiento_pendiente, el mismo camino que
    # aceptar_movimiento ya usa para el caso hermano (ver
    # webapp/backend/main.py::_compartir_movimiento_en_ledger) -- evita
    # inventar un segundo mecanismo de deuda compartida.
    #
    # A diferencia de aceptar_movimiento, acá no hay una fila en
    # MOVIMIENTOS DETECTADOS donde guardar un "ledger_pendiente" para
    # reintentar más tarde -- por eso, si el ledger falla, se lo decimos a
    # quien cargó el gasto en vez de devolver éxito en silencio (que es
    # exactamente el bug que esto corrige). Reintentar con el mismo
    # idempotency_key no duplica nada: el upsert de arriba pisa la misma
    # fila y compartir_movimiento_pendiente es idempotente por su propio
    # source_ref.
    if compartido_con:
        from webapp.backend.shared_ledger_pg import compartir_movimiento_pendiente
        try:
            mov_ledger = await compartir_movimiento_pendiente(
                user_id=user_id, compartido_con=compartido_con,
                descripcion=g.descripcion.strip().capitalize(), categoria=categoria,
                monto_total=monto_final, valor_compartido=compartido_valor,
                fecha=occurred_on, recurrencia_tipo="unico",
                source_ref=f"gasto_manual:{source_ref}",
            )
        except HTTPException:
            raise
        except Exception as exc:
            logger.error(
                "No pude compartir el gasto %s con %s en el ledger: %s", fila, compartido_con, exc)
            raise HTTPException(
                status_code=502,
                detail="El gasto se guardó, pero no pude registrar la parte compartida. "
                       "Volvé a cargar el mismo gasto para reintentar -- no se va a duplicar.",
            ) from exc
        if mov_ledger.get("creado_ahora"):
            # advertencia, no 502 (mismo criterio que el push_cambio de
            # arriba): a esta altura el gasto Y la deuda compartida YA
            # están escritos de verdad -- lo único que puede faltar es su
            # registro de undo.
            try:
                await push_cambio(await _bot_data_fresco(user_id), {
                    "tipo": "ledger_mov_pg", "id": mov_ledger["id"], "user_id": user_id,
                    "recurrente": mov_ledger.get("recurrente", False),
                    "primera_expense_id": mov_ledger.get("primera_expense_id"),
                    "descripcion": g.descripcion.strip().capitalize(), "monto": compartido_valor,
                }, grupo=grupo)
            except Exception as exc:
                logger.error(
                    "No pude registrar el undo del ledger %s (gasto %s): %s",
                    mov_ledger["id"], fila, exc)
                # Mensaje distinto según si el undo del gasto (arriba) YA
                # había fallado también (revisión de Codex, 14-sep-26): el
                # texto viejo decía "no quedaron" en plural aunque el undo
                # del gasto personal casi siempre sí se registró bien --
                # solo el de la deuda compartida es el que falta acá.
                advertencia_ledger = "El gasto y la deuda compartida se guardaron, pero la deuda no quedó en /deshacer."
                advertencia = f"{advertencia} {advertencia_ledger}" if advertencia else advertencia_ledger

    # Enseñar el diccionario (ago-11, mismo bug real que ya se corrigió en
    # Registros/transferencias esta sesión): "Cargar gasto" nunca enseñaba
    # nada al elegir categoría para una descripción nueva -- a diferencia
    # de aceptar un movimiento en Registros (sí enseña) o de cargar un
    # gasto por texto libre en Telegram (origen "manual_nueva" en
    # handlers/messages.py, también enseña). Martin tipeaba un comercio
    # nuevo, elegía la categoría, y el mes siguiente volvía a pedírsela --
    # nada de lo cargado desde acá se recordaba nunca.
    palabra = _norm(g.descripcion)
    if palabra:
        diccionario_actual = await cargar_diccionario_bot(user_id)
        if palabra not in diccionario_actual:
            await agregar_palabra_diccionario(
                palabra, categoria, _actor_email_personal(_auth))
        elif diccionario_actual[palabra] != categoria:
            await actualizar_categoria_diccionario(
                palabra, categoria, _actor_email_personal(_auth))

    return GastoCreado(
        fila=fila, monto=monto_final, categoria=categoria, metodo=metodo,
        palabra_candidata=palabra_candidata, compartido_valor_final=compartido_valor,
        advertencia=advertencia,
    )


@router.get("/api/gastos", response_model=list[GastoFila])
async def listar_gastos(mes: str, _auth: Optional[str] = Depends(require_auth)):
    return await _listar_transacciones_pg(
        _auth, mes, ["gastos_bot", "sheets_gastos_bot"], HOJA_GASTOS_APP)


@router.get("/api/gastos-tc", response_model=list[GastoFila])
async def listar_gastos_tc(mes: str, _auth: Optional[str] = Depends(require_auth)):
    return await _listar_transacciones_pg(
        _auth, mes, ["gastos_tc", "sheets_gastos_tc"], HOJA_GASTOS_TC)


@router.get("/api/mails", response_model=list[GastoFila])
async def listar_mails(mes: str, _auth: Optional[str] = Depends(require_auth)):
    return await _listar_transacciones_pg(
        _auth, mes, ["mails_bna", "mails_santander"], "MAILS")


async def _listar_transacciones_pg(
    actor_email: Optional[str], mes: str, sources: list[str], hoja_default: str,
    *, eliminadas: Optional[bool] = False,
) -> list[dict]:
    from services.personal_data_db import PersonalDataStore

    periodo = date(1899, 12, 30) + timedelta(days=_mes_a_serial(mes))
    store = PersonalDataStore(DATABASE_URL)
    try:
        filas = await store.listar_transacciones(
            _user_id_postgres(actor_email), sources=sources,
            occurred_on=periodo, eliminadas=eliminadas)
    finally:
        await store.close()
    salida = []
    for fila in filas:
        source = str(fila["source"])
        if source == "mails_bna":
            hoja, banco = "MAILS_BNA", "BNA"
        elif source == "mails_santander":
            hoja, banco = "MAILS_SANTANDER", "Santander"
        else:
            hoja, banco = hoja_default, None
        shared_type = {"amount": "$", "percentage": "%"}.get(fila.get("shared_type"))
        salida.append(GastoFila(
            fila=str(fila["id"]), hoja=hoja, mes=_periodo_etiqueta(fila["occurred_on"]),
            banco=banco, medio=fila.get("card_etiqueta") or fila.get("network"),
            timestamp=(fila["created_at"].isoformat() if fila.get("created_at") else None),
            descripcion=str(fila["description"]), monto=_monto_con_signo(fila),
            categoria=str(fila.get("category") or ""), compartido_tipo=shared_type,
            compartido_valor=(float(fila["shared_value"]) if fila.get("shared_value") is not None else None),
            compartido_con=(str(fila["shared_with_user_id"]) if fila.get("shared_with_user_id") else None),
            eliminado_en=_fmt_ar(fila.get("deleted_at")),
            fecha=_fecha_fila(fila), en_cuotas=bool(fila.get("es_compra_cuotas") or fila.get("tiene_plan_cuotas")),
        ).model_dump())
    return salida


@router.get("/api/papelera", response_model=list[GastoFila])
async def listar_papelera(_auth: Optional[str] = Depends(require_auth)):
    from services.personal_data_db import PersonalDataStore

    store = PersonalDataStore(DATABASE_URL)
    try:
        filas = await store.listar_transacciones(
            _user_id_postgres(_auth),
            sources=["gastos_bot", "sheets_gastos_bot", "gastos_tc", "sheets_gastos_tc",
                     "mails_bna", "mails_santander"],
            eliminadas=True)
    finally:
        await store.close()
    salida = []
    for fila in filas:
        source = str(fila["source"])
        # banco (24-nov-26): sin esto Restaurar un mail llamaba a
        # /api/mails/null/... -> 404, y la fila mostraba "Mails (null)".
        hoja, banco = (
            ("MAILS_BNA", "BNA") if source == "mails_bna" else
            ("MAILS_SANTANDER", "Santander") if source == "mails_santander" else
            (HOJA_GASTOS_TC, None) if source in {"gastos_tc", "sheets_gastos_tc"} else
            (HOJA_GASTOS_APP, None)
        )
        salida.append(GastoFila(
            fila=str(fila["id"]), hoja=hoja, banco=banco,
            mes=_periodo_etiqueta(fila["occurred_on"]), medio=fila.get("card_etiqueta") or fila.get("network"),
            descripcion=str(fila["description"]), monto=_monto_con_signo(fila),
            categoria=str(fila.get("category") or ""),
            eliminado_en=_fmt_ar(fila["deleted_at"]),
            reemplazado_por_resumen=bool(fila.get("reemplazado_por_resumen")),
        ).model_dump())
    return salida


COLUMNAS_EDITABLES_GASTO = {"monto": 5, "categoria": 6, "descripcion": 4, "mes": 1, "medio": 2}


def _valor_final_gasto(campo: str, valor: str):
    """Convierte el valor de un PATCH de gasto a lo que realmente va a la
    celda -- monto se limpia a número, mes se convierte a serial (columna A
    SIEMPRE serial, nunca texto, ver mes_a_serial -- si se escribiera
    "sep-26" como texto crudo, Sheets no lo reconoce como fecha y
    comparaciones/fórmulas que dependen de esa columna se rompen en
    silencio). mes_a_serial ya tira ValueError con formato inválido, que el
    exception_handler global traduce a 422 -- no hace falta duplicarlo acá.

    Onboarding Fase 1, lote 2, tajada B1 (9-sep-26): ya no recibe un
    SheetsService -- limpiar_numero/mes_a_serial son cálculo puro (ver
    finance/utils.py), esto desbloquea que los 3 endpoints PATCH que
    llaman a esto suelten Depends(servicios)/USUARIOS_WEBAPP."""
    if campo == "monto":
        # limpiar_numero redondea a entero; "15000.5" (lo que manda el panel
        # de Movimientos) conserva los centavos (hallazgo Codex 9-dic-26).
        texto = str(valor).strip()
        if re.fullmatch(r"-?\d+(\.\d{1,2})?", texto):
            return float(texto)
        return _limpiar_numero(valor)
    if campo == "mes":
        return _mes_a_serial(valor.strip())
    return valor.strip()


# Fuentes cuyo `occurred_on` es el mes de RESUMEN de la tarjeta (bucket de
# pago), no la fecha del consumo. Para un gasto compartido de estas fuentes el
# período del ledger sale de la fecha REAL del consumo (ver
# aceptar_movimiento), así que corregir el mes del resumen no debe mover la
# deuda entre personas. En un gasto manual (gastos_bot) la fecha es una sola y
# el ledger la sigue.
FUENTES_CON_MES_DE_RESUMEN = {"gastos_tc", "sheets_gastos_tc", "mails_bna", "mails_santander"}


async def _actualizar_transaccion_pg(
    actor_email: Optional[str], transaction_id: str, campo: str, valor,
) -> None:
    from services.personal_data_db import PersonalDataStore

    user_id = _user_id_postgres(actor_email)
    store = PersonalDataStore(DATABASE_URL)
    try:
        actual = await store.obtener_transaccion(user_id, transaction_id)
        if not actual:
            raise HTTPException(status_code=404, detail="Transacción no encontrada.")
        if campo == "categoria":
            cambios = {"category_id": await store.resolver_categoria(user_id, str(valor))}
        elif campo == "mes":
            cambios = {"occurred_on": date(1899, 12, 30) + timedelta(days=int(valor))}
            if actual.get("posted_on") and actual.get("source") in {"gastos_bot", "sheets_gastos_bot"}:
                # El día editado a mano era del mes viejo: no debe quedar
                # mostrando una fecha de otro mes (hallazgo Codex 9-dic-26).
                cambios["posted_on"] = None
        elif campo == "fecha":
            # Solo el día de una carga manual: va a posted_on y no mueve el
            # mes (occurred_on), así que no toca totales ni el ledger. En
            # Tarjeta/Mails el día viene del banco.
            if actual.get("source") not in {"gastos_bot", "sheets_gastos_bot"}:
                raise HTTPException(status_code=422, detail="Solo se puede cambiar el día de un gasto cargado a mano.")
            mes = actual["occurred_on"]
            if (valor.year, valor.month) != (mes.year, mes.month):
                raise HTTPException(
                    status_code=422,
                    detail="El día tiene que ser del mismo mes del gasto; para pasarlo a otro mes cambiá el mes.")
            cambios = {"posted_on": valor}
        elif campo == "monto":
            # Bloqueado para compras en cuotas (18-sep-26, auditoría cruzada,
            # bug real): transactions.amount y transaction_installments.amount
            # son independientes (migración 0053) -- editar acá solo tocaba
            # el padre, dejando RESUMEN/proyección/panel de cuotas
            # contabilizando el monto viejo en cada vencimiento para siempre.
            # No hay forma segura de saber si el pedido es "corregir el total
            # visible" o "corregir la cuota mensual" -- mejor bloquear que
            # dejar los dos montos contradictorios en silencio.
            # Plan guardado sin la marca (Fase 5 del PDF no la pone, 35
            # filas reales; hallazgo Codex 9-dic-26) también cuenta.
            if actual and (actual.get("es_compra_cuotas") or actual.get("tiene_plan_cuotas")):
                raise HTTPException(
                    status_code=422,
                    detail="No se puede editar el monto de una compra en cuotas desde acá -- "
                           "afectaría el total pero no el valor de cada cuota.")
            cambios = {"amount": abs(float(valor))}
        elif campo == "descripcion":
            cambios = {"description": str(valor)}
        else:
            raise HTTPException(
                status_code=422, detail=f"Campo '{campo}' no representado en Postgres.")
        cambia_solo_el_mes_del_resumen = campo == "fecha" or (
            campo == "mes" and actual.get("source") in FUENTES_CON_MES_DE_RESUMEN)
        # Sincronizar el ledger ANTES de persistir el cambio personal (mismo
        # criterio que _actualizar_compartido_pg/_papelera_transaccion_pg,
        # 24/26-sep-26): si la sincronizacion falla, `actual` todavia tiene el
        # valor viejo y un reintento recalcula bien -- al reves (como estaba
        # acá), un fallo del ledger dejaba el dato personal ya cambiado y la
        # deuda compartida vieja, sin forma de que un reintento lo detecte
        # (hallazgo real, auditoría de bugs 4-oct-26).
        if (actual.get("shared_with_user_id") and actual.get("source_ref")
                and not cambia_solo_el_mes_del_resumen):
            from webapp.backend.shared_ledger_pg import sincronizar_gasto_manual
            await sincronizar_gasto_manual(
                user_id=user_id, source_ref=actual["source_ref"],
                compartido_con_anterior=str(actual["shared_with_user_id"]),
                compartido_con=str(actual["shared_with_user_id"]),
                descripcion=str(valor) if campo == "descripcion" else actual["description"],
                categoria=(str(valor) if campo == "categoria" else actual["category_name"]),
                monto_total=abs(float(valor)) if campo == "monto" else abs(float(actual["amount"])),
                valor_compartido=float(actual["shared_value"]),
                fecha=cambios.get("occurred_on", actual["occurred_on"]),
                conservar_periodo=actual.get("source") in FUENTES_CON_MES_DE_RESUMEN,
            )
        if not await store.actualizar_transaccion(user_id, transaction_id, **cambios):
            raise HTTPException(status_code=404, detail="Transacción no encontrada.")
    finally:
        await store.close()


async def _papelera_transaccion_pg(
    actor_email: Optional[str], transaction_id: str, *, restaurar: bool = False,
) -> None:
    from services.personal_data_db import PersonalDataStore

    user_id = _user_id_postgres(actor_email)
    store = PersonalDataStore(DATABASE_URL)
    try:
        actual = await store.obtener_transaccion(user_id, transaction_id)
        if not actual:
            raise HTTPException(status_code=404, detail="Transacción no encontrada.")
        if restaurar and actual.get("replaced_by_transaction_id"):
            # Copia del mail que el resumen ya confirmó (migración 0072): el
            # gasto sigue activo en Tarjeta; restaurarla lo contaría dos veces.
            raise HTTPException(
                status_code=409,
                detail="Este mail ya lo confirmó el resumen: el gasto está activo en Tarjeta, no hace falta restaurarlo.")
        if actual.get("shared_with_user_id") and actual.get("source_ref"):
            from webapp.backend.shared_ledger_pg import sincronizar_gasto_manual
            await sincronizar_gasto_manual(
                user_id=user_id, source_ref=actual["source_ref"],
                compartido_con_anterior=str(actual["shared_with_user_id"]),
                compartido_con=str(actual["shared_with_user_id"]),
                descripcion=actual["description"], categoria=actual["category_name"],
                monto_total=abs(float(actual["amount"])), valor_compartido=float(actual["shared_value"]),
                fecha=actual["occurred_on"], papelera=not restaurar,
            )
        if not await store.marcar_papelera_por_id(user_id, transaction_id, restaurar=restaurar):
            raise HTTPException(status_code=404, detail="Transacción no encontrada.")
    finally:
        await store.close()


async def _fecha_real_del_consumo(user_id: str, source_ref: str) -> Optional[tuple[date, Optional[str]]]:
    """(fecha real, período de Compartido) de un gasto aceptado desde
    Registros (`detected:<id>`); None si no hay (PDF, carga vieja) y el
    caller cae a occurred_on. El período es el mes de cierre del resumen
    (None si no se conoce: el ledger usa el mes de la fecha)."""
    if not source_ref.startswith("detected:"):
        return None
    from services.detected_movements_db import DetectedMovementsStore
    from webapp.backend.main import _periodo_compartido_de_movimiento
    from webapp.backend.shared_ledger_pg import _fecha as fecha_ledger
    store = DetectedMovementsStore(DATABASE_URL)
    try:
        mov = await store.leer(user_id, source_ref.removeprefix("detected:"))
    finally:
        await store.close()
    if not mov or not mov.get("fecha_real"):
        return None
    return fecha_ledger(mov["fecha_real"]), await _periodo_compartido_de_movimiento(user_id, mov)


async def _actualizar_compartido_pg(
    actor_email: Optional[str], transaction_id: str, cambio: ModificarCompartido,
) -> tuple[str, float, str]:
    from services.personal_data_db import PersonalDataStore

    user_id = _user_id_postgres(actor_email)
    store = PersonalDataStore(DATABASE_URL)
    try:
        actual = await store.obtener_transaccion(user_id, transaction_id)
        if not actual:
            raise HTTPException(status_code=404, detail="Transacción no encontrada.")
        valor_compartido_entrada = (
            50 if cambio.compartido and "compartido_tipo" not in cambio.model_fields_set
            and "compartido_valor" not in cambio.model_fields_set else cambio.compartido_valor
        )
        tipo, valor, con = _compartido_final(
            cambio.compartido, cambio.compartido_con, cambio.compartido_tipo,
            valor_compartido_entrada, abs(float(actual["amount"])))
        if actual.get("source_ref"):
            from webapp.backend.shared_ledger_pg import sincronizar_gasto_manual
            conservar_periodo = actual.get("source") in FUENTES_CON_MES_DE_RESUMEN
            fecha = actual["occurred_on"]
            periodo_nuevo = None
            if conservar_periodo and con and not actual.get("shared_with_user_id"):
                # Primera vez que se comparte: la deuda se crea ahora, y en un
                # gasto de tarjeta occurred_on es el mes del RESUMEN. Igual que
                # aceptar_movimiento: fecha real del consumo y período = mes en
                # que cierra su resumen (30-nov-26).
                fecha, periodo_nuevo = await _fecha_real_del_consumo(user_id, actual["source_ref"]) or (fecha, None)
            await sincronizar_gasto_manual(
                user_id=user_id, source_ref=actual["source_ref"],
                compartido_con_anterior=(str(actual["shared_with_user_id"])
                                         if actual.get("shared_with_user_id") else None),
                compartido_con=con or None, descripcion=actual["description"],
                categoria=actual["category_name"],
                monto_total=abs(float(actual["amount"])),
                valor_compartido=valor if tipo in {"%", "$"} else None,
                fecha=fecha,
                conservar_periodo=conservar_periodo, periodo_nuevo=periodo_nuevo,
            )
        # La identidad anterior debe seguir persistida hasta que el ledger
        # termine. Si la sincronizacion falla, un reintento aun sabe que grupo
        # archivar; si esta escritura final falla, repetir la sincronizacion es
        # idempotente por source_ref.
        if not await store.actualizar_transaccion(
            user_id, transaction_id,
            shared_type={"%": "percentage", "$": "amount"}.get(tipo),
            shared_value=valor if tipo in {"%", "$"} else None,
            shared_with_user_id=con if tipo in {"%", "$"} else None,
        ):
            raise HTTPException(status_code=404, detail="Transaccion no encontrada.")
        return tipo, valor, con
    finally:
        await store.close()


@router.patch("/api/gastos/{fila}")
async def modificar_gasto(fila: str, cambio: ModificarCampo,
                           _auth: Optional[str] = Depends(require_auth)):
    if cambio.campo == "fecha":
        try:
            dia = date.fromisoformat(str(cambio.valor).strip())
        except ValueError:
            raise HTTPException(status_code=422, detail="Fecha inválida, usá aaaa-mm-dd.")
        await _actualizar_transaccion_pg(_auth, fila, "fecha", dia)
        return {"ok": True, "fila": fila, "campo": "fecha", "valor": dia.isoformat()}
    if cambio.campo not in COLUMNAS_EDITABLES_GASTO:
        raise HTTPException(status_code=422, detail=f"Campo '{cambio.campo}' no editable. Válidos: {list(COLUMNAS_EDITABLES_GASTO)}")
    if cambio.campo == "categoria":
        categorias_validas = await _listar_categorias_postgres(_auth)
        if cambio.valor not in categorias_validas:
            raise HTTPException(status_code=422, detail=f"Categoría '{cambio.valor}' no reconocida. Válidas: {categorias_validas}")
    valor_final = _valor_final_gasto(cambio.campo, cambio.valor)
    await _actualizar_transaccion_pg(_auth, fila, cambio.campo, valor_final)
    return {"ok": True, "fila": fila, "campo": cambio.campo, "valor": valor_final}


@router.delete("/api/gastos/{fila}")
async def eliminar_gasto(fila: str,
                          _auth: Optional[str] = Depends(require_auth)):
    """Manda a Papelera, no borra la fila -- ver marcar_papelera. Antes esto
    era irreversible (ws.delete_rows real); a Dani se le perdió un gasto
    entero así (ago-26) al usarlo para corregir 'Compartido' sin saber que
    no había vuelta atrás. Recuperable desde GET/POST /api/papelera."""
    await _papelera_transaccion_pg(_auth, fila)
    return {"ok": True, "fila": fila}


@router.post("/api/gastos/{fila}/restaurar")
async def restaurar_gasto(fila: str,
                           _auth: Optional[str] = Depends(require_auth)):
    await _papelera_transaccion_pg(_auth, fila, restaurar=True)
    return {"ok": True, "fila": fila}


@router.patch("/api/gastos/{fila}/compartido")
async def modificar_compartido_gasto(fila: str, cambio: ModificarCompartido,
                                      _auth: Optional[str] = Depends(require_auth)):
    """Corrige compartido/con quién/cuánto de un gasto de GASTOS BOT YA
    cargado, en el lugar -- antes la única forma de arreglar un 'No
    compartido' mal tildado era Eliminar + recargar, y Eliminar no deja
    ningún rastro recuperable (no entra al historial de /deshacer). Incidente
    real: a Dani se le perdió un gasto entero así (ago-26). Misma regla que
    crear_gasto (_compartido_final valida contraparte, tipo y valor)."""
    compartido_tipo, compartido_valor, compartido_con = await _actualizar_compartido_pg(
        _auth, fila, cambio)
    return {
        "ok": True, "fila": fila, "compartido_tipo": compartido_tipo,
        "compartido_valor": compartido_valor, "compartido_con": compartido_con,
    }


@router.patch("/api/gastos-tc/{fila}")
async def modificar_gasto_tc(fila: str, cambio: ModificarCampo,
                              _auth: Optional[str] = Depends(require_auth)):
    """Mismas columnas/posiciones que GASTOS BOT (D/E/F, más A para mes) --
    pero acá la fila puede estar referenciada por CUOTAS (si tiene cuotas) o
    reconciliada contra el PDF original. Cambiar monto/categoría/mes no
    rompe esa relación (CUOTAS guarda sus propios metadatos, no lee esta
    fila en vivo), pero Martin pidió explícitamente poder editar esto --
    ver conversación jul-26. mes (ago-10): mismo pedido para corregir a
    mano un consumo mal imputado (ej. cierre de tarjeta) sin tener que
    editar el Sheet directo -- ver auditoría de Mis Finanzas #8."""
    if cambio.campo not in COLUMNAS_EDITABLES_GASTO:
        raise HTTPException(status_code=422, detail=f"Campo '{cambio.campo}' no editable. Válidos: {list(COLUMNAS_EDITABLES_GASTO)}")
    if cambio.campo == "categoria":
        categorias_validas = await _listar_categorias_postgres(_auth)
        if cambio.valor not in categorias_validas:
            raise HTTPException(status_code=422, detail=f"Categoría '{cambio.valor}' no reconocida. Válidas: {categorias_validas}")
    valor_final = _valor_final_gasto(cambio.campo, cambio.valor)
    await _actualizar_transaccion_pg(_auth, fila, cambio.campo, valor_final)
    return {"ok": True, "fila": fila, "campo": cambio.campo, "valor": valor_final}


@router.delete("/api/gastos-tc/{fila}")
async def eliminar_gasto_tc(fila: str,
                             _auth: Optional[str] = Depends(require_auth)):
    """Manda a Papelera, no borra la fila (ver eliminar_gasto). Ojo: esto NO
    toca la fila correspondiente en CUOTAS si el consumo tenía cuotas -- son
    hojas independientes (ver skill mapa-hojas)."""
    await _papelera_transaccion_pg(_auth, fila)
    return {"ok": True, "fila": fila}


@router.post("/api/gastos-tc/{fila}/restaurar")
async def restaurar_gasto_tc(fila: str,
                              _auth: Optional[str] = Depends(require_auth)):
    await _papelera_transaccion_pg(_auth, fila, restaurar=True)
    return {"ok": True, "fila": fila}


COLUMNAS_EDITABLES_MAIL_BNA = {"descripcion": 3, "monto": 4, "mes": 7, "categoria": 8}


def _hoja_mail_de_banco(banco: str) -> str:
    """Resuelve 'BNA'/'SANTANDER' a su hoja de staging real -- ver
    HOJA_STAGING_POR_BANCO. Los 4 endpoints de Mails de abajo aceptan
    `banco` en la URL en vez de asumir siempre MAILS_BNA (Fase 2, ago-18):
    antes de esto, Movimientos no podía distinguir de qué hoja venía cada
    fila para editar/borrar/restaurar la correcta."""
    hoja = HOJA_STAGING_POR_BANCO.get(banco.strip().upper())
    if not hoja:
        raise HTTPException(status_code=404, detail=f"Banco '{banco}' no reconocido.")
    return hoja


@router.patch("/api/mails/{banco}/{fila}")
async def modificar_mail(banco: str, fila: str, cambio: ModificarCampo,
                          _auth: Optional[str] = Depends(require_auth)):
    hoja = _hoja_mail_de_banco(banco)
    if cambio.campo not in COLUMNAS_EDITABLES_MAIL_BNA:
        raise HTTPException(status_code=422, detail=f"Campo '{cambio.campo}' no editable.")
    if cambio.campo == "categoria" and cambio.valor not in await _listar_categorias_postgres(_auth):
        raise HTTPException(status_code=422, detail=f"Categoría '{cambio.valor}' no reconocida.")
    valor_final = _valor_final_gasto(cambio.campo, cambio.valor)
    await _actualizar_transaccion_pg(_auth, fila, cambio.campo, valor_final)
    return {"ok": True, "fila": fila, "campo": cambio.campo, "valor": valor_final}


@router.patch("/api/mails/{banco}/{fila}/compartido")
async def modificar_compartido_mail(banco: str, fila: str, cambio: ModificarCompartido,
                                     _auth: Optional[str] = Depends(require_auth)):
    """Mismo patrón que PATCH /api/gastos/{fila}/compartido -- antes esto
    solo se podía corregir desde el bot (/modificar -> Compartido, ver
    handlers/callbacks.py), la webapp no lo exponía en absoluto."""
    _hoja_mail_de_banco(banco)
    compartido_tipo, compartido_valor, compartido_con = await _actualizar_compartido_pg(
        _auth, fila, cambio)
    return {
        "ok": True, "fila": fila, "compartido_tipo": compartido_tipo,
        "compartido_valor": compartido_valor, "compartido_con": compartido_con,
    }


@router.delete("/api/mails/{banco}/{fila}")
async def eliminar_mail(banco: str, fila: str,
                         _auth: Optional[str] = Depends(require_auth)):
    """Manda a Papelera, mismo criterio que gastos/gastos-tc -- antes solo se
    podía borrar una fila de MAILS_BNA desde /deshacer en el bot."""
    _hoja_mail_de_banco(banco)
    await _papelera_transaccion_pg(_auth, fila)
    return {"ok": True, "fila": fila}


@router.post("/api/mails/{banco}/{fila}/restaurar")
async def restaurar_mail(banco: str, fila: str,
                          _auth: Optional[str] = Depends(require_auth)):
    _hoja_mail_de_banco(banco)
    await _papelera_transaccion_pg(_auth, fila, restaurar=True)
    return {"ok": True, "fila": fila}
