from pathlib import Path
import asyncio
from datetime import date
from unittest.mock import AsyncMock

from services.personal_data_db import PersonalDataStore


MIGRATION = Path(__file__).parents[1] / "db" / "migrations" / "0031_card_aliases.sql"
AMBIGUITY_REVIEW_MIGRATION = (
    Path(__file__).parents[1] / "db" / "migrations" / "0061_card_backfill_ambiguity_review.sql"
)


def test_migracion_card_aliases_clave_nullable_y_auditoria():
    sql = MIGRATION.read_text(encoding="utf-8")

    assert "CREATE TABLE IF NOT EXISTS fincheck.card_aliases" in sql
    assert "bank text" in sql
    assert "UNIQUE NULLS NOT DISTINCT (alias_normalized, bank)" in sql
    assert "'card_signatures', 'pdf_line_patterns', 'card_aliases'" in sql
    assert "AFTER INSERT OR UPDATE OR DELETE ON fincheck.card_aliases" in sql
    assert "GRANT INSERT, SELECT, UPDATE, DELETE ON fincheck.card_aliases TO fincheck_backend" in sql


def test_migracion_no_precarga_aliases():
    sql = MIGRATION.read_text(encoding="utf-8")

    assert "INSERT INTO fincheck.card_aliases" not in sql


def test_migracion_0061_marca_solo_updates_ambiguos_del_backfill():
    sql = AMBIGUITY_REVIEW_MIGRATION.read_text(encoding="utf-8")

    assert "audit.before_data ->> 'card_id' IS NULL" in sql
    assert "audit.after_data ->> 'card_id' IS NOT NULL" in sql
    assert "card.created_at <= target.applied_at" in sql
    assert "card.archived_at IS NULL OR card.archived_at > target.applied_at" in sql
    assert "HAVING count(DISTINCT candidate_card_id) > 1" in sql
    assert "UPDATE fincheck.transactions" not in sql


def _store_con_fila(fila, filas=None):
    store = PersonalDataStore.__new__(PersonalDataStore)
    store._ensure_open = AsyncMock()
    cur = AsyncMock()
    cur.fetchone = AsyncMock(return_value=fila)
    cur.fetchall = AsyncMock(return_value=filas or [])

    class Ctx:
        def __init__(self, value):
            self.value = value

        async def __aenter__(self):
            return self.value

        async def __aexit__(self, *args):
            return False

    class Conn:
        def __init__(self):
            self.transaction_calls = 0

        def transaction(self):
            self.transaction_calls += 1
            return Ctx(None)

        def cursor(self):
            return Ctx(cur)

    class Pool:
        def __init__(self):
            self.connection_calls = 0
            self.conn = Conn()

        def connection(self):
            self.connection_calls += 1
            return Ctx(self.conn)

    store._pool = Pool()
    return store, cur


def test_resolver_alias_generico_usa_bank_null_y_normaliza():
    store, cur = _store_con_fila({"id": "card-id-mc"})

    resultado = asyncio.run(store.resolver_card_alias("user-id", "  Master  "))

    assert resultado == "card-id-mc"
    sql, params = cur.execute.await_args_list[1].args
    assert "ca.bank IS NOT DISTINCT FROM %s OR ca.bank IS NULL" in sql
    assert "c.archived_at IS NULL" in sql
    assert params == ("user-id", "master", None)


def test_resolver_alias_con_bank_prioriza_especifico_y_permite_generico():
    store, cur = _store_con_fila(None)

    resultado = asyncio.run(store.resolver_card_alias("user-id", "visa", "BNA"))

    assert resultado is None
    sql = cur.execute.await_args_list[1].args[0]
    assert "ORDER BY ca.bank IS NULL" in sql
    assert cur.execute.await_args_list[1].args[1] == ("user-id", "visa", "BNA")


def test_resolver_alias_sin_aprender_cae_a_match_directo_de_red():
    """14-sep-26, auditoría cruzada: una red que el usuario ya tiene en
    fincheck.cards (ej. "AMEX") resuelve sola aunque nadie haya tageado
    ese alias todavía -- evita el patrón de diccionario hardcodeado por
    red que rompía "Próximos resúmenes" cuando aparecía una tarjeta sin
    alias aprendido."""
    store, cur = _store_con_fila(None)
    cur.fetchone = AsyncMock(side_effect=[None, {"id": "card-id-amex"}])

    resultado = asyncio.run(store.resolver_card_alias("user-id", "AMEX"))

    assert resultado == "card-id-amex"
    sql, params = cur.execute.await_args_list[2].args
    assert "upper(network) = upper(%s)" in sql
    assert "archived_at IS NULL" in sql
    assert params == ("user-id", "amex")


