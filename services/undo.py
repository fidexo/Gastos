# services/undo.py
"""Motor de undo unificado para todo lo que push_cambio() registra (gasto,
carga, pago, mail_bna, diccionario), agrupando cambios relacionados (ver
services/cambios.py) para que un solo paso revierta una acción completa
aunque haya generado más de una escritura.

Movido de handlers/deshacer.py (20-oct-26, reducción del bot a único
avisador de consumos): el bot ya no tiene comandos ni botones -- este
motor nunca dependió realmente de Telegram (el parámetro `context` es
duck-typed, la webapp ya lo llamaba pasando un SimpleNamespace(bot_data=...)
en vez de un ContextTypes.DEFAULT_TYPE real, ver webapp/backend/paneles.py).
Es la única fuente de verdad del undo, usada por la webapp
(webapp/backend/main.py, endpoint /api/deshacer)."""
import asyncio
from typing import Any

from finance.utils import esc_md


async def _revertir_cambio(context: Any, ultimo: dict):
    """Revierte UN cambio. Devuelve (ok, mensaje)."""
    from services.cambios import revertir_estado_movimiento_asociado

    sheets_service = context.bot_data["sheets_service"]
    try:
        if ultimo["tipo"] == "carga":
            from services.manual_charges_mirror import guardar_carga_manual

            val_ant = str(ultimo.get("valor_anterior") or "").strip()
            val_ant_clean = sheets_service.limpiar_numero(val_ant) if val_ant not in ["", "0"] else 0
            actor_email = ultimo.get("actor_email")
            if not actor_email or not actor_email.strip():
                raise ValueError(
                    "actor_email es obligatorio para deshacer una carga manual.")
            await guardar_carga_manual(
                ultimo["concepto"], ultimo["mes"],
                val_ant_clean, actor_email, confirmed=True)
            return True, f"{ultimo['concepto'].capitalize()} en `{ultimo['mes']}` restaurado a ${val_ant_clean:,}"

        if ultimo["tipo"] == "gasto_bot":
            from config import DATABASE_URL
            from services.personal_data_db import PersonalDataStore
            from services.shared_ledger_db import resolver_actor_user_id

            actor_email = ultimo.get("actor_email")
            if not actor_email or not actor_email.strip():
                raise ValueError(
                    "actor_email es obligatorio para deshacer un gasto de GASTOS BOT.")
            store = PersonalDataStore(DATABASE_URL)
            try:
                transaction_id = ultimo.get("transaction_id")
                if transaction_id:
                    ok = await store.marcar_papelera_por_id(
                        resolver_actor_user_id(actor_email), transaction_id)
                elif ultimo.get("id_mov"):
                    ok = await store.marcar_papelera_por_external_ref(
                        resolver_actor_user_id(actor_email), "gastos_bot", ultimo["id_mov"])
                else:
                    ok = False
            finally:
                await store.close()
            if not ok:
                return False, f"No encontré el gasto {esc_md(ultimo['descripcion'])} en Postgres"
            await revertir_estado_movimiento_asociado(context.bot_data, ultimo)
            return True, f"Gasto {esc_md(ultimo['descripcion'])} (${ultimo['monto']:,}) eliminado"

        if ultimo["tipo"] == "pago_propio":
            from config import DATABASE_URL
            from services.family_payments_db import FamilyPaymentsStore
            from services.shared_ledger_db import resolver_actor_user_id
            actor_email = ultimo.get("actor_email")
            payment_id = ultimo.get("payment_id")
            if not actor_email or not payment_id:
                return False, "El cambio de pago no tiene identidad Postgres estable"
            store = FamilyPaymentsStore(DATABASE_URL)
            try:
                ok = await store.marcar_papelera_por_id(
                    resolver_actor_user_id(actor_email), payment_id)
            finally:
                await store.close()
            # ultimo['concepto'] es el slug estable desde el fix de identidad
            # (15-sep-26) -- ultimo.get('label') es lo que había que mostrar
            # (cambios viejos, de antes del fix, no tienen 'label': cae al
            # slug, que sigue siendo legible para los conceptos de siempre).
            nombre_mostrado = ultimo.get("label", ultimo["concepto"])
            if not ok:
                return False, f"No encontré el pago de {esc_md(nombre_mostrado)} (${ultimo['monto']:,}) en {ultimo['mes']}"
            return True, f"Pago de {esc_md(nombre_mostrado)} (${ultimo['monto']:,}) en {ultimo['mes']} eliminado"

        if ultimo["tipo"] == "mail_bna":
            # hoja (ago-18): el cambio ya trae la hoja de staging real
            # (MAILS_BNA o su equivalente por banco, ej. MAILS_SANTANDER) --
            # antes esto hardcodeaba "MAILS_BNA" a secas, así que deshacer
            # un consumo Santander recién aceptado buscaba/borraba en la
            # hoja equivocada (bug real, nunca se disparó porque Santander
            # no llegaba a esta rama hasta ahora). default "MAILS_BNA" solo
            # por compatibilidad con cambios viejos en CAMBIOS_PENDIENTES
            # que no tenían este campo.
            hoja = ultimo.get("hoja") or "MAILS_BNA"
            actor_email = ultimo.get("actor_email")
            if not actor_email or not actor_email.strip():
                raise ValueError(
                    "actor_email es obligatorio para deshacer un consumo de tarjeta.")
            from config import DATABASE_URL
            from services.personal_data_db import PersonalDataStore
            from services.shared_ledger_db import resolver_actor_user_id
            source = "mails_bna" if hoja == "MAILS_BNA" else "mails_santander"
            store = PersonalDataStore(DATABASE_URL)
            try:
                transaction_id = ultimo.get("transaction_id")
                external_ref = ultimo.get("id_mov") or ultimo.get("id_mail")
                if transaction_id:
                    ok = await store.marcar_papelera_por_id(
                        resolver_actor_user_id(actor_email), transaction_id)
                elif external_ref:
                    ok = await store.marcar_papelera_por_external_ref(
                        resolver_actor_user_id(actor_email), source, external_ref)
                else:
                    ok = False
            finally:
                await store.close()
            if not ok:
                return False, f"No encontré el consumo {esc_md(ultimo['descripcion'])} en Postgres"
            await revertir_estado_movimiento_asociado(context.bot_data, ultimo)
            return True, f"Consumo {esc_md(ultimo['descripcion'])} (${ultimo['monto']:,}) eliminado de {esc_md(hoja)}"

        if ultimo["tipo"] == "diccionario_actualizar":
            palabra = ultimo["palabra"]
            actor_email = ultimo.get("actor_email")
            if not actor_email or not actor_email.strip():
                raise ValueError("actor_email es obligatorio para deshacer el Diccionario Bot.")
            ok = await sheets_service.actualizar_categoria_diccionario_bot(
                palabra, ultimo["categoria_anterior"], actor_email)
            if ok:
                context.bot_data.setdefault("diccionario_bot", {})[palabra] = ultimo["categoria_anterior"]
            return True, f"'{palabra}' restaurada a categoría {ultimo['categoria_anterior']} en el diccionario"

        if ultimo["tipo"] == "diccionario":
            palabra = ultimo["palabra"]
            actor_email = ultimo.get("actor_email")
            if not actor_email or not actor_email.strip():
                raise ValueError("actor_email es obligatorio para deshacer el Diccionario Bot.")
            ok = await sheets_service.borrar_palabra_diccionario_bot(
                palabra, actor_email)
            context.bot_data.get("diccionario_bot", {}).pop(palabra, None)
            extra = "" if ok else " (no estaba en Postgres, solo en la caché)"
            return True, f"'{palabra}' sacada del diccionario aprendido{extra}"

        if ultimo["tipo"] == "ledger_mov_pg":
            # Ledger compartido en Postgres (25-ago-26, migración de
            # "compartir al aceptar" en Registros -- ver webapp/backend/
            # shared_ledger_pg.py::compartir_movimiento_pendiente). Cada
            # usuario tiene su propia fila con RLS -- "user_id" viaja en el
            # cambio para setear el contexto correcto sin importar desde
            # dónde se dispare el /deshacer. La rama "ledger_mov" (Sheets,
            # jul-31) se retiró el 8-sep-26: 0 caller y 0 filas ejecutables
            # en fincheck.pending_changes en producción, confirmado con
            # query real antes de borrar (ver memoria de arquitectura, B5).
            from webapp.backend.shared_ledger_pg import _svc as _ledger_store
            store = _ledger_store()
            if ultimo.get("recurrente") and ultimo.get("primera_expense_id"):
                await store.marcar_papelera_gastos_futuros(ultimo["primera_expense_id"], ultimo["user_id"])
            else:
                await store.marcar_papelera_gasto(ultimo["id"], ultimo["user_id"])
            return True, f"Gasto compartido {esc_md(ultimo.get('descripcion') or '')} (${ultimo.get('monto', 0):,.0f}) eliminado"

        return False, f"Tipo de cambio desconocido: {ultimo.get('tipo')}"
    except Exception as e:
        return False, f"Error: {e}"

