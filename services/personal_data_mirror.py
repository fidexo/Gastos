"""Escritura Postgres-primero de datos personales (GASTOS TC/CUOTAS vía PDF,
Diccionario Bot, Categorías propias), con Sheets como respaldo best-effort
aparte (ver services/pdf_estado_cuenta.py y webapp/backend/main.py, que
llaman a Sheets directo después de confirmar acá, envuelto en try/except).

`reflejar_gasto_bot`/`reflejar_gasto_tc`/`reflejar_mail` (el espejo
Sheets -> Postgres original de Bloque 1, 18-ago-26 -- releía la fila
recién escrita en Sheets y empujaba ESE estado a Postgres) se retiraron
el 3-sep-26: sin ningún caller en producción desde que GASTOS BOT/TC y
MAILS_BNA/SANTANDER pasaron a escribir Postgres primero (commit
`c110dde`, 29-ago-26). Ver Skills/fincheck-supabase-migration/SKILL.md.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Optional

from config import DATABASE_URL
from services.personal_data_db import PersonalDataStore
from services.shared_ledger_db import resolver_actor_user_id as _resolver_actor_user_id

_EPOCH_SHEETS = date(1899, 12, 30)

_store = PersonalDataStore(DATABASE_URL) if DATABASE_URL else None

# Texto fijo de formato de las hojas/PDF -> red canónica. No representa
# identidad ni ownership: eso se sigue aprendiendo por tageo en card_aliases.
# Las variantes de Mastercard cambian entre MAILS_BNA, GASTOS TC/CUOTAS y
# VENCIMIENTOS; el espacio de "Visa " en CARGAS MANUALES lo cubre strip().
_FORMATO_TARJETA_A_NETWORK = {
    "visa": "VISA",
    "mc": "MC", "master": "MC", "mastercard": "MC", "master card": "MC",
    "mp": "MP", "mercado pago": "MP", "mercadopago": "MP",
    "amex": "AMEX",
}


def _fecha_de_serial(serial) -> date:
    return _EPOCH_SHEETS + timedelta(days=int(serial or 0))


_SHARED_TYPES_VALIDOS = {"amount", "percentage"}


def _resolver_shared_type(compartido_tipo: Optional[str], compartido_valor: Optional[float]) -> Optional[str]:
    """Único lugar que decide el `shared_type` real a escribir -- antes
    cada escritor lo hardcodeaba a "amount" sin mirar el tipo real (bug
    real, 4-sep-26: un compartido "percentage" copiado de otra transacción
    quedaba mal etiquetado). `compartido_tipo=None` es el caso legado (sin
    tipo conocido, ej. el lump-sum familiar) -- ahí se infiere "amount"
    solo si hay valor. Cualquier string que NO sea "amount"/"percentage"
    (incluido "") es un dato corrupto -- mejor romper acá que guardar un
    shared_type inválido en silencio (hallazgo de Codex, auditoría 4-sep-26)."""
    if compartido_tipo is None:
        return "amount" if compartido_valor is not None else None
    if compartido_tipo not in _SHARED_TYPES_VALIDOS:
        raise ValueError(f"shared_type inválido: {compartido_tipo!r} (válidos: {_SHARED_TYPES_VALIDOS})")
    return compartido_tipo


async def _resolver_card_id(
    user_id: str, tarjeta_texto: str, bank: Optional[str] = None,
) -> Optional[str]:
    """None si no hay alias activo o tarjeta de esa red. La normalización
    solo traduce formatos fijos; ownership sigue saliendo de card_aliases."""
    if not _store or not tarjeta_texto:
        return None
    texto_normalizado = tarjeta_texto.strip().lower()
    alias = _FORMATO_TARJETA_A_NETWORK.get(texto_normalizado, texto_normalizado)
    return await _store.resolver_card_alias(user_id, alias, bank)


async def guardar_gasto_tc_postgres(
    sheets, *, actor_email: Optional[str], external_ref: str, mes: str,
    tarjeta: str, descripcion: str, monto_texto, categoria: str,
    compartido_valor: Optional[float] = None,
    compartido_tipo: Optional[str] = None,
    compartido_con_user_id: Optional[str] = None,
    installment_number: int = 1, installment_count: int = 1,
    external_ref_legado: Optional[str] | list[str] = None,
    fecha_real: Optional[date] = None,
    adoptar_transaction_id: Optional[str] = None,
    es_compra_cuotas: Optional[bool] = None,
) -> str:
    """Alta estricta Postgres-first para productores de GASTOS TC.

    `adoptar_transaction_id` (11-dic-26): fila de mail que este consumo
    confirma; pasa a ser la del resumen en vez de crear otra (ver
    PersonalDataStore.upsert_transaccion_con_resultado). Devuelve ese mismo
    id si adoptó. `es_compra_cuotas` conserva la decisión de quien aceptó el mail.

    `fecha_real`: día del consumo según el PDF (posted_on, solo para
    mostrarlo en Movimientos; el mes sigue siendo `mes`).

    No captura errores: si Postgres no confirma, el caller no debe ejecutar
    la escritura de respaldo en Sheets.

    `external_ref_legado`: si un procesamiento anterior del mismo PDF ya
    había registrado esta compra bajo otro external_ref (ej. resumen_nro
    "0" antes de resolverse el número real, o un resumen_nro distinto de
    una lectura previa -- ver pdf_master_resumen_identity), renombra esa
    fila en vez de insertar una nueva -- evita duplicados al reprocesar
    (ver services/pdf_estado_cuenta.py::procesar_pdf_bna_master). Acepta
    más de un candidato (31-ago/1-sep-26: puede haber una fila vieja bajo
    "0" Y otra bajo un resumen_nro real distinto del canónico actual) --
    migrar_external_ref es un no-op si esa fila no existe, así que probar
    varios candidatos es seguro.

    `compartido_tipo`: explícito porque cuando SÍ hay un compartido_valor
    con tipo conocido (la UI, webapp/backend/main.py, siempre manda
    shared_type/shared_value/shared_with_user_id juntos), hay que respetar ESE
    tipo, no asumir "amount" -- ver _resolver_shared_type. La excepción
    real es el lump-sum familiar (nunca manda compartido_valor ni tipo,
    solo compartido_con_user_id: el 100% del monto es de esa persona, no
    un reparto con tipo/valor -- ese caso sigue igual que siempre). Bug
    real (4-sep-26): cuando el caller copia compartido de OTRA transacción
    ya resuelta (match de mail en _resolver_contra_mails_bna, ver
    services/personal_data_db.py::_compartido_completo), forzar siempre
    "amount" perdía el tipo real (ej. "percentage") -- el valor en pesos
    coincidía pero el reparto ya no sabía con quién ni en qué proporción.
    """
    if not _store:
        raise RuntimeError("Postgres no está configurado para escribir GASTOS TC.")
    user_id = _resolver_actor_user_id(actor_email)
    legados = [external_ref_legado] if isinstance(external_ref_legado, str) else (external_ref_legado or [])
    for legado in dict.fromkeys(legados):  # dedup preservando orden
        if legado and legado != external_ref:
            await _store.migrar_external_ref(
                user_id, "gastos_tc", legado, external_ref, f"pdf:{external_ref}")
    category_id = await _store.resolver_categoria(user_id, categoria)
    card_id = await _resolver_card_id(user_id, tarjeta)
    monto = _limpiar_numero(sheets, monto_texto)
    periodo = _fecha_de_serial(sheets.mes_a_serial(mes))
    transaction_id = await _store.upsert_transaccion(
        user_id=user_id, source="gastos_tc", source_ref=f"pdf:{external_ref}",
        external_ref=external_ref,
        occurred_on=periodo,
        description=descripcion, monto_con_signo=monto, posted_on=fecha_real,
        category_id=category_id, card_id=card_id,
        shared_type=_resolver_shared_type(compartido_tipo, compartido_valor),
        shared_value=compartido_valor,
        shared_with_user_id=compartido_con_user_id,
        plan_cuotas=(
            {
                "installment_number": installment_number,
                "installment_count": installment_count,
                "amount": monto,
                "due_period": periodo,
            }
            if installment_count > 1 else None
        ),
        adoptar_transaction_id=adoptar_transaction_id,
        es_compra_cuotas=es_compra_cuotas,
    )
    return transaction_id


async def guardar_continuacion_cuota_postgres(
    sheets, *, actor_email: Optional[str], external_ref: str, mes: str,
    tarjeta: str, comercio: str, descripcion: str, monto_texto,
    categoria: str, installment_number: int, installment_count: int,
    compartido_valor: Optional[float] = None,
    compartido_tipo: Optional[str] = None,
    compartido_con_user_id: Optional[str] = None,
    external_ref_legado: Optional[str] | list[str] = None,
    ya_cubiertas: int = 0,
) -> Optional[str]:
    """Alta atomica exclusiva de Fase 6 para continuaciones de cuotas.

    La resolucion de ids y las migraciones legacy ocurren antes de la seccion
    critica; el store vuelve a chequear cobertura bajo lock y hace ambos
    inserts en una sola transaccion.

    `compartido_tipo`/`compartido_con_user_id`: mismo motivo que
    guardar_gasto_tc_postgres -- antes ni siquiera existía el parámetro
    para pasar shared_with_user_id acá, así que una cuota compartida que Fase 6
    resolvía contra el historial (ver services/personal_data_db.py::
    buscar_categoria_cuota_historica) perdía con quién estaba repartida en
    CADA continuación, no solo en el match de mail.
    """
    if not _store:
        raise RuntimeError("Postgres no esta configurado para escribir GASTOS TC.")
    user_id = _resolver_actor_user_id(actor_email)
    legados = [external_ref_legado] if isinstance(external_ref_legado, str) else (external_ref_legado or [])
    for legado in dict.fromkeys(legados):
        if legado and legado != external_ref:
            await _store.migrar_external_ref(
                user_id, "gastos_tc", legado, external_ref, f"pdf:{external_ref}")
    category_id = await _store.resolver_categoria(user_id, categoria)
    card_id = await _resolver_card_id(user_id, tarjeta)
    monto = _limpiar_numero(sheets, monto_texto)
    periodo = _fecha_de_serial(sheets.mes_a_serial(mes))
    return await _store.guardar_continuacion_cuota_si_descubierta(
        user_id=user_id, tarjeta=tarjeta, comercio=comercio, monto=monto,
        due_period=periodo, cuotas=installment_count,
        source="gastos_tc", source_ref=f"pdf:{external_ref}",
        occurred_on=periodo, description=descripcion,
        category_id=category_id, card_id=card_id, external_ref=external_ref,
        installment_number=installment_number,
        shared_type=_resolver_shared_type(compartido_tipo, compartido_valor),
        shared_value=compartido_valor,
        shared_with_user_id=compartido_con_user_id,
        ya_cubiertas=ya_cubiertas,
    )


def _limpiar_numero(sheets, valor) -> float:
    try:
        return sheets.limpiar_numero(str(valor or "0"))
    except (ValueError, TypeError):
        return 0.0


def _identidad_diccionario(actor_email: str) -> str:
    if not actor_email or not actor_email.strip():
        raise ValueError("actor_email es obligatorio para escribir el Diccionario Bot.")
    if not _store:
        raise RuntimeError("Postgres no está configurado para escribir el Diccionario Bot.")
    return _resolver_actor_user_id(actor_email)


async def _categoria_id_diccionario(user_id: str, categoria: str) -> str:
    category_id = await _store.resolver_categoria(user_id, categoria.strip())
    if not category_id:
        raise ValueError(
            f"La categoría '{categoria.strip()}' no existe en Postgres para este usuario.")
    return category_id


async def cargar_diccionario_bot(user_id: str) -> dict:
    """Diccionario aprendido {palabra: categoria}, ver PersonalDataStore.
    Compartido por PdfImportContext, WatcherPostgresContext y cualquier
    endpoint Postgres-only que necesite clasificar un gasto."""
    store = PersonalDataStore(DATABASE_URL)
    try:
        filas = await store.listar_reglas_categoria(user_id)
        return {
            str(f["pattern"]).strip().lower(): str(f["category"]).strip()
            for f in filas if str(f.get("pattern") or "").strip()
        }
    finally:
        await store.close()


async def agregar_palabra_diccionario(palabra: str, categoria: str, actor_email: str) -> None:
    user_id = _identidad_diccionario(actor_email)
    pattern = palabra.strip().lower()
    if not pattern:
        raise ValueError("La palabra del diccionario no puede estar vacía.")
    category_id = await _categoria_id_diccionario(user_id, categoria)
    await _store.agregar_regla_categoria(
        user_id=user_id, pattern=pattern, category_id=category_id)


async def actualizar_categoria_diccionario(
    palabra: str, categoria: str, actor_email: str,
) -> bool:
    user_id = _identidad_diccionario(actor_email)
    pattern = palabra.strip().lower()
    category_id = await _categoria_id_diccionario(user_id, categoria)
    return await _store.actualizar_categoria_regla(
        user_id=user_id, pattern=pattern, category_id=category_id)


async def borrar_palabra_diccionario(palabra: str, actor_email: str) -> bool:
    user_id = _identidad_diccionario(actor_email)
    pattern = palabra.strip().lower()
    return await _store.marcar_papelera_regla(user_id, pattern)


async def restaurar_palabra_diccionario(palabra: str, actor_email: str) -> bool:
    user_id = _identidad_diccionario(actor_email)
    pattern = palabra.strip().lower()
    return await _store.restaurar_regla(user_id, pattern)


async def sync_contadores_diccionario(contadores: dict, actor_email: str) -> None:
    if not contadores:
        return
    user_id = _identidad_diccionario(actor_email)
    normalizados = {str(k).strip().lower(): int(v) for k, v in contadores.items()}
    await _store.incrementar_contadores_reglas(user_id, normalizados)


async def crear_categoria_propia(categoria: str, actor_email: str) -> None:
    """Alta de categoría propia -- idempotente por (user_id, lower(name))
    en Postgres (UNIQUE + ON CONFLICT; restaura si estaba archivada, ver
    PersonalDataStore.agregar_categoria_propia). Sin espejo a Sheets desde
    el 8-sep-26 (B3, desligar Sheets) -- el espejo era una segunda
    escritura no atómica sin try/except: si Sheets fallaba, la categoría
    ya estaba creada en Postgres pero la request entera de aceptar un
    movimiento con categoría nueva volvía 500 igual."""
    categoria = categoria.strip()
    if not categoria:
        raise ValueError("La categoría no puede estar vacía.")
    if not actor_email or not actor_email.strip():
        raise ValueError("actor_email es obligatorio para crear una categoría propia.")
    if not _store:
        raise RuntimeError("Postgres no está configurado para crear categorías propias.")

    user_id = _resolver_actor_user_id(actor_email)
    await _store.agregar_categoria_propia(user_id, categoria)


def _identidad_categoria_propia(actor_email: str, operacion: str) -> str:
    if not actor_email or not actor_email.strip():
        raise ValueError(f"actor_email es obligatorio para {operacion} una categoría propia.")
    if not _store:
        raise RuntimeError(f"Postgres no está configurado para {operacion} categorías propias.")
    return _resolver_actor_user_id(actor_email)


async def renombrar_categoria_propia(
    categoria_actual: str, categoria_nueva: str, actor_email: str,
) -> bool:
    user_id = _identidad_categoria_propia(actor_email, "renombrar")
    return await _store.renombrar_categoria_propia(
        user_id, categoria_actual, categoria_nueva,
    )


async def archivar_categoria_propia(categoria: str, actor_email: str) -> bool:
    user_id = _identidad_categoria_propia(actor_email, "archivar")
    return await _store.archivar_categoria_propia(user_id, categoria)