def test_resolver_alias_sin_aprender_y_sin_tarjeta_con_esa_red_devuelve_none():
    store, cur = _store_con_fila(None)
    cur.fetchone = AsyncMock(side_effect=[None, None])

    resultado = asyncio.run(store.resolver_card_alias("user-id", "AMEX"))

    assert resultado is None


def test_papelera_por_external_ref_usa_identidad_del_productor():
    store, cur = _store_con_fila(None)
    cur.rowcount = 1

    ok = asyncio.run(store.marcar_papelera_por_external_ref(
        "user-id", "gastos_bot", "mov-123"))

    assert ok is True
    sql, params = cur.execute.await_args_list[1].args
    assert "external_ref = %s" in sql
    assert params == ("user-id", "gastos_bot", "mov-123")


def test_listar_reglas_categoria_excluye_papelera_y_conserva_metadata():
    fila = {
        "pattern": "farmacity", "category": "Farmacia",
        "created_at": "fecha", "times_used": 3,
    }
    store, cur = _store_con_fila(None, filas=[fila])

    resultado = asyncio.run(store.listar_reglas_categoria("user-id"))

    assert resultado == [fila]
    sql, params = cur.execute.await_args_list[1].args
    assert "r.deleted_at IS NULL" in sql
    assert "JOIN fincheck.categories" in sql
    assert params == ("user-id",)


def test_cuota_historica_solo_devuelve_resultado_inequivoco():
    store, cur = _store_con_fila(None, filas=[
        {"category": "Hogar", "shared_type": "amount", "shared_value": 250},
        {"category": "Hogar", "shared_type": "amount", "shared_value": 250},
    ])

    resultado = asyncio.run(store.buscar_categoria_cuota_historica(
        "user-id", "MC", "00123"))

    assert resultado == {
        "categoria": "Hogar", "compartido_valor": 250.0,
        "compartido_tipo": "amount", "compartido_con_user_id": None,
    }
    sql, params = cur.execute.await_args_list[1].args
    assert "right(t.external_ref, length(%s)) = %s" in sql
    assert params == (
        "user-id", "00123", "00123", ["MC", "MASTER", "MASTERCARD"])


def test_cuota_historica_ambigua_no_adivina_categoria():
    store, _ = _store_con_fila(None, filas=[
        {"category": "Hogar", "shared_type": None, "shared_value": None},
        {"category": "Tecnologia", "shared_type": None, "shared_value": None},
    ])

    assert asyncio.run(store.buscar_categoria_cuota_historica(
        "user-id", "VISA", "00123")) is None


def test_cuota_historica_mismo_valor_pero_compartido_con_otra_persona_es_ambigua():
    """Bug real (4-sep-26, auditado por Codex): antes la clave de
    deduplicación era (categoria, compartido_valor) -- dos filas con el
    MISMO valor pero compartidas con personas DISTINTAS (ej. $5.000 con
    Dani vs $5.000 con Papá) se veían como "un solo candidato" en vez de
    la ambigüedad real que esta función existe para detectar."""
    store, _ = _store_con_fila(None, filas=[
        {"category": "Hogar", "shared_type": "amount", "shared_value": 5000, "shared_with_user_id": "dani-uid"},
        {"category": "Hogar", "shared_type": "amount", "shared_value": 5000, "shared_with_user_id": "papa-uid"},
    ])

    assert asyncio.run(store.buscar_categoria_cuota_historica(
        "user-id", "VISA", "00123")) is None


def test_cuota_historica_migrada_matchea_por_comercio_monto_red_y_total():
    store, cur = _store_con_fila(None)
    cur.fetchall = AsyncMock(side_effect=[[], [
        {"category": "Hogar", "shared_type": None, "shared_value": None,
         "description": "MERPAGO*SMARTCLICK /12"},
        {"category": "Hogar", "shared_type": None, "shared_value": None,
         "description": "MERPAGO*SMARTCLICK /12"},
    ]])

    resultado = asyncio.run(store.buscar_categoria_cuota_historica(
        "user-id", "MC", "03840", comercio="MERPAGO*SMARTCLICK",
        monto=15927, cuotas=12))

    assert resultado == {
        "categoria": "Hogar", "compartido_valor": None,
        "compartido_tipo": None, "compartido_con_user_id": None,
    }
    sql, params = cur.execute.await_args_list[2].args
    assert "t.source IN ('sheets_gastos_tc', 'sheets_cuotas_compra')" in sql
    assert "abs(t.amount) = abs(%s)" in sql
    assert params == ("user-id", 15927.0, ["MC", "MASTER", "MASTERCARD"])


def test_cuota_historica_migrada_no_matchea_otro_comercio_ni_total():
    store, cur = _store_con_fila(None)
    cur.fetchall = AsyncMock(side_effect=[[], [
        {"category": "Hogar", "shared_type": None, "shared_value": None,
         "description": "OTRO COMERCIO /12"},
        {"category": "Ropa", "shared_type": None, "shared_value": None,
         "description": "MERPAGO*SMARTCLICK /6"},
    ]])

    assert asyncio.run(store.buscar_categoria_cuota_historica(
        "user-id", "MC", "03840", comercio="MERPAGO*SMARTCLICK",
        monto=15927, cuotas=12)) is None


