# services/adicionales.py
"""Monto informativo de la tarjeta compartida por adicional.

Reemplaza al viejo sistema de deuda (PagosService, ago-26, pedido de Martin:
"que sea simple y nos muestre cuánto corresponde a cada adicional como dato,
pero nada más"). Sin pagado_a_mi, pagado_tc, trasladado, bolsa ni ningún
otro campo de deuda -- eso ya no se trackea en ningún lado.

Ago-26 (rediseño): la lista de adicionales y sus montos ya NO salen de
RESUMEN (que exigía que Martin escribiera a mano una fila por persona+
tarjeta, ej. "Papá Visa") ni de una lista hardcodeada (FAMILIA_DEFAULT).
Salen de fincheck.card_signatures (services/shared_ledger_db.py::
SharedLedgerStore, el mismo dato que decide de quién es cada tarjeta al
importar un PDF) -- un usuario nuevo no necesita armar nada a mano."""
from datetime import date

from finance.utils import MESES, parse_fecha as _parse_fecha, mes_actual as _mes_actual_calendario


async def montos_por_adicional_postgres(
    database_url, card_signatures_store, titular_user_id, mes_str,
):
    """{persona: {tarjeta: monto}} del mes dado -- TODOS los adicionales
    conocidos de este titular. 100% Postgres desde el 8-sep-26 (desligar
    Sheets, ya no lee GASTOS TC de la hoja)."""
    if not database_url or not titular_user_id or not card_signatures_store:
        return {}
    mes_obj = _parse_fecha(mes_str)
    if not mes_obj:
        raise ValueError(f"Mes inválido: {mes_str}")
    return await _montos_adicionales_con_stores(
        database_url, card_signatures_store, titular_user_id,
        date(mes_obj.year, mes_obj.month, 1),
    )


async def _montos_adicionales_con_stores(
    database_url, card_signatures_store, titular_user_id, occurred_on,
):
    """Implementación compartida con un store de firmas ya abierto."""
    adicionales = await card_signatures_store.listar_adicionales(titular_user_id)
    nombres = [a.get("full_name") or a["nombre"] for a in adicionales]
    if not nombres:
        return {}
    from services.personal_data_db import PersonalDataStore
    store = PersonalDataStore(database_url)
    try:
        return await store.montos_adicionales(
            titular_user_id, occurred_on, nombres,
            {(a.get("full_name") or a["nombre"]): (a.get("user_id") or a["persona_user_id"])
             for a in adicionales},
        )
    finally:
        await store.close()


async def obtener_montos_adicionales_postgres(database_url, titular_user_id, occurred_on):
    """Ciclo Postgres completo para consumidores que no tienen stores abiertos."""
    from services.shared_ledger_db import SharedLedgerStore

    signatures = SharedLedgerStore(database_url)
    try:
        return await _montos_adicionales_con_stores(
            database_url, signatures, titular_user_id, occurred_on,
        )
    finally:
        await signatures.close()


async def mes_mas_reciente_postgres(database_url, user_id):
    """Etiqueta del último período financiero disponible en Postgres."""
    if not database_url or not user_id:
        raise RuntimeError("Postgres no está configurado para resolver el mes activo.")
    from services.resumen_db import ResumenStore
    store = ResumenStore(database_url)
    try:
        periodos = await store.listar_periodos(user_id)
    finally:
        await store.close()
    if not periodos:
        return _mes_actual_calendario()
    periodo = max(periodos)
    return f"{MESES[periodo.month - 1]}-{str(periodo.year)[2:]}"