async def _revertir_un_paso(context: Any):
    """Revierte 'un paso' de /deshacer: si el cambio en la cima tiene un
    grupo, revierte TODOS los consecutivos de ese mismo grupo como una
    sola unidad (una acción del usuario pudo generar más de una escritura,
    ej. aprender palabra nueva del diccionario + guardar el gasto que la
    disparó). Si no tiene grupo, revierte solo ese uno."""
    lock = context.bot_data.setdefault("_lock_deshacer", asyncio.Lock())
    async with lock:
        return await _revertir_un_paso_bloqueado(context)


async def _revertir_un_paso_bloqueado(context: Any):
    """Implementación interna; el caller público serializa el paso completo."""
    from services.cambios import (
        HistorialCambioError, peek_cambio, pop_cambio, validar_top_cambio,
    )
    ultimo = peek_cambio(context.bot_data)
    if not ultimo:
        return [], None
    grupo = ultimo.get("_grupo")
    hechos = []
    while True:
        actual = peek_cambio(context.bot_data)
        if not actual or actual.get("_grupo") != grupo:
            break
        try:
            await validar_top_cambio(context.bot_data, actual)
        except HistorialCambioError as e:
            return hechos, str(e)
        ok, msg = await _revertir_cambio(context, actual)
        if not ok:
            return hechos, msg
        try:
            await pop_cambio(context.bot_data, esperado=actual)
        except HistorialCambioError:
            # La reversión (arriba) YA se aplicó -- a diferencia del
            # HistorialCambioError de validar_top_cambio (nada se tocó
            # todavía, "volvé a intentar" es seguro), acá reintentar
            # /deshacer correría _revertir_cambio DE NUEVO sobre una acción
            # que ya se deshizo. Para "carga" (Sheets, sin identidad
            # estable) eso puede pisar en silencio una edición ajena más
            # reciente -- ver B2, auditoría de arquitectura 8-sep-26. El
            # mensaje no invita a reintentar; el hecho ya cuenta como
            # cumplido (hechos.append) aunque la pila haya quedado con la
            # entrada vieja todavía visible.
            hechos.append(msg)
            return hechos, (
                f"{msg}. No pude actualizar el historial de deshacer -- "
                "no repitas esta acción, refrescá la página."
            )
        hechos.append(msg)
        if grupo is None:
            break  # sin grupo: un solo cambio cuenta como el paso completo
    return hechos, None