def test_cuota_historica_migrada_matchea_source_cuotas_compra():
    """Bug real, 31-ago-26: un plan migrado como 'sheets_cuotas_compra'
    (distinto de 'sheets_gastos_tc') era invisible para el fallback -- ver
    services/personal_data_db.py::buscar_categoria_cuota_historica."""
    store, cur = _store_con_fila(None)
    cur.fetchall = AsyncMock(side_effect=[[], [
        {"category": "Compras", "shared_type": None, "shared_value": None,
         "description": "MERPAGO*ADIDASARGENTI /3"},
    ]])

    resultado = asyncio.run(store.buscar_categoria_cuota_historica(
        "user-id", "VISA", "410555*", comercio="MERPAGO*ADIDASARGENTI",
        monto=35411, cuotas=3))

    assert resultado == {
        "categoria": "Compras", "compartido_valor": None,
        "compartido_tipo": None, "compartido_con_user_id": None,
    }


def test_instalment_cubierto_true_si_ya_existe_para_cualquier_source():
    """El chequeo nuevo de Fase 6 (services/pdf_estado_cuenta.py::
    _resolver_contra_cuotas_existentes) no filtra por source -- a
    diferencia de buscar_categoria_cuota_historica, tiene que ver también
    filas 'sheets_cuotas_compra' para no crear una fila nueva cuando el
    plan ya está trackeado."""
    store, cur = _store_con_fila(None, filas=[
        {"description": "DLO*Pideweb /3"},
    ])

    cubierto = asyncio.run(store.existe_instalment_cubierto(
        "user-id", "MC", "DLO*Pideweb", 105555.0,
        date(2026, 9, 1), 3))

    assert cubierto is True
    sql, params = cur.execute.await_args_list[1].args
    assert "fincheck.transaction_installments" in sql
    assert "t.source" not in sql  # sin filtro de source, a propósito
    assert params == (
        "user-id", date(2026, 9, 1), 3, 105555.0, ["MC", "MASTER", "MASTERCARD"])


def test_instalment_cubierto_false_sin_filas():
    store, _ = _store_con_fila(None, filas=[])

    assert asyncio.run(store.existe_instalment_cubierto(
        "user-id", "MC", "DLO*Pideweb", 105555.0, date(2026, 9, 1), 3)) is False


def test_instalment_cubierto_false_si_el_comercio_no_matchea():
    store, _ = _store_con_fila(None, filas=[
        {"description": "OTRO COMERCIO /3"},
    ])

    assert asyncio.run(store.existe_instalment_cubierto(
        "user-id", "MC", "DLO*Pideweb", 105555.0, date(2026, 9, 1), 3)) is False


def test_instalment_cubierto_false_sin_datos_suficientes():
    store, cur = _store_con_fila(None, filas=[{"description": "DLO*Pideweb /3"}])

    # cuotas <= 1 (primera cuota, sin plan que chequear) no debe ni consultar.
    assert asyncio.run(store.existe_instalment_cubierto(
        "user-id", "MC", "DLO*Pideweb", 105555.0, date(2026, 9, 1), 1)) is False
    cur.execute.assert_not_awaited()


def test_guardar_continuacion_cubierta_bajo_lock_no_inserta():
    store, cur = _store_con_fila(None, filas=[{"description": "DLO*Pideweb /3"}])

    resultado = asyncio.run(store.guardar_continuacion_cuota_si_descubierta(
        user_id="user-id", tarjeta="MC", comercio="DLO*Pideweb", monto=105555.0,
        due_period=date(2026, 9, 1), cuotas=3, source="gastos_tc",
        source_ref="pdf:nuevo", occurred_on=date(2026, 9, 1),
        description="DLO*Pideweb /3", category_id="cat-id", card_id="card-id",
        external_ref="nuevo", installment_number=2,
    ))

    assert resultado is None
    assert store._pool.connection_calls == 1
    assert store._pool.conn.transaction_calls == 1
    sentencias = [llamada.args[0] for llamada in cur.execute.await_args_list]
    assert "pg_advisory_xact_lock" in sentencias[1]
    assert not any("INSERT INTO fincheck.transactions" in sql for sql in sentencias)
    assert not any("INSERT INTO fincheck.transaction_installments" in sql for sql in sentencias)


def test_guardar_continuacion_descubierta_usa_misma_conexion_y_transaccion():
    store, cur = _store_con_fila({"id": "tx-id", "inserted": True}, filas=[])

    resultado = asyncio.run(store.guardar_continuacion_cuota_si_descubierta(
        user_id="user-id", tarjeta="MC", comercio="DLO*Pideweb", monto=105555.0,
        due_period=date(2026, 9, 1), cuotas=3, source="gastos_tc",
        source_ref="pdf:nuevo", occurred_on=date(2026, 9, 1),
        description="DLO*Pideweb /3", category_id="cat-id", card_id="card-id",
        external_ref="nuevo", installment_number=2,
    ))

    assert resultado == "tx-id"
    assert store._pool.connection_calls == 1
    assert store._pool.conn.transaction_calls == 1
    sentencias = [llamada.args[0] for llamada in cur.execute.await_args_list]
    assert "pg_advisory_xact_lock" in sentencias[1]
    assert any("INSERT INTO fincheck.transactions" in sql for sql in sentencias)
    assert sum("INSERT INTO fincheck.transaction_installments" in sql for sql in sentencias) == 2


def test_listar_tarjetas_devuelve_etiqueta_resuelta():
    filas = [
        {"id": "card-1", "issuer": "BNA", "network": "VISA", "last4": None, "nickname": "Visa BNA", "etiqueta": "Visa BNA"},
        {"id": "card-2", "issuer": "Santander", "network": "VISA", "last4": None, "nickname": None, "etiqueta": "Santander VISA"},
    ]
    store, cur = _store_con_fila(None, filas=filas)

    resultado = asyncio.run(store.listar_tarjetas("user-id"))

    assert resultado == filas
    sql, params = cur.execute.await_args_list[1].args
    assert "WHERE user_id = %s AND archived_at IS NULL" in sql
    assert "COALESCE(NULLIF(nickname, ''), concat_ws(' ', NULLIF(issuer, ''), network))" in sql
    assert params == ("user-id",)


def test_renombrar_tarjeta_ok_si_es_propia():
    store, cur = _store_con_fila(None)
    cur.rowcount = 1

    resultado = asyncio.run(store.renombrar_tarjeta("user-id", "card-1", "  Visa BNA  "))

    assert resultado is True
    sql, params = cur.execute.await_args_list[1].args
    assert "UPDATE fincheck.cards SET nickname = %s WHERE id = %s AND user_id = %s" in sql
    # Se guarda trimeado -- el espacio de mas no queda en el nombre mostrado.
    assert params == ("Visa BNA", "card-1", "user-id")


def test_renombrar_tarjeta_vacio_vuelve_a_etiqueta_automatica():
    store, cur = _store_con_fila(None)
    cur.rowcount = 1

    asyncio.run(store.renombrar_tarjeta("user-id", "card-1", "   "))

    params = cur.execute.await_args_list[1].args[1]
    assert params == (None, "card-1", "user-id")


def test_renombrar_tarjeta_ajena_devuelve_false():
    """El WHERE user_id = %s ya alcanza para que no afecte ninguna fila si
    la tarjeta es de otro usuario -- RLS lo exigiria igual, pero el store
    no depende de leer el mensaje de error para saberlo."""
    store, cur = _store_con_fila(None)
    cur.rowcount = 0

    resultado = asyncio.run(store.renombrar_tarjeta("user-id", "card-ajena", "Lo que sea"))

    assert resultado is False


def test_cuota_congelada_por_plan_previo_con_la_misma_cuota():
    """Cine Fan (10-dic-26): la 10/18 ya venció el mes anterior en un plan."""
    store, cur = _store_con_fila(None, filas=[{"description": "CINE FAN BLACK /18"}])

    assert asyncio.run(store.es_cuota_congelada(
        "user-id", "MC", "CINE FAN BLACK", 18, 10, date(2026, 12, 1))) is True
    sql, params = cur.execute.await_args_list[1].args
    assert "i.installment_number = %s" in sql
    assert params[1:3] == (18, 10)


def test_cuota_congelada_por_gasto_unico_del_mes_anterior():
    """Desde el 3er mes ya no hay cuota previa en un plan: los meses que
    pasaron por esta regla quedan como gasto único "COMERCIO n/N"."""
    store, cur = _store_con_fila(None)
    cur.fetchall = AsyncMock(side_effect=[[], [{"description": "CINE FAN BLACK 10/18"}]])

    assert asyncio.run(store.es_cuota_congelada(
        "user-id", "MC", "CINE FAN BLACK", 18, 10, date(2027, 2, 1))) is True


def test_cuota_que_avanza_no_es_congelada():
    store, cur = _store_con_fila(None)
    cur.fetchall = AsyncMock(side_effect=[[], [{"description": "CINE FAN BLACK 9/18"},
                                                {"description": "OTRO 10/18"}]])

    assert asyncio.run(store.es_cuota_congelada(
        "user-id", "MC", "CINE FAN BLACK", 18, 10, date(2027, 2, 1))) is False
