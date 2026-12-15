"""
tests/test_shared_ledger_db.py — services/shared_ledger_db.py::SharedLedgerStore.

Cobertura mínima y puntual (no una suite completa del store): el filtro de
`_ORIGENES_NO_OFICIALES` en `listar_movimientos`, agregado el 19-ago-26 tras
encontrar en vivo que el backfill de Splitwise (`origen='sync'`) duplica
gastos que después se cargaron oficialmente (webapp/bot) -- ver docstring
del módulo. Sin este filtro, calc_balances_persona cuenta el mismo gasto
real dos veces.

No usa un pool real -- se monkeypatchea el cursor, mismo patrón que
tests/test_resumen_db.py y tests/test_categorias_db.py.
"""
import asyncio
import copy
from datetime import date, datetime
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo
import pytest

from services.shared_ledger_db import (
    CierrePeriodoSiguienteCerrado,
    ConflictoIdempotencia,
    ConflictoVersion,
    PeriodoCerradoConcurrente,
    SharedLedgerStore,
    SinGastosParaCerrar,
    resolver_actor_user_id,
)
import services.shared_ledger_db as shared_ledger_db
from finance.ledger_periodos import periodo_a_fecha, sumar_periodo
from services.personal_data_db import PersonalDataStore
import services.personal_data_mirror as personal_data_mirror

MARTIN = "41bfbfa0-6f02-5c97-82b9-39c7f5a1de14"
DANI = "ba08d6d4-088d-51f4-80e7-5fbf885bf5ee"
GROUP = "3d647f28-d3ef-5ce7-b462-19492754c543"


def _gasto(origen, source_ref, monto=100.0):
    return {
        "id": source_ref, "paid_by": DANI, "occurred_on": date(2026, 8, 18),
        "description": source_ref, "category": "Hogar", "currency": "ARS", "amount": monto,
        "split_mode": "equal", "deleted_at": None, "period": "ago-26", "recurrence_id": None,
        "occurrence_n": None, "occurrences_total": None, "origen": origen,
        "created_by": DANI, "version": 1, "updated_at": None, "created_at": datetime(2026, 8, 18),
    }


def _pago(source_ref, monto=100.0):
    return {
        "id": source_ref, "paid_by": DANI, "paid_to": MARTIN, "occurred_on": date(2026, 8, 18),
        "currency": "ARS", "amount": monto, "deleted_at": None, "created_by": DANI,
        "created_at": datetime(2026, 8, 18), "source_ref": source_ref, "period": "jul-26",
    }


def _store_con(gastos: list[dict], pagos: list[dict] = None):
    store = SharedLedgerStore.__new__(SharedLedgerStore)
    store._ensure_open = AsyncMock()

    cur = AsyncMock()
    cur.execute = AsyncMock()
    cur.fetchall = AsyncMock(side_effect=[
        gastos,
        [],  # shared_expense_participants
        pagos or [],  # shared_settlements
    ])

    class _FakeCurCtx:
        async def __aenter__(self):
            return cur

        async def __aexit__(self, *a):
            return False

    class _FakeConn:
        def transaction(self):
            return self

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def cursor(self):
            return _FakeCurCtx()

    class _FakeConnCtx:
        async def __aenter__(self):
            return _FakeConn()

        async def __aexit__(self, *a):
            return False

    class _FakePool:
        def connection(self):
            return _FakeConnCtx()

    store._pool = _FakePool()
    return store


def _store_con_fetchalls(respuestas: list[list[dict]]):
    store = SharedLedgerStore.__new__(SharedLedgerStore)
    store._ensure_open = AsyncMock()
    cur = AsyncMock()
    cur.execute = AsyncMock()
    cur.fetchall = AsyncMock(side_effect=respuestas)

    class Ctx:
        def __init__(self, value): self.value = value
        async def __aenter__(self): return self.value
        async def __aexit__(self, *args): return False
    class Conn:
        def transaction(self): return Ctx(None)
        def cursor(self): return Ctx(cur)
    class Pool:
        def connection(self): return Ctx(Conn())

    store._pool = Pool()
    return store


def _store_con_cursor(*, fetchone=None, fetchall=None):
    store = SharedLedgerStore.__new__(SharedLedgerStore)
    store._ensure_open = AsyncMock()
    cur = AsyncMock()
    cur.execute = AsyncMock()
    cur.fetchone = AsyncMock(return_value=fetchone)
    cur.fetchall = AsyncMock(return_value=fetchall or [])

    class Ctx:
        def __init__(self, value): self.value = value
        async def __aenter__(self): return self.value
        async def __aexit__(self, *args): return False
    class Conn:
        def transaction(self): return Ctx(None)
        def cursor(self): return Ctx(cur)
    class Pool:
        def connection(self): return Ctx(Conn())

    store._pool = Pool()
    return store, cur


def test_cargar_compartido_completo_batchea_grupos_en_una_transaccion():
    group_otro = "67cad37a-c12e-590b-8239-88acba0a74b2"
    store = _store_con_fetchalls([
        [
            {"group_id": GROUP, "id": DANI, "email": None, "display_name": "Daniela"},
            {"group_id": group_otro, "id": "user-bea", "email": None, "display_name": "Bea"},
        ],
        [
            {"group_id": GROUP, "id": MARTIN, "email": None, "display_name": "Martin"},
            {"group_id": GROUP, "id": DANI, "email": None, "display_name": "Daniela"},
            {"group_id": group_otro, "id": MARTIN, "email": None, "display_name": "Martin"},
            {"group_id": group_otro, "id": "user-bea", "email": None, "display_name": "Bea"},
        ],
        [],  # shared_expenses
        [],  # shared_expense_participants
        [],  # shared_settlements
        [],  # shared_period_closures
        [],  # shared_recurrences
    ])

    resultado = asyncio.run(store.cargar_compartido_completo(MARTIN))

    assert [r["group_id"] for r in resultado["relaciones"]] == [GROUP, group_otro]
    assert resultado["por_group_id"][GROUP]["persona_por_user_id"][DANI] == "Daniela"
    comandos = [llamada.args[0] for llamada in store._pool.connection().value.cursor().value.execute.await_args_list]
    assert sum("set_request_context" in comando for comando in comandos) == 1
    assert sum("group_id = ANY(%s)" in comando for comando in comandos) == 5


class TestCrearGastoRetornarInsertado:
    """13-sep-26: crear_gasto no exponía "insertado de cero vs. recuperado
    por ON CONFLICT" -- comentario propio en shared_ledger_pg.py ya lo
    anotaba desde el 9-sep-26 como pendiente. Sin esto,
    compartir_movimiento_pendiente hardcodeaba creado_ahora=True incluso en
    un retry idempotente, empujando una segunda entrada de /deshacer para
    un gasto que en los hechos no se volvió a crear."""

    def _kwargs(self, **overrides):
        base = dict(
            group_id="group-1", user_id=MARTIN, descripcion="Cena", categoria="Restaurantes",
            moneda="ARS", monto=1000.0, occurred_on=date(2026, 9, 1),
            pagado_por_user_id=MARTIN, participantes_user_ids=[MARTIN, DANI],
            modo="exacto", splits_por_user_id={
                MARTIN: {"amount": 500.0, "percentage": None},
                DANI: {"amount": 500.0, "percentage": None},
            },
            source_ref="gasto_manual:app:clave-1",
        )
        base.update(overrides)
        return base

    def test_alta_nueva_devuelve_insertado_true(self):
        store, cur = _store_con_cursor(fetchone={"id": "exp-nuevo"})
        cur.executemany = AsyncMock()

        resultado = asyncio.run(store.crear_gasto(
            **self._kwargs(), retornar_insertado=True))

        assert resultado == ("exp-nuevo", True)
        # Bug real (21-sep-26): set_request_context y el lock del grupo
        # mezclados en un mismo statement con CTEs hacían fallar el RLS del
        # INSERT que sigue (rol no-superuser) -- separados en dos
        # statements, el primero solo fija el contexto de sesión.
        assert "set_request_context" in cur.execute.await_args_list[0].args[0]
        assert "FOR UPDATE OF g" in cur.execute.await_args_list[1].args[0]

    def test_conflicto_existente_devuelve_insertado_false_sin_duplicar_participantes(self):
        store, cur = _store_con_cursor()
        # Primer fetchone (INSERT ... ON CONFLICT DO NOTHING RETURNING id):
        # None -- ya existía. Segundo fetchone (SELECT de fallback): la
        # fila real.
        cur.fetchone.side_effect = [None, {"id": "exp-existente"}]

        resultado = asyncio.run(store.crear_gasto(
            **self._kwargs(), retornar_insertado=True))

        assert resultado == ("exp-existente", False)
        cur.executemany.assert_not_called()

    def test_sin_retornar_insertado_mantiene_contrato_de_string(self):
        # El otro caller (webapp/backend/shared_ledger_pg.py::ledger_crear)
        # nunca manda source_ref y sigue esperando solo el id como string.
        store, cur = _store_con_cursor(fetchone={"id": "exp-nuevo"})
        cur.executemany = AsyncMock()

        resultado = asyncio.run(store.crear_gasto(**self._kwargs(source_ref=None)))

        assert resultado == "exp-nuevo"


class TestConexionesMutuas:
    def test_asignar_email_propaga_confirmacion_y_devuelve_target(self):
        store, cur = _store_con_cursor(fetchone={
            "resultado": "confirmation_required",
            "real_user_id": DANI,
            "real_display_name": "Daniela Castillo",
            "connection_request_id": None,
        })

        resultado = asyncio.run(store.asignar_email_integrante(
            MARTIN, "placeholder-bea", "bea@example.com", True,
        ))

        assert resultado["resultado"] == "confirmation_required"
        assert resultado["real_user_id"] == DANI
        assert cur.execute.await_args_list[-1].args[1] == (
            MARTIN, "placeholder-bea", "bea@example.com", True,
        )

    def test_listar_conexiones_resuelve_rol_y_nombres(self):
        store, _ = _store_con_cursor(fetchall=[{
            "id": "req-1", "placeholder_user_id": "placeholder-bea",
            "placeholder_name": "Bea", "real_user_id": DANI,
            "real_name": "Daniela Castillo", "initiated_by": MARTIN,
            "initiator_name": "Martin", "actor_name": "Martin",
            "status": "pending", "created_at": datetime(2026, 9, 9),
            "resolved_at": None,
        }])

        conexiones = asyncio.run(store.listar_conexiones(DANI))

        assert conexiones == [{
            "id": "req-1", "rol": "recibido", "placeholder_name": "Bea",
            "real_name": "Daniela Castillo", "actor_name": "Martin",
            "status": "pending", "created_at": "2026-09-09T00:00:00",
            "resolved_at": None,
        }]

    @pytest.mark.parametrize(
        ("metodo", "funcion"),
        [("aceptar_conexion", "fusionar_integrante"),
         ("rechazar_conexion", "rechazar_conexion")],
    )
    def test_resolver_invoca_la_funcion_sql_en_una_transaccion(self, metodo, funcion):
        store, cur = _store_con_cursor()

        asyncio.run(getattr(store, metodo)("req-1", DANI))

        assert cur.execute.await_args_list[-1].args == (
            f"SELECT fincheck.{funcion}(%s, %s)", ("req-1", DANI),
        )


class TestRelaciones:
    RELACIONES = [
        {"group_id": GROUP, "id": DANI, "email": "dani@example.com",
         "display_name": "Daniela Castillo"},
        {"group_id": "group-bea", "id": "uid-bea", "email": None, "display_name": "Bea"},
    ]

    def test_listar_relaciones_devuelve_multiples_grupos(self):
        store = _store_con_fetchalls([self.RELACIONES])

        relaciones = asyncio.run(store.listar_relaciones(MARTIN))

        assert relaciones == [
            {"user_id": DANI, "full_name": "Daniela Castillo", "first_name": "Daniela",
             "id": DANI, "nombre": "Daniela Castillo", "group_id": GROUP},
            {"user_id": "uid-bea", "full_name": "Bea", "first_name": "Bea",
             "id": "uid-bea", "nombre": "Bea", "group_id": "group-bea"},
        ]

    def test_sin_contraparte_conserva_el_primer_grupo_martin_daniela(self):
        miembros = [
            {"id": MARTIN, "email": "martin@example.com", "display_name": "Martin"},
            {"id": DANI, "email": "dani@example.com", "display_name": "Daniela"},
        ]
        store = _store_con_fetchalls([self.RELACIONES, miembros])

        group_id, persona_por_uid, _ = asyncio.run(store.group_y_personas(MARTIN))

        assert group_id == GROUP
        assert persona_por_uid == {MARTIN: "Martin", DANI: "Daniela"}

    def test_contraparte_bea_selecciona_su_grupo(self):
        miembros = [
            {"id": MARTIN, "email": "martin@example.com", "display_name": "Martin"},
            {"id": "uid-bea", "email": None, "display_name": "Bea"},
        ]
        store = _store_con_fetchalls([self.RELACIONES, miembros])

        group_id, persona_por_uid, _ = asyncio.run(
            store.group_y_personas(MARTIN, contraparte_user_id="uid-bea")
        )

        assert group_id == "group-bea"
        assert persona_por_uid["uid-bea"] == "Bea"


class TestListarMovimientosFiltraNoOficiales:
    def test_excluye_origen_sync_import_splitwise(self):
        store = _store_con([
            _gasto("sync", "sw-1"), _gasto("import", "imp-1"), _gasto("splitwise", "swl-1"),
            _gasto("registros", "lg-1"), _gasto(None, "lg-2"),
        ])
        movs = asyncio.run(store.listar_movimientos(GROUP, MARTIN))
        assert {m["id"] for m in movs} == {"lg-1", "lg-2"}

    def test_duplicado_sync_no_se_suma_al_balance(self):
        # mismo gasto real cargado dos veces: una vez importado de
        # Splitwise, otra vez oficial -- solo la oficial debe contar.
        store = _store_con([_gasto("sync", "sw-dup", monto=110743.0), _gasto("registros", "lg-dup", monto=110743.0)])
        movs = asyncio.run(store.listar_movimientos(GROUP, MARTIN))
        assert len(movs) == 1
        assert movs[0]["id"] == "lg-dup"

    def test_excluye_settlements_con_source_ref_sw(self):
        # shared_settlements no tiene columna origen -- el mismo criterio
        # se aplica por source_ref empezando con "sw-".
        store = _store_con([], pagos=[_pago("sw-1000000003"), _pago("lg-pago-1")])
        movs = asyncio.run(store.listar_movimientos(GROUP, MARTIN))
        assert {m["id"] for m in movs} == {"lg-pago-1"}
        assert movs[0]["periodo"] == "jul-26"


class TestFilaAMovimientoIncluyePartes:
    """"partes" (1-sep-26, pedido de Martin: "que en GC no diga solo el
    total de cada gasto, sino cuánto corresponde a cada uno") -- reusa
    finance/split_ledger.py::compute_shares, el MISMO motor que ya usa
    calc_balances_persona para los saldos reales, así el número mostrado
    en la webapp nunca puede desviarse del que de verdad mueve el saldo."""

    PERSONAS = {MARTIN: "Martin", DANI: "Daniela"}

    def test_modo_igual_reparte_por_partes_iguales(self):
        fila = _gasto("registros", "lg-1", monto=100.0)
        participantes = [{"user_id": MARTIN}, {"user_id": DANI}]

        mov = SharedLedgerStore._fila_a_movimiento(fila, participantes)

        assert mov["partes"] == {MARTIN: 50.0, DANI: 50.0}

    def test_modo_igual_el_resto_del_redondeo_va_al_pagador(self):
        fila = _gasto("registros", "lg-2", monto=100.01)  # paid_by=DANI
        participantes = [{"user_id": MARTIN}, {"user_id": DANI}]

        mov = SharedLedgerStore._fila_a_movimiento(fila, participantes)

        assert mov["partes"][DANI] == 50.01
        assert mov["partes"][MARTIN] == 50.0

    def test_modo_exacto_usa_share_amount_real(self):
        fila = _gasto("registros", "lg-3", monto=100.0)
        fila["split_mode"] = "exact"
        participantes = [
            {"user_id": MARTIN, "share_amount": 30.0},
            {"user_id": DANI, "share_amount": 70.0},
        ]

        mov = SharedLedgerStore._fila_a_movimiento(fila, participantes)

        assert mov["partes"] == {MARTIN: 30.0, DANI: 70.0}


class TestEliminadoEn:
    """Bug real reportado por Martin (20-ago-26): la Papelera de la webapp
    no mostraba "Borrado el ..." para movimientos de Postgres -- deleted_at
    nunca se traducía a un campo de salida (a diferencia de creado_en/
    actualizado_en, que sí)."""

    def test_gasto_en_papelera_expone_eliminado_en_en_hora_argentina(self):
        gasto = _gasto("registros", "lg-1")
        gasto["deleted_at"] = datetime(2026, 8, 21, 2, 15, tzinfo=ZoneInfo("UTC"))
        store = _store_con([gasto])
        movs = asyncio.run(store.listar_movimientos(GROUP, MARTIN, incluir_papelera=True))
        # UTC 02:15 del 21-ago -- Argentina (UTC-3) es 23:15 del 20-ago.
        assert movs[0]["eliminado_en"] == "20/08/2026 23:15"

    def test_gasto_activo_no_tiene_eliminado_en(self):
        store = _store_con([_gasto("registros", "lg-1")])
        movs = asyncio.run(store.listar_movimientos(GROUP, MARTIN))
        assert movs[0]["eliminado_en"] is None

    def test_pago_en_papelera_expone_eliminado_en_en_hora_argentina(self):
        pago = _pago("lg-pago-1")
        pago["deleted_at"] = datetime(2026, 8, 21, 2, 15, tzinfo=ZoneInfo("UTC"))
        store = _store_con([], pagos=[pago])
        movs = asyncio.run(store.listar_movimientos(GROUP, MARTIN, incluir_papelera=True))
        assert movs[0]["eliminado_en"] == "20/08/2026 23:15"


def test_crear_recurrencia_con_gastos_revierte_todo_si_falla_una_ocurrencia():
    store = SharedLedgerStore.__new__(SharedLedgerStore)
    store._ensure_open = AsyncMock()
    estado = {"recurrencias": [], "gastos": []}
    sqls = []

    class Cursor:
        def __init__(self):
            self.ultimo = None
        async def execute(self, sql, params=None):
            sqls.append(sql)
            self.ultimo = sql
            if "INSERT INTO fincheck.shared_recurrences" in sql:
                estado["recurrencias"].append("rec-1")
        async def fetchone(self):
            return {"id": "rec-1"} if "shared_recurrences" in self.ultimo else {"id": "exp-1"}
        async def executemany(self, sql, params, returning=False):
            # Las ocurrencias van en una tanda: la segunda falla a mitad.
            self.ultimo = sql
            if "INSERT INTO fincheck.shared_expenses" in sql:
                for _ in params:
                    if estado["gastos"]:
                        raise RuntimeError("fallo simulado a mitad de la serie")
                    estado["gastos"].append("exp-1")
        def nextset(self):
            return False

    cursor = Cursor()
    class Ctx:
        async def __aenter__(self): return self.value
        async def __aexit__(self, exc_type, exc, tb): return False
    class Transaction(Ctx):
        value = None
        async def __aexit__(self, exc_type, exc, tb):
            if exc_type:
                estado["recurrencias"].clear()
                estado["gastos"].clear()
            return False
    class Conn:
        def transaction(self): return Transaction()
        def cursor(self):
            ctx = Ctx(); ctx.value = cursor; return ctx
    class Pool:
        def connection(self):
            ctx = Ctx(); ctx.value = Conn(); return ctx
    store._pool = Pool()

    kwargs = dict(
        group_id=GROUP, user_id=MARTIN, descripcion="Serie", categoria="Hogar", moneda="ARS",
        pagado_por_user_id=MARTIN, participantes_user_ids=[MARTIN, DANI], modo="igual",
        splits_persona=None, recurrence_type="fija", total_occurrences=2,
        amount=200, amount_type="total", start_period="ago-26",
        gastos=[{
            "descripcion": f"Serie ({n}/2)", "occurred_on": date(2026, 7 + n, 1), "monto": 100,
            "periodo": "ago-26", "occurrence_n": n, "occurrences_total": 2,
            "splits_por_user_id": {MARTIN: {"amount": 50}, DANI: {"amount": 50}},
        } for n in (1, 2)],
    )
    with pytest.raises(RuntimeError, match="fallo simulado"):
        asyncio.run(store.crear_recurrencia_con_gastos(**kwargs))
    assert estado == {"recurrencias": [], "gastos": []}
    # set_request_context y el lock son statements separados (21-sep-26,
    # fix de RLS) -- el primero fija el contexto, el segundo toma el lock.
    assert "set_request_context" in sqls[0]
    assert "FOR UPDATE OF g" in sqls[1]


def _store_materializador(recurrencias: list[dict], ocurrencias: dict[str, list[int]]):
    store = SharedLedgerStore.__new__(SharedLedgerStore)
    store._ensure_open = AsyncMock()
    estado = {
        "ocurrencias": copy.deepcopy(ocurrencias), "participantes": [],
        "creadas": [], "sqls": [],
    }

    class Cursor:
        def __init__(self):
            self.fetchone_value = None
            self.fetchall_value = []

        async def execute(self, sql, params=None):
            estado["sqls"].append(sql)
            self.fetchone_value = None
            self.fetchall_value = []
            if "SELECT r.*" in sql:
                self.fetchall_value = copy.deepcopy(recurrencias)
            elif "SELECT occurrence_n" in sql:
                numeros = estado["ocurrencias"].get(str(params[0]), [])
                self.fetchone_value = {"occurrence_n": max(numeros)} if numeros else None
            elif "SELECT u.id, u.email" in sql:
                self.fetchall_value = [
                    {"id": MARTIN, "email": "martin@example.com", "display_name": "Martin"},
                    {"id": DANI, "email": "dani@example.com", "display_name": "Daniela"},
                ]
            elif "INSERT INTO fincheck.shared_expenses" in sql:
                recurrence_id, occurrence_n = str(params[10]), int(params[11])
                numeros = estado["ocurrencias"].setdefault(recurrence_id, [])
                if occurrence_n in numeros:
                    return
                numeros.append(occurrence_n)
                expense_id = f"exp-{recurrence_id}-{occurrence_n}"
                estado["creadas"].append((recurrence_id, occurrence_n, params[9]))
                self.fetchone_value = {"id": expense_id}

        async def fetchone(self):
            return self.fetchone_value

        async def fetchall(self):
            return self.fetchall_value

        async def executemany(self, sql, params):
            estado["participantes"].extend(params)

    class Ctx:
        def __init__(self, value=None): self.value = value
        async def __aenter__(self): return self.value
        async def __aexit__(self, *args): return False

    class Conn:
        def transaction(self): return Ctx()
        def cursor(self): return Ctx(Cursor())

    class Pool:
        def connection(self): return Ctx(Conn())

    store._pool = Pool()
    return store, estado


def _recurrencia(tipo="mensual", archived_at=None, total_occurrences=None):
    return {
        "id": "rec-1", "group_id": GROUP, "description": "Expensas",
        "category": "Hogar", "currency": "ARS", "paid_by": MARTIN,
        "participant_ids": [MARTIN, DANI], "split_mode": "equal", "splits": {},
        "recurrence_type": tipo, "total_occurrences": total_occurrences,
        "created_by": MARTIN, "archived_at": archived_at, "created_at": datetime(2026, 8, 1),
        "amount": 1000, "amount_type": "cuota", "start_period": "ago-26",
    }


class TestMaterializarProximasRecurrencias:
    def test_genera_la_ocurrencia_faltante_del_mes_siguiente(self):
        store, estado = _store_materializador([_recurrencia()], {"rec-1": [1]})
        creadas = asyncio.run(store.materializar_proximas_recurrencias(MARTIN, "sep-26"))
        assert [(c["occurrence_n"], c["periodo"]) for c in creadas] == [(2, "sep-26")]
        assert estado["ocurrencias"]["rec-1"] == [1, 2]
        assert len(estado["participantes"]) == 2
        # set_request_context y el lock son statements separados (21-sep-26,
        # fix de RLS) -- el primero fija el contexto, el segundo toma el lock.
        assert "set_request_context" in estado["sqls"][0]
        assert "FOR UPDATE OF g" in estado["sqls"][1]

    def test_correrlo_dos_veces_no_duplica(self):
        store, estado = _store_materializador([_recurrencia()], {"rec-1": [1]})
        primera = asyncio.run(store.materializar_proximas_recurrencias(MARTIN, "sep-26"))
        segunda = asyncio.run(store.materializar_proximas_recurrencias(MARTIN, "sep-26"))
        assert len(primera) == 1
        assert segunda == []
        assert estado["ocurrencias"]["rec-1"] == [1, 2]

    def test_archivada_no_genera(self):
        store, estado = _store_materializador(
            [_recurrencia(archived_at=datetime(2026, 8, 20))], {"rec-1": [1]},
        )
        assert asyncio.run(store.materializar_proximas_recurrencias(MARTIN, "sep-26")) == []
        assert estado["creadas"] == []

    @pytest.mark.parametrize("campos", [
        {"amount": None}, {"start_period": None}, {"start_period": "basura"},
    ])
    def test_plantilla_historica_invalida_se_omite_y_no_aborta_el_lote(self, campos):
        invalida = {**_recurrencia(), "id": "rec-malo", **campos}
        valida = {**_recurrencia(), "id": "rec-ok"}
        store, estado = _store_materializador(
            [invalida, valida], {"rec-malo": [1], "rec-ok": [1]},
        )
        creadas = asyncio.run(store.materializar_proximas_recurrencias(MARTIN, "sep-26"))
        assert [c["recurrence_id"] for c in creadas] == ["rec-ok"]

    def test_fija_agotada_no_genera(self):
        store, estado = _store_materializador(
            [_recurrencia(tipo="fija", total_occurrences=2)], {"rec-1": [1, 2]},
        )
        assert asyncio.run(store.materializar_proximas_recurrencias(MARTIN, "oct-26")) == []
        assert estado["creadas"] == []


def _store_transaccional(cursor, estado):
    store = SharedLedgerStore.__new__(SharedLedgerStore)
    store._ensure_open = AsyncMock()

    class Ctx:
        def __init__(self, value=None):
            self.value = value
        async def __aenter__(self):
            return self.value
        async def __aexit__(self, exc_type, exc, tb):
            return False

    class Transaction:
        async def __aenter__(self):
            self.inicial = copy.deepcopy(estado)
        async def __aexit__(self, exc_type, exc, tb):
            if exc_type:
                estado.clear()
                estado.update(self.inicial)
            return False

    class Conn:
        def transaction(self):
            return Transaction()
        def cursor(self):
            return Ctx(cursor)

    class Pool:
        def connection(self):
            return Ctx(Conn())

    store._pool = Pool()
    return store


def test_crear_persona_bilateral_invoca_funcion_0019_y_devuelve_ids():
    estado = {"sql": "", "params": None}

    class Cursor:
        async def execute(self, sql, params=None):
            if "crear_persona_bilateral" in sql:
                estado["sql"], estado["params"] = sql, params
        async def fetchone(self):
            return {"persona_id": "uid-bea", "group_id": "group-bea"}

    store = _store_transaccional(Cursor(), estado)
    resultado = asyncio.run(store.crear_persona_bilateral(
        MARTIN, "Bea", "bea@example.com",
    ))

    assert resultado == ("uid-bea", "group-bea")
    assert estado["params"] == (MARTIN, "Bea", "bea@example.com")


def test_resolver_card_signature_devuelve_persona_ya_tageada():
    class Cursor:
        async def execute(self, sql, params=None):
            pass
        async def fetchone(self):
            return {"persona_user_id": "uid-bea"}

    store = _store_transaccional(Cursor(), {})
    resultado = asyncio.run(store.resolver_card_signature(MARTIN, "VISA", "7102"))

    assert resultado == "uid-bea"


def test_resolver_card_signature_devuelve_none_si_no_esta_tageado():
    class Cursor:
        async def execute(self, sql, params=None):
            pass
        async def fetchone(self):
            return None

    store = _store_transaccional(Cursor(), {})
    resultado = asyncio.run(store.resolver_card_signature(MARTIN, "VISA", "0000"))

    assert resultado is None


def test_tagear_card_signature_hace_upsert():
    estado = {"sql": "", "params": None, "alias_sql": "", "alias_params": None}

    class Cursor:
        async def execute(self, sql, params=None):
            if "INSERT INTO fincheck.card_aliases" in sql:
                estado["alias_sql"], estado["alias_params"] = sql, params
            if "INSERT INTO fincheck.card_signatures" in sql:
                estado["sql"], estado["params"] = sql, params
        async def fetchone(self):
            return None  # sin fila en card_pending -- no era una tarjeta pendiente

    store = _store_transaccional(Cursor(), estado)
    asyncio.run(store.tagear_card_signature(MARTIN, "VISA", "7102", "uid-bea"))

    assert "ON CONFLICT (titular_user_id, banco, identificador)" in estado["sql"]
    assert estado["params"] == (MARTIN, "VISA", "7102", "uid-bea")
    assert "ON CONFLICT (alias_normalized, bank)" in estado["alias_sql"]
    assert estado["alias_params"] == (MARTIN, "VISA", "VISA")
    assert "NULL" in estado["alias_sql"]


def test_alias_tageado_resuelve_variantes_reales_de_las_cuatro_hojas(monkeypatch):
    """Integración del SQL de tageo con la resolución usada por el mirror.

    La respuesta del SELECT se deriva de las filas realmente insertadas por
    tagear_card_signature en este cursor stateful; no se prefabrica el
    resultado de resolver_card_alias.
    """
    estado = {
        "aliases": {},
        "cards": {
            "VISA": "card-visa", "MC": "card-mc",
            "MP": "card-mp", "AMEX": "card-amex",
        },
        "siguiente_fila": None,
    }

    class Cursor:
        async def execute(self, sql, params=None):
            if "INSERT INTO fincheck.card_aliases" in sql:
                titular_user_id, alias, network = params
                estado["aliases"][(titular_user_id, alias.strip().lower(), None)] = network.strip().upper()
            elif "FROM fincheck.card_aliases ca" in sql:
                user_id, alias_normalized, bank = params
                network = estado["aliases"].get((user_id, alias_normalized, bank))
                if network is None:
                    network = estado["aliases"].get((user_id, alias_normalized, None))
                card_id = estado["cards"].get(network)
                estado["siguiente_fila"] = {"id": card_id} if card_id else None
            elif "DELETE FROM fincheck.card_pending" in sql:
                estado["siguiente_fila"] = None

        async def fetchone(self):
            return estado["siguiente_fila"]

    tageo_store = _store_transaccional(Cursor(), estado)
    personal_store = PersonalDataStore.__new__(PersonalDataStore)
    personal_store._ensure_open = AsyncMock()
    personal_store._pool = tageo_store._pool
    monkeypatch.setattr(personal_data_mirror, "_store", personal_store)

    async def escenario():
        await tageo_store.tagear_card_signature(MARTIN, "VISA", "7102", "uid-bea")
        await tageo_store.tagear_card_signature(MARTIN, "MC", "FERREYRA J", MARTIN)
        await tageo_store.tagear_card_signature(MARTIN, "MP", "MP", MARTIN)
        await tageo_store.tagear_card_signature(MARTIN, "AMEX", "AMEX", MARTIN)
        return {
            texto: await personal_data_mirror._resolver_card_id(MARTIN, texto)
            for texto in (
                "MASTER", "MC", "Visa ", "MASTERCARD", "MASTER CARD",
                "MP", "Mercado Pago", "MercadoPago", "AMEX",
            )
        }

    assert asyncio.run(escenario()) == {
        "MASTER": "card-mc",
        "MC": "card-mc",
        "Visa ": "card-visa",
        "MASTERCARD": "card-mc",
        "MASTER CARD": "card-mc",
        "MP": "card-mp",
        "Mercado Pago": "card-mp",
        "MercadoPago": "card-mp",
        "AMEX": "card-amex",
    }


def test_tagear_card_signature_devuelve_la_fila_pendiente_borrada():
    """26-ago-26: el caller (webapp/backend/main.py) usa esto para escribir
    el lump-sum retroactivo -- ver TestTarjetasClasificarLumpSumRetroactivo
    en test_webapp_backend.py."""
    class Cursor:
        async def execute(self, sql, params=None):
            pass
        async def fetchone(self):
            return {"nombre_pdf": "FERREYRA BEA", "monto_texto": "28.111,00", "mes_str": "ago-26"}

    store = _store_transaccional(Cursor(), {})
    resultado = asyncio.run(store.tagear_card_signature(MARTIN, "VISA", "7102", "uid-bea"))

    assert resultado == {"nombre_pdf": "FERREYRA BEA", "monto_texto": "28.111,00", "mes_str": "ago-26"}


def test_listar_card_signatures_devuelve_todas_incluida_la_propia():
    """26-ago-26: a diferencia de listar_adicionales (excluye al titular),
    esta lista SÍ incluye tarjetas marcadas "es mía" -- Martin tiene que
    poder ver y corregir también una autoasignación equivocada."""
    class Cursor:
        async def execute(self, sql, params=None):
            pass
        async def fetchall(self):
            return [
                {"banco": "VISA", "identificador": "7102", "persona_user_id": "uid-bea", "display_name": "Bea"},
                {"banco": "VISA", "identificador": "7101", "persona_user_id": MARTIN, "display_name": "Martin"},
            ]

    store = _store_transaccional(Cursor(), {})
    resultado = asyncio.run(store.listar_card_signatures(MARTIN))

    assert resultado == [
        {"banco": "VISA", "identificador": "7102", "user_id": "uid-bea", "full_name": "Bea", "first_name": "Bea", "persona_user_id": "uid-bea", "persona_nombre": "Bea"},
        {"banco": "VISA", "identificador": "7101", "user_id": MARTIN, "full_name": "Martin", "first_name": "Martin", "persona_user_id": MARTIN, "persona_nombre": "Martin"},
    ]


def test_listar_adicionales_devuelve_personas_distintas_del_titular():
    class Cursor:
        async def execute(self, sql, params=None):
            pass
        async def fetchall(self):
            return [
                {"persona_user_id": "2b4bae40-0888-5685-bbd7-0d56454d2e2e", "display_name": "Ramiro"},
                {"persona_user_id": "uid-bea", "display_name": "Bea"},
            ]

    store = _store_transaccional(Cursor(), {})
    resultado = asyncio.run(store.listar_adicionales(MARTIN))

    assert resultado == [
        {"user_id": "2b4bae40-0888-5685-bbd7-0d56454d2e2e", "full_name": "Ramiro", "first_name": "Ramiro", "persona_user_id": "2b4bae40-0888-5685-bbd7-0d56454d2e2e", "nombre": "Ramiro"},
        {"user_id": "uid-bea", "full_name": "Bea", "first_name": "Bea", "persona_user_id": "uid-bea", "nombre": "Bea"},
    ]


def test_listar_adicionales_vacio_sin_tarjetas_tageadas():
    class Cursor:
        async def execute(self, sql, params=None):
            pass
        async def fetchall(self):
            return []

    store = _store_transaccional(Cursor(), {})
    resultado = asyncio.run(store.listar_adicionales(MARTIN))

    assert resultado == []


def test_nombre_persona_devuelve_display_name():
    class Cursor:
        async def execute(self, sql, params=None):
            pass
        async def fetchone(self):
            return {"display_name": "Bea"}

    store = _store_transaccional(Cursor(), {})
    resultado = asyncio.run(store.nombre_persona(MARTIN, "uid-bea"))

    assert resultado == "Bea"


def test_nombre_persona_usa_display_name_ramiro_sin_alias():
    class Cursor:
        async def execute(self, sql, params=None):
            pass
        async def fetchone(self):
            return {"display_name": "Ramiro"}

    store = _store_transaccional(Cursor(), {})
    resultado = asyncio.run(store.nombre_persona(
        MARTIN, "2b4bae40-0888-5685-bbd7-0d56454d2e2e"))

    assert resultado == "Ramiro"


def test_nombre_persona_none_si_no_existe():
    class Cursor:
        async def execute(self, sql, params=None):
            pass
        async def fetchone(self):
            return None

    store = _store_transaccional(Cursor(), {})
    resultado = asyncio.run(store.nombre_persona(MARTIN, "uid-inexistente"))

    assert resultado is None


def test_pago_multiparte_revierte_la_primera_parte_si_falla_la_segunda():
    estado = {"settlements": []}

    class Cursor:
        async def execute(self, sql, params=None):
            if "INSERT INTO fincheck.shared_settlements" not in sql:
                return
            if len(estado["settlements"]) == 1:
                raise RuntimeError("fallo simulado en segunda parte")
            estado["settlements"].append(params)

    store = _store_transaccional(Cursor(), estado)
    with pytest.raises(RuntimeError, match="segunda parte"):
        asyncio.run(store.crear_settlements(
            group_id=GROUP, user_id=MARTIN, paid_by_user_id=DANI,
            paid_to_user_id=MARTIN, currency="ARS", occurred_on=date(2026, 8, 18),
            partes=[
                {"periodo": "jul-26", "monto": 100.0},
                {"periodo": "ago-26", "monto": 200.0},
            ],
            idempotency_key="pago-rollback",
        ))
    assert estado["settlements"] == []


@pytest.mark.parametrize(
    ("metodo", "fragmento"),
    [
        ("marcar_papelera_settlement", "SET deleted_at=now()"),
        ("restaurar_settlement", "SET deleted_at=NULL"),
    ],
)
def test_papelera_de_settlement_actualiza_la_tabla_de_pagos(metodo, fragmento):
    estado = {"sql": "", "params": None}

    class Cursor:
        async def execute(self, sql, params=None):
            if "UPDATE fincheck.shared_settlements" in sql:
                estado["sql"] = sql
                estado["params"] = params
        async def fetchone(self):
            # Fila afectada (no bloqueada por un cierre) -- solo se prueba
            # el UPDATE en sí, ver test_shared_ledger_pg.py para el caso
            # PeriodoCerradoConcurrente.
            return {"id": "stl-1"}

    store = _store_transaccional(Cursor(), estado)
    asyncio.run(getattr(store, metodo)("stl-1", MARTIN))

    assert fragmento in estado["sql"]
    assert estado["params"] == ("stl-1",)


@pytest.mark.parametrize(
    ("metodo", "args"),
    [
        ("marcar_papelera_gasto", ("exp-1", MARTIN)),
        ("restaurar_gasto", ("exp-1", MARTIN)),
        ("marcar_papelera_settlement", ("stl-1", MARTIN)),
        ("restaurar_settlement", ("stl-1", MARTIN)),
    ],
)
def test_escritura_aborta_si_el_periodo_se_cerro_justo_antes(metodo, args):
    """Bug real de concurrencia (1-sep-26, hallazgo de Codex): el chequeo de
    "¿está cerrado?" y la escritura eran dos transacciones separadas -- si
    alguien cerraba el período en el medio, la escritura se aplicaba igual
    sobre un período ya cerrado, sin que nadie se enterara. Ahora el UPDATE
    mismo excluye filas de un período cerrado (0 filas afectadas) y el
    caller distingue esto de "no existe" consultando si hay un cierre
    activo para esa fila -- acá lo simulamos devolviendo None en el primer
    fetchone (el UPDATE no afectó nada) y una fila en el segundo (sí hay un
    cierre activo)."""
    class Cursor:
        def __init__(self):
            self.llamadas = 0

        async def execute(self, sql, params=None):
            pass

        async def fetchone(self):
            self.llamadas += 1
            return None if self.llamadas == 1 else {"periodo_cerrado": True}

    store = _store_transaccional(Cursor(), {})
    with pytest.raises(PeriodoCerradoConcurrente):
        asyncio.run(getattr(store, metodo)(*args))


def test_crear_settlements_toma_el_mutex_de_grupo_antes_de_escribir():
    """Gap de cobertura real (auditoría 19-sep-26): de los 6 métodos de
    escritura protegidos por `_bloquear_grupo`, crear_settlements era el
    único sin un test que confirmara que el lock es la PRIMERA sentencia --
    los otros 5 (crear_gasto, crear_recurrencia_con_gastos,
    materializar_proximas_recurrencias, marcar_papelera_gasto,
    editar_gasto/futuras) sí lo tienen. Sin este assert, un refactor que
    reordene el lock después de un INSERT/SELECT rompería la garantía de
    exclusión mutua entre pagar y cerrar mes sin que ningún test lo note."""
    class Cursor:
        def __init__(self):
            self.sqls = []

        async def execute(self, sql, params=None):
            self.sqls.append(sql)

        async def fetchall(self):
            return [{
                "id": "stl-1", "paid_by": MARTIN, "paid_to": DANI, "amount": 300.0,
                "currency": "ARS", "occurred_on": date(2026, 8, 18), "period": "ago-26",
                "idempotency_part": 0,
            }]

        async def fetchone(self):
            return None  # sin cierre concurrente para esta clave

    cursor = Cursor()
    store = _store_transaccional(cursor, {})
    resultado = asyncio.run(store.crear_settlements(
        group_id="grp-1", user_id=MARTIN, paid_by_user_id=MARTIN,
        paid_to_user_id=DANI, currency="ARS", occurred_on=date(2026, 8, 18),
        partes=[{"periodo": "ago-26", "monto": 300.0}], idempotency_key="pago-test-mutex",
    ))

    assert resultado == [{"id": "stl-1", "periodo": "ago-26", "monto": 300.0}]
    # set_request_context y el lock son statements separados (21-sep-26,
    # fix de RLS) -- el primero fija el contexto, el segundo toma el lock.
    assert "set_request_context" in cursor.sqls[0]
    assert "FOR UPDATE OF g" in cursor.sqls[1]


def test_revertir_cierre_toma_el_mutex_de_grupo_antes_de_escribir():
    class Cursor:
        def __init__(self):
            self.sqls = []

        async def execute(self, sql, params=None):
            self.sqls.append(sql)

        async def fetchone(self):
            return {"carried_forward_expense_id": None}

    cursor = Cursor()
    store = _store_transaccional(cursor, {})
    assert asyncio.run(store.revertir_cierre("clo-1", MARTIN, GROUP)) is None
    assert "set_request_context" in cursor.sqls[0]
    assert "FOR UPDATE OF g" in cursor.sqls[1]
    assert "UPDATE fincheck.shared_period_closures" in cursor.sqls[2]


def test_editar_gasto_por_source_ref_toma_el_mutex_de_grupo_antes_de_escribir():
    """23-sep-26: sincronizar_gasto_manual (webapp/backend/shared_ledger_pg.py)
    convirtió este método -- antes sin ningún caller -- en una escritura real
    de shared_expenses disparada por la webapp. Sin el mutex de grupo reabre
    la misma carrera que revertir_cierre tenía hasta hoy."""
    class Cursor:
        def __init__(self):
            self.sqls = []

        async def execute(self, sql, params=None):
            self.sqls.append(sql)

        async def executemany(self, sql, params_seq):
            self.sqls.append(sql)

        async def fetchone(self):
            return {"id": "exp-1", "periodo_cerrado": False}

    cursor = Cursor()
    store = _store_transaccional(cursor, {})
    resultado = asyncio.run(store.editar_gasto_por_source_ref(
        group_id=GROUP, source_ref="gasto_manual:app:tx-1", user_id=MARTIN,
        descripcion="Cena", categoria="Hogar", moneda="ARS", monto=1000.0,
        occurred_on=date(2026, 9, 1), pagado_por_user_id=MARTIN,
        participantes_user_ids=[MARTIN, DANI],
        splits_por_user_id={MARTIN: {"amount": 600, "percentage": None},
                             DANI: {"amount": 400, "percentage": None}},
        modo="exacto", periodo="sep-26",
    ))
    assert resultado is True
    assert "set_request_context" in cursor.sqls[0]
    assert "FOR UPDATE OF g" in cursor.sqls[1]
    assert "shared_period_closures" in cursor.sqls[2]
    assert "UPDATE fincheck.shared_expenses" in cursor.sqls[3]


def test_editar_gasto_por_source_ref_manda_periodo_y_moneda_destino_a_la_query():
    """Hallazgo de la auditoría de cobertura del 26-sep-26: ningún test
    aislaba la rama de chequeo de período DESTINO de
    _gasto_abierto_por_source_ref (mismo patrón que ya tuvo un bug real en
    editar_gasto/editar_gastos_futuros, ver
    test_editar_gasto_guarda_el_periodo_destino_no_solo_el_origen) -- esto
    verifica que periodo/moneda lleguen de verdad a la query, no solo que
    el control de flujo sepa levantar PeriodoCerradoConcurrente (eso ya lo
    cubre test_escritura_por_source_ref_aborta_si_cerro_despues_del_prechequeo)."""
    capturado = {}

    class Cursor:
        def __init__(self):
            self.sqls = []

        async def execute(self, sql, params=None):
            self.sqls.append(sql)
            if "shared_period_closures" in sql and "e.source_ref=%s" in sql:
                capturado["sql"] = sql
                capturado["params"] = params

        async def executemany(self, sql, params_seq):
            self.sqls.append(sql)

        async def fetchone(self):
            return {"id": "exp-1", "periodo_cerrado": False}

    cursor = Cursor()
    store = _store_transaccional(cursor, {})
    asyncio.run(store.editar_gasto_por_source_ref(
        group_id=GROUP, source_ref="gasto_manual:app:tx-1", user_id=MARTIN,
        descripcion="Cena", categoria="Hogar", moneda="ARS", monto=1000.0,
        occurred_on=date(2026, 9, 1), pagado_por_user_id=MARTIN,
        participantes_user_ids=[MARTIN, DANI],
        splits_por_user_id={MARTIN: {"amount": 600, "percentage": None},
                             DANI: {"amount": 400, "percentage": None}},
        modo="exacto", periodo="sep-26",
    ))
    assert capturado["sql"].count("shared_period_closures") == 2
    # periodo_destino se usa dos veces (el IS NOT NULL del guard y el
    # c.period=%s de adentro); moneda_destino solo dentro del EXISTS de
    # destino -- el de origen compara contra e.currency, sin parámetro.
    assert capturado["params"].count("sep-26") == 2
    assert capturado["params"].count("ARS") == 1


def test_migrar_source_ref_toma_el_mutex_y_reasigna_gasto_y_recurrencia():
    """Hallazgo Alta de auditoría (11-oct-26): services/pdf_estado_cuenta.py
    la llama para reasignar una deuda de la identidad vieja (mail) a la
    nueva (PDF) antes de archivar la transacción vieja -- sin el mutex de
    grupo reabriría la misma carrera que las demás escrituras de
    shared_expenses."""
    class Cursor:
        def __init__(self):
            self.sqls = []

        async def execute(self, sql, params=None):
            self.sqls.append(sql)

        async def fetchone(self):
            return {"id": "exp-1"}

    cursor = Cursor()
    store = _store_transaccional(cursor, {})
    resultado = asyncio.run(store.migrar_source_ref(
        GROUP, "movimiento:mov-1", "gasto_manual:pdf:ext-1", MARTIN))
    assert resultado is True
    assert "set_request_context" in cursor.sqls[0]
    assert "FOR UPDATE OF g" in cursor.sqls[1]
    assert "UPDATE fincheck.shared_expenses" in cursor.sqls[2]
    assert "source_ref=%s" in cursor.sqls[2]
    assert "UPDATE fincheck.shared_recurrences" in cursor.sqls[3]
    assert "source_ref=%s" in cursor.sqls[3]


def test_migrar_source_ref_recurrencia_sola_confirma_la_identidad_nueva():
    """Mail recurrente -> PDF: la plantilla es la única fila que conserva
    la identidad externa; sus ocurrencias siguen unidas por recurrence_id."""
    class Cursor:
        def __init__(self):
            self.sqls = []
            self.resultados = iter([None, {"id": "rec-1"}])

        async def execute(self, sql, params=None):
            self.sqls.append(sql)

        async def fetchone(self):
            return next(self.resultados)

    cursor = Cursor()
    store = _store_transaccional(cursor, {})
    resultado = asyncio.run(store.migrar_source_ref(
        GROUP, "movimiento:mov-1", "gasto_manual:pdf:ext-1", MARTIN))

    assert resultado is True
    assert "UPDATE fincheck.shared_recurrences" in cursor.sqls[3]
    assert not any("recurrence_id" in sql and "UPDATE" in sql for sql in cursor.sqls)


def test_migrar_source_ref_sin_deuda_que_migrar_devuelve_false_no_es_error():
    """No encontrar ninguna fila con la identidad vieja es el caso normal
    (el consumo del mail no estaba compartido) -- no levanta excepción."""
    class Cursor:
        async def execute(self, sql, params=None):
            pass

        async def fetchone(self):
            return None

    store = _store_transaccional(Cursor(), {})
    resultado = asyncio.run(store.migrar_source_ref(
        GROUP, "movimiento:mov-1", "gasto_manual:pdf:ext-1", MARTIN))
    assert resultado is False


def test_migrar_source_ref_retry_confirma_destino_ya_migrado():
    class Cursor:
        def __init__(self):
            self.resultados = iter([None, None, {"id": "rec-1"}])

        async def execute(self, sql, params=None):
            pass

        async def fetchone(self):
            return next(self.resultados)

    store = _store_transaccional(Cursor(), {})
    resultado = asyncio.run(store.migrar_source_ref(
        GROUP, "movimiento:mov-1", "gasto_manual:pdf:ext-1", MARTIN))
    assert resultado is True


@pytest.mark.parametrize("filas,esperado", [
    ([{"id": "exp-1"}, None], "migrado"),
    ([None, None, {"id": "exp-1"}], "ya_existia"),
    ([None, None, None], None),
])
def test_migrar_source_ref_con_detalle_distingue_si_la_movio_esta_llamada(filas, esperado):
    """Auditoría 12-dic-26: Fase 5 solo revierte lo que movió ella misma."""
    class Cursor:
        def __init__(self):
            self.resultados = iter(filas)

        async def execute(self, sql, params=None):
            pass

        async def fetchone(self):
            return next(self.resultados)

    store = _store_transaccional(Cursor(), {})
    assert asyncio.run(store.migrar_source_ref(
        GROUP, "movimiento:mov-1", "gasto_manual:pdf:ext-1", MARTIN, detalle=True)) == esperado


def test_migrar_source_ref_identidad_igual_no_toca_la_base():
    """source_ref_viejo == source_ref_nuevo -- nada que migrar, no vale la
    pena tomar el mutex de grupo para un no-op."""
    class Cursor:
        async def execute(self, sql, params=None):
            raise AssertionError("no debería ejecutar ningún SQL")

    store = _store_transaccional(Cursor(), {})
    resultado = asyncio.run(store.migrar_source_ref(
        GROUP, "gasto_manual:pdf:ext-1", "gasto_manual:pdf:ext-1", MARTIN))
    assert resultado is False


def test_marcar_papelera_gasto_por_source_ref_toma_el_mutex_de_grupo():
    class Cursor:
        def __init__(self):
            self.sqls = []

        async def execute(self, sql, params=None):
            self.sqls.append(sql)

        async def fetchone(self):
            return {"id": "exp-1", "periodo_cerrado": False}

    cursor = Cursor()
    store = _store_transaccional(cursor, {})
    resultado = asyncio.run(store.marcar_papelera_gasto_por_source_ref(
        GROUP, "gasto_manual:app:tx-1", MARTIN))
    assert resultado is True
    assert "set_request_context" in cursor.sqls[0]
    assert "FOR UPDATE OF g" in cursor.sqls[1]
    assert "shared_period_closures" in cursor.sqls[2]
    assert "deleted_at=now()" in cursor.sqls[3]


def test_fecha_de_gasto_por_source_ref_lee_con_rls_y_devuelve_occurred_on():
    class Cursor:
        def __init__(self):
            self.sqls = []

        async def execute(self, sql, params=None):
            self.sqls.append(sql)

        async def fetchone(self):
            return {"occurred_on": date(2026, 9, 20), "period": "oct-26"}

    cursor = Cursor()
    store = _store_transaccional(cursor, {})
    assert asyncio.run(store.fecha_de_gasto_por_source_ref(
        GROUP, "gasto_manual:app:tx-1", MARTIN)) == (date(2026, 9, 20), "oct-26")
    assert "set_request_context" in cursor.sqls[0]
    assert "occurred_on" in cursor.sqls[1]


def test_restaurar_gasto_por_source_ref_toma_el_mutex_de_grupo():
    class Cursor:
        def __init__(self):
            self.sqls = []

        async def execute(self, sql, params=None):
            self.sqls.append(sql)

        async def fetchone(self):
            return {"id": "exp-1", "periodo_cerrado": False}

    cursor = Cursor()
    store = _store_transaccional(cursor, {})
    resultado = asyncio.run(store.restaurar_gasto_por_source_ref(
        GROUP, "gasto_manual:app:tx-1", MARTIN))
    assert resultado is True
    assert "set_request_context" in cursor.sqls[0]
    assert "FOR UPDATE OF g" in cursor.sqls[1]
    assert "shared_period_closures" in cursor.sqls[2]
    assert "deleted_at=NULL" in cursor.sqls[3]


@pytest.mark.parametrize("metodo", [
    "editar_gasto_por_source_ref",
    "marcar_papelera_gasto_por_source_ref",
    "restaurar_gasto_por_source_ref",
])
def test_escritura_por_source_ref_aborta_si_cerro_despues_del_prechequeo(metodo):
    class Cursor:
        def __init__(self):
            self.sqls = []

        async def execute(self, sql, params=None):
            self.sqls.append(sql)

        async def fetchone(self):
            return {"id": "exp-1", "periodo_cerrado": True}

    cursor = Cursor()
    store = _store_transaccional(cursor, {})
    if metodo == "editar_gasto_por_source_ref":
        llamada = store.editar_gasto_por_source_ref(
            group_id=GROUP, source_ref="movimiento:1", user_id=MARTIN,
            descripcion="Cena", categoria="Hogar", moneda="ARS", monto=1000.0,
            occurred_on=date(2026, 9, 1), pagado_por_user_id=MARTIN,
            participantes_user_ids=[MARTIN, DANI],
            splits_por_user_id={MARTIN: {"amount": 600}, DANI: {"amount": 400}},
            modo="exacto", periodo="sep-26",
        )
    else:
        llamada = getattr(store, metodo)(GROUP, "movimiento:1", MARTIN)

    with pytest.raises(PeriodoCerradoConcurrente):
        asyncio.run(llamada)
    assert "FOR UPDATE OF g" in cursor.sqls[1]
    assert "shared_period_closures" in cursor.sqls[2]
    assert not any("UPDATE fincheck.shared_expenses" in sql for sql in cursor.sqls)


def test_crear_settlements_aborta_si_el_periodo_se_cerro_justo_antes():
    """Hallazgo real de Codex (18-sep-26), sobre el guard del excedente
    agregado el mismo día: el prechequeo de existe_cierre_activo en el
    handler HTTP corre ANTES de esta transacción -- si alguien cierra el
    período justo en el medio, el INSERT de las partes se confirmaría
    igual sin un segundo chequeo DENTRO de la misma transacción. Ahora
    crear_settlements relee shared_period_closures antes de devolver, con
    el mismo criterio que _lanzar_si_periodo_cerro_gasto/settlement."""
    class Cursor:
        async def execute(self, sql, params=None):
            pass
        async def fetchall(self):
            return [{
                "id": "stl-1", "paid_by": MARTIN, "paid_to": DANI, "amount": 300.0,
                "currency": "ARS", "occurred_on": date(2026, 8, 18), "period": "ago-26",
                "idempotency_part": 0,
            }]
        async def fetchone(self):
            return {"periodo_cerrado": True}

    store = _store_transaccional(Cursor(), {})
    with pytest.raises(PeriodoCerradoConcurrente):
        asyncio.run(store.crear_settlements(
            group_id="grp-1", user_id=MARTIN, paid_by_user_id=MARTIN,
            paid_to_user_id=DANI, currency="ARS", occurred_on=date(2026, 8, 18),
            partes=[{"periodo": "ago-26", "monto": 300.0}], idempotency_key="pago-test-1",
        ))


def test_editar_gasto_aborta_si_el_periodo_se_cerro_justo_antes():
    class Cursor:
        def __init__(self):
            self.llamadas = 0

        async def execute(self, sql, params=None):
            pass

        async def fetchone(self):
            self.llamadas += 1
            return None if self.llamadas == 1 else {"periodo_cerrado": True}

    store = _store_transaccional(Cursor(), {})
    with pytest.raises(PeriodoCerradoConcurrente):
        asyncio.run(store.editar_gasto(
            expense_id="exp-1", user_id=MARTIN, version_esperada=1,
            descripcion="Plantas", categoria="Hogar", moneda="ARS", monto=1000,
            occurred_on=date(2026, 8, 1), pagado_por_user_id=MARTIN,
            participantes_user_ids=[MARTIN, DANI], modo="igual",
            splits_por_user_id={MARTIN: {"amount": 500}, DANI: {"amount": 500}},
            periodo="ago-26",
        ))


def test_editar_gasto_guarda_el_periodo_destino_no_solo_el_origen():
    """Bug real encontrado por Codex en la revisión (1-sep-26): el primer
    intento de este fix solo chequeaba el período ORIGEN del gasto -- una
    edición que lo MUEVE a un período ya cerrado (ej. corregir la fecha)
    no quedaba cubierta. El UPDATE guardado ahora lleva DOS condiciones
    NOT EXISTS (origen y destino); esto verifica que el parámetro nuevo
    (`periodo`/`moneda` destino) efectivamente se manda a la query, no
    solo que el control de flujo sepa levantar la excepción (eso ya lo
    cubre test_editar_gasto_aborta_si_el_periodo_se_cerro_justo_antes)."""
    capturado = {}

    class Cursor:
        async def execute(self, sql, params=None):
            if "UPDATE fincheck.shared_expenses e SET" in sql:
                capturado["sql"] = sql
                capturado["params"] = params

        async def fetchone(self):
            return {"version": 2}

        async def executemany(self, sql, params):
            return None

    store = _store_transaccional(Cursor(), {})
    asyncio.run(store.editar_gasto(
        expense_id="exp-1", user_id=MARTIN, version_esperada=1,
        descripcion="Plantas", categoria="Hogar", moneda="ARS", monto=1000,
        occurred_on=date(2026, 6, 1), pagado_por_user_id=MARTIN,
        participantes_user_ids=[MARTIN, DANI], modo="igual",
        splits_por_user_id={MARTIN: {"amount": 500}, DANI: {"amount": 500}},
        periodo="jun-26",
    ))

    assert capturado["sql"].count("shared_period_closures") == 2
    # El período/moneda destino ("jun-26"/"ARS") van dos veces en los
    # params: una para armar la fila (SET period=%s) y otra para la
    # segunda condición NOT EXISTS que la valida contra cierres.
    assert capturado["params"].count("jun-26") == 2
    assert capturado["params"].count("ARS") == 2


def test_editar_futuras_aborta_si_el_periodo_origen_ya_esta_cerrado():
    class Cursor:
        async def execute(self, sql, params=None):
            pass

        async def fetchall(self):
            return [
                {
                    "id": "exp-1", "occurred_on": date(2026, 8, 1), "occurrence_n": 1,
                    "occurrences_total": 2, "actual_occurred_on": date(2026, 8, 1),
                    "version": 1, "recurrence_id": "rec-1", "periodo_cerrado": True,
                },
            ]

    store = _store_transaccional(Cursor(), {})
    with pytest.raises(PeriodoCerradoConcurrente):
        asyncio.run(store.editar_gastos_futuros(
            expense_id="exp-1", user_id=MARTIN, versiones_esperadas={"exp-1": 1},
            descripcion_base="Plantas", categoria="Hogar", moneda="ARS", monto=1000,
            occurred_on=date(2026, 8, 1), pagado_por_user_id=MARTIN,
            participantes_user_ids=[MARTIN, DANI], modo="igual",
            splits_por_user_id={MARTIN: {"amount": 500}, DANI: {"amount": 500}},
            splits_persona=None,
        ))


def test_editar_futuras_aborta_si_el_periodo_destino_ya_esta_cerrado():
    """Distinto del test anterior: acá el período ORIGEN de la ocurrencia
    NO está cerrado (`periodo_cerrado: False`, el precheck del SELECT ...
    FOR UPDATE pasa limpio) -- lo que está cerrado es el período al que la
    edición la mueve (correr la fecha de la serie hacia un mes ya
    cerrado). Ejercita el segundo chequeo (la lista `planificadas` +
    la consulta por-fila DESPUÉS del precálculo), no el primero -- hallazgo
    de Codex en la re-revisión (1-sep-26): el test viejo con
    `periodo_cerrado: True` solo cubría el chequeo de ORIGEN."""
    class Cursor:
        async def execute(self, sql, params=None):
            pass

        async def fetchall(self):
            return [
                {
                    "id": "exp-1", "occurred_on": date(2026, 8, 1), "occurrence_n": 1,
                    "occurrences_total": 2, "actual_occurred_on": date(2026, 8, 1),
                    "version": 1, "recurrence_id": "rec-1", "periodo_cerrado": False,
                    "group_id": GROUP,
                },
            ]

        async def fetchone(self):
            # La consulta de chequeo de destino (una por ocurrencia
            # planificada) encuentra un cierre activo para ese período.
            return {"cerrado": True}

    store = _store_transaccional(Cursor(), {})
    with pytest.raises(PeriodoCerradoConcurrente):
        asyncio.run(store.editar_gastos_futuros(
            expense_id="exp-1", user_id=MARTIN, versiones_esperadas={"exp-1": 1},
            descripcion_base="Plantas", categoria="Hogar", moneda="ARS", monto=1000,
            occurred_on=date(2026, 6, 1), pagado_por_user_id=MARTIN,
            participantes_user_ids=[MARTIN, DANI], modo="igual",
            splits_por_user_id={MARTIN: {"amount": 500}, DANI: {"amount": 500}},
            splits_persona=None,
        ))


def test_editar_futuras_rechaza_hermana_con_version_desactualizada_sin_escribir():
    estado = {"updates": 0}

    class Cursor:
        async def execute(self, sql, params=None):
            if "UPDATE fincheck.shared_expenses SET" in sql:
                estado["updates"] += 1
        async def fetchall(self):
            return [
                {
                    "id": "exp-1", "occurred_on": date(2026, 8, 18), "occurrence_n": 1,
                    "occurrences_total": 2, "actual_occurred_on": date(2026, 8, 18), "version": 1,
                },
                {
                    "id": "exp-2", "occurred_on": date(2026, 9, 18), "occurrence_n": 2,
                    "occurrences_total": 2, "actual_occurred_on": date(2026, 8, 18), "version": 2,
                },
            ]
        async def executemany(self, sql, params):
            return None

    store = _store_transaccional(Cursor(), estado)
    with pytest.raises(ConflictoVersion) as conflicto:
        asyncio.run(store.editar_gastos_futuros(
            expense_id="exp-1", user_id=MARTIN, versiones_esperadas={"exp-1": 1, "exp-2": 1},
            descripcion_base="Serie", categoria="Hogar", moneda="ARS", monto=100,
            occurred_on=date(2026, 8, 18), pagado_por_user_id=MARTIN,
            participantes_user_ids=[MARTIN, DANI], modo="igual",
            splits_por_user_id={MARTIN: {"amount": 50}, DANI: {"amount": 50}},
            splits_persona=None,
        ))
    assert conflicto.value.expense_id == "exp-2"
    assert estado["updates"] == 0


def test_editar_futuras_actualiza_la_definicion_que_usa_el_materializador():
    estado = {"sql_recurrencia": "", "params_recurrencia": None}

    class Cursor:
        async def execute(self, sql, params=None):
            if "SET start_period" in sql:
                return
            if "UPDATE fincheck.shared_recurrences SET" in sql:
                estado["sql_recurrencia"] = sql
                estado["params_recurrencia"] = params

        async def fetchall(self):
            return [{
                "id": "exp-1", "occurred_on": date(2026, 8, 18), "occurrence_n": 1,
                "occurrences_total": None, "actual_occurred_on": date(2026, 8, 18),
                "version": 1, "recurrence_id": "rec-1", "periodo_cerrado": False,
                "group_id": GROUP,
            }]
        async def fetchone(self):
            return None  # sin cierre para el período destino
        async def executemany(self, sql, params):
            return None

    store = _store_transaccional(Cursor(), estado)
    editados = asyncio.run(store.editar_gastos_futuros(
        expense_id="exp-1", user_id=MARTIN, versiones_esperadas={"exp-1": 1},
        descripcion_base="Expensas", categoria="Hogar", moneda="ARS", monto=1200,
        occurred_on=date(2026, 8, 18), pagado_por_user_id=MARTIN,
        participantes_user_ids=[MARTIN, DANI], modo="exacto",
        splits_por_user_id={MARTIN: {"amount": 400}, DANI: {"amount": 800}},
        splits_persona={MARTIN: 400, DANI: 800},
    ))

    assert editados == 1
    assert "description=%s, category=%s" in estado["sql_recurrencia"]
    assert "split_mode=%s, splits=%s" in estado["sql_recurrencia"]
    assert estado["params_recurrencia"] == (
        "Expensas", "Hogar", 1200, 1200, "exact",
        f'{{"{MARTIN}": 400, "{DANI}": 800}}', "ARS", MARTIN, [MARTIN, DANI], "rec-1",
    )
    # La plantilla debe quedar con la misma moneda/pagador/participantes que
    # las ocurrencias, o el materializador crea las próximas con datos viejos.
    assert "currency=%s, paid_by=%s, participant_ids=%s" in estado["sql_recurrencia"]


def test_eliminar_futuras_archiva_mensual_o_serie_sin_ocurrencias_activas():
    estado = {"sql_archivo": "", "params_archivo": None}

    class Cursor:
        ultimo = ""
        async def execute(self, sql, params=None):
            self.ultimo = sql
            if "UPDATE fincheck.shared_recurrences AS recurrencia" in sql:
                estado["sql_archivo"] = sql
                estado["params_archivo"] = params
        async def fetchall(self):
            if "UPDATE fincheck.shared_expenses AS objetivo" in self.ultimo:
                return [{"id": "exp-2"}, {"id": "exp-3"}]
            return []

    store = _store_transaccional(Cursor(), estado)
    eliminados = asyncio.run(store.marcar_papelera_gastos_futuros("exp-2", MARTIN))

    assert eliminados == 2
    assert "recurrencia.recurrence_type='mensual'" in estado["sql_archivo"]
    assert "NOT EXISTS" in estado["sql_archivo"]
    assert "restante.deleted_at IS NULL" in estado["sql_archivo"]
    assert estado["params_archivo"] == ("exp-2",)


def test_restaurar_futuras_es_espejo_del_delete_por_deleted_at_exacto():
    """26-ago-26, pedido real de Martin: espejo de
    test_eliminar_futuras_archiva_mensual_o_serie_sin_ocurrencias_activas.
    El match debe ser por deleted_at EXACTO (no solo occurrence_n) -- así
    restaura el lote borrado JUNTO, sin resucitar una ocurrencia archivada
    en otro momento por separado."""
    estado = {"sql_restaurar": "", "sql_reabrir": "", "params_reabrir": None}

    class Cursor:
        ultimo = ""
        async def execute(self, sql, params=None):
            self.ultimo = sql
            if "UPDATE fincheck.shared_expenses AS objetivo" in sql:
                estado["sql_restaurar"] = sql
            elif "UPDATE fincheck.shared_recurrences AS recurrencia" in sql:
                estado["sql_reabrir"] = sql
                estado["params_reabrir"] = params
        async def fetchall(self):
            if "UPDATE fincheck.shared_expenses AS objetivo" in self.ultimo:
                return [{"id": "exp-2"}, {"id": "exp-3"}]
            return []

    store = _store_transaccional(Cursor(), estado)
    restaurados = asyncio.run(store.restaurar_gastos_futuros("exp-2", MARTIN))

    assert restaurados == 2
    assert "objetivo.deleted_at = actual.deleted_at" in estado["sql_restaurar"]
    assert "SET deleted_at=NULL" in estado["sql_restaurar"]
    assert "recurrencia.archived_at IS NOT NULL" in estado["sql_reabrir"]
    assert "SET archived_at=NULL" in estado["sql_reabrir"]
    assert estado["params_reabrir"] == ("exp-2",)


def test_restaurar_futuras_no_reabre_la_recurrencia_si_todo_quedo_en_periodo_cerrado():
    """Bug real encontrado por Codex en la revisión (1-sep-26): si el NOT
    EXISTS contra shared_period_closures excluye TODAS las ocurrencias del
    lote (todas en meses ya cerrados), restaurados=0 -- antes la plantilla
    se reabría igual, diciendo "esta serie vuelve a generar cuotas" aunque
    nada haya vuelto de la papelera de verdad."""
    estado = {"reabrio": False}

    class Cursor:
        async def execute(self, sql, params=None):
            if "UPDATE fincheck.shared_recurrences AS recurrencia" in sql:
                estado["reabrio"] = True
        async def fetchall(self):
            return []  # el NOT EXISTS descartó todo el lote

    store = _store_transaccional(Cursor(), estado)
    restaurados = asyncio.run(store.restaurar_gastos_futuros("exp-2", MARTIN))

    assert restaurados == 0
    assert estado["reabrio"] is False


def test_existe_cierre_activo_filtra_grupo_periodo_moneda_y_no_revertidos():
    estado = {"sql": "", "params": None}

    class Cursor:
        async def execute(self, sql, params=None):
            if "shared_period_closures" in sql:
                estado["sql"] = sql
                estado["params"] = params
        async def fetchone(self):
            return {"existe": True}

    store = _store_transaccional(Cursor(), estado)
    assert asyncio.run(store.existe_cierre_activo(GROUP, "ago-26", "ARS", MARTIN)) is True
    assert "reverted_at IS NULL" in estado["sql"]
    assert estado["params"] == (GROUP, ["ago-26"], "ARS")
    assert "period = ANY(%s)" in estado["sql"]
    asyncio.run(store.existe_cierre_activo(GROUP, ["ago-26", "sep-26"], "ARS", MARTIN))
    assert estado["params"] == (GROUP, ["ago-26", "sep-26"], "ARS")


def test_clave_reutilizada_con_otro_importe_se_rechaza():
    filas = [{
        "id": "stl-1", "paid_by": DANI, "paid_to": MARTIN, "amount": 100.0,
        "currency": "ARS", "occurred_on": date(2026, 8, 18), "period": "jul-26",
        "idempotency_part": 0,
    }]
    with pytest.raises(ConflictoIdempotencia):
        SharedLedgerStore._validar_pago_idempotente(
            filas, paid_by_user_id=DANI, paid_to_user_id=MARTIN, amount=200.0,
            currency="ARS", occurred_on=date(2026, 8, 18),
        )


def test_cierre_revierte_el_carry_si_falla_el_insert_del_cierre(monkeypatch):
    estado = {"carry": [], "participantes": [], "cierres": []}

    class Cursor:
        ultimo = ""
        async def execute(self, sql, params=None):
            self.ultimo = sql
            if "INSERT INTO fincheck.shared_expenses" in sql:
                estado["carry"].append("carry-1")
            elif "INSERT INTO fincheck.shared_period_closures" in sql:
                raise RuntimeError("fallo simulado al cerrar")
        async def fetchone(self):
            if "SELECT 1 FROM fincheck.shared_period_closures" in self.ultimo:
                return None  # sep-26 no tiene cierre activo todavía
            return {"id": "carry-1"}
        async def executemany(self, sql, params):
            estado["participantes"].extend(params)

    store = _store_transaccional(Cursor(), estado)
    store._listar_movimientos_con_cursor = AsyncMock(return_value=[{
        "estado": "activo", "periodo": "ago-26", "moneda": "ARS", "es_pago": False,
    }])
    monkeypatch.setattr(shared_ledger_db, "calc_balances_persona", lambda *_: {"ARS": {DANI: 500.0}})
    with pytest.raises(RuntimeError, match="al cerrar"):
        asyncio.run(store.crear_cierre_con_carry(
            group_id=GROUP, user_id=MARTIN, currency="ARS",
            counterpart_user_id=DANI, period="ago-26",
        ))
    assert estado == {"carry": [], "participantes": [], "cierres": []}


def test_cierre_calcula_snapshot_despues_del_lock_y_devuelve_saldo(monkeypatch):
    class Cursor:
        def __init__(self):
            self.sqls = []
            self.ultimo = ""

        async def execute(self, sql, params=None):
            self.sqls.append(sql)
            self.ultimo = sql

        async def fetchone(self):
            if "SELECT 1 FROM fincheck.shared_period_closures" in self.ultimo:
                return None
            if "INSERT INTO fincheck.shared_expenses" in self.ultimo:
                return {"id": "carry-1"}
            if "INSERT INTO fincheck.shared_period_closures" in self.ultimo:
                return {"id": "clo-1"}
            return None

        async def executemany(self, sql, params):
            return None

    cursor = Cursor()
    store = _store_transaccional(cursor, {})
    store._listar_movimientos_con_cursor = AsyncMock(return_value=[{
        "estado": "activo", "periodo": "ago-26", "moneda": "ARS", "es_pago": False,
    }])
    monkeypatch.setattr(shared_ledger_db, "calc_balances_persona", lambda *_: {"ARS": {DANI: 500.0}})

    resultado = asyncio.run(store.crear_cierre_con_carry(
        group_id=GROUP, user_id=MARTIN, currency="ARS",
        counterpart_user_id=DANI, period="ago-26",
    ))

    assert resultado == ("clo-1", "carry-1", 500.0)
    # set_request_context y el lock son statements separados (21-sep-26,
    # fix de RLS) -- el primero fija el contexto, el segundo toma el lock.
    assert "set_request_context" in cursor.sqls[0]
    assert "FOR UPDATE OF g" in cursor.sqls[1]
    store._listar_movimientos_con_cursor.assert_awaited_once_with(cursor, GROUP)


def test_cierre_con_saldo_cero_no_crea_carry_pero_cierra(monkeypatch):
    """Auditoría 14-nov-26: todos los tests fijaban el neto en 500. Un mes
    saldado (neto 0) no debe crear carry pero sí la fila de cierre."""
    class Cursor:
        def __init__(self):
            self.sqls = []
            self.ultimo = ""

        async def execute(self, sql, params=None):
            self.sqls.append(sql)
            self.ultimo = sql

        async def fetchone(self):
            if "INSERT INTO fincheck.shared_period_closures" in self.ultimo:
                return {"id": "clo-1"}
            return None

        async def executemany(self, sql, params):
            raise AssertionError("sin carry no hay participantes que insertar")

    cursor = Cursor()
    store = _store_transaccional(cursor, {})
    store._listar_movimientos_con_cursor = AsyncMock(return_value=[{
        "estado": "activo", "periodo": "ago-26", "moneda": "ARS", "es_pago": False,
    }])
    monkeypatch.setattr(shared_ledger_db, "calc_balances_persona", lambda *_: {"ARS": {DANI: 0.0}})

    resultado = asyncio.run(store.crear_cierre_con_carry(
        group_id=GROUP, user_id=MARTIN, currency="ARS",
        counterpart_user_id=DANI, period="ago-26",
    ))

    assert resultado == ("clo-1", None, 0.0)
    assert not any("INSERT INTO fincheck.shared_expenses" in sql for sql in cursor.sqls)
    assert any("INSERT INTO fincheck.shared_period_closures" in sql for sql in cursor.sqls)


def test_cierre_con_carry_sin_gastos_no_crea_nada():
    """Gap de cobertura real (auditoría 19-sep-26): `SinGastosParaCerrar` no
    tenía ningún test, ni antes ni después del refactor del mutex de grupo
    (commit 6b3d0bb, 18-sep-26). Si un grupo solo tiene pagos (settlements)
    y ningún gasto en el período, cerrar el mes no debe insertar ni carry ni
    fila de cierre -- se rechaza con SinGastosParaCerrar antes de escribir
    nada, dentro del mismo mutex que ya toma el lock del grupo."""
    class Cursor:
        def __init__(self):
            self.sqls = []

        async def execute(self, sql, params=None):
            self.sqls.append(sql)

    cursor = Cursor()
    store = _store_transaccional(cursor, {})
    store._listar_movimientos_con_cursor = AsyncMock(return_value=[{
        "estado": "activo", "periodo": "ago-26", "moneda": "ARS", "es_pago": True,
    }])

    with pytest.raises(SinGastosParaCerrar):
        asyncio.run(store.crear_cierre_con_carry(
            group_id=GROUP, user_id=MARTIN, currency="ARS",
            counterpart_user_id=DANI, period="ago-26",
        ))

    # set_request_context y el lock son statements separados (21-sep-26,
    # fix de RLS) -- el primero fija el contexto, el segundo toma el lock.
    assert "set_request_context" in cursor.sqls[0]
    assert "FOR UPDATE OF g" in cursor.sqls[1]
    assert not any(
        "INSERT INTO fincheck.shared_expenses" in sql
        or "INSERT INTO fincheck.shared_period_closures" in sql
        for sql in cursor.sqls
    )


def test_carry_no_se_inserta_si_periodo_siguiente_ya_cerrado(monkeypatch):
    # Hallazgo de auditoría (17-sep-26): cerrar ago-26 con saldo a favor arma
    # un carry en sep-26 -- si sep-26 ya tiene su propio cierre activo,
    # insertarlo ahí lo dejaría con un net_amount que no refleja la plata
    # trasladada, sin ningún aviso. El chequeo debe abortar ANTES del
    # INSERT del carry, no solo del cierre.
    estado = {"carry": [], "participantes": [], "cierres": []}

    class Cursor:
        ultimo = ""
        async def execute(self, sql, params=None):
            self.ultimo = sql
            if "INSERT INTO fincheck.shared_expenses" in sql:
                estado["carry"].append("carry-1")
            elif "INSERT INTO fincheck.shared_period_closures" in sql:
                estado["cierres"].append("clo-1")
        async def fetchone(self):
            if "SELECT 1 FROM fincheck.shared_period_closures" in self.ultimo:
                return {"1": 1}  # sep-26 ya tiene un cierre activo
            return {"id": "carry-1"}
        async def executemany(self, sql, params):
            estado["participantes"].extend(params)

    store = _store_transaccional(Cursor(), estado)
    store._listar_movimientos_con_cursor = AsyncMock(return_value=[{
        "estado": "activo", "periodo": "ago-26", "moneda": "ARS", "es_pago": False,
    }])
    monkeypatch.setattr(shared_ledger_db, "calc_balances_persona", lambda *_: {"ARS": {DANI: 500.0}})
    with pytest.raises(CierrePeriodoSiguienteCerrado):
        asyncio.run(store.crear_cierre_con_carry(
            group_id=GROUP, user_id=MARTIN, currency="ARS",
            counterpart_user_id=DANI, period="ago-26",
        ))
    assert estado == {"carry": [], "participantes": [], "cierres": []}


def test_reversion_restaurada_si_falla_mandar_el_carry_a_papelera():
    estado = {"cierre_activo": True, "carry_en_papelera": False}

    class Cursor:
        ultimo = ""
        async def execute(self, sql, params=None):
            self.ultimo = sql
            if "UPDATE fincheck.shared_period_closures" in sql:
                estado["cierre_activo"] = False
            elif "UPDATE fincheck.shared_expenses" in sql:
                raise RuntimeError("fallo simulado en papelera")
        async def fetchone(self):
            if "SELECT 1 FROM fincheck.shared_period_closures" in self.ultimo:
                return None  # sep-26 sin cierre activo
            return {"carried_forward_expense_id": "carry-1", "period": "ago-26", "currency": "ARS"}

    store = _store_transaccional(Cursor(), estado)
    with pytest.raises(RuntimeError, match="papelera"):
        asyncio.run(store.revertir_cierre("clo-1", MARTIN, GROUP))
    assert estado == {"cierre_activo": True, "carry_en_papelera": False}


def test_revertir_cierre_rechaza_si_el_periodo_del_carry_ya_esta_cerrado():
    # Auditoría 8-nov-26: reabrir ago-26 con sep-26 cerrado mandaba a papelera
    # el carry que vive en sep-26, cuyo cierre (y su carry a oct-26) ya lo
    # incluía -- deuda duplicada o perdida sin aviso. Simétrico al chequeo
    # de crear_cierre_con_carry; el UPDATE del cierre debe revertirse.
    estado = {"cierre_activo": True, "carry_en_papelera": False}
    params_siguiente = []

    class Cursor:
        ultimo = ""
        async def execute(self, sql, params=None):
            self.ultimo = sql
            if "UPDATE fincheck.shared_period_closures" in sql:
                estado["cierre_activo"] = False
            elif "SELECT 1 FROM fincheck.shared_period_closures" in sql:
                params_siguiente.append(params)
            elif "UPDATE fincheck.shared_expenses" in sql:
                estado["carry_en_papelera"] = True
        async def fetchone(self):
            if "SELECT 1 FROM fincheck.shared_period_closures" in self.ultimo:
                return {"1": 1}  # sep-26 ya tiene un cierre activo
            return {"carried_forward_expense_id": "carry-1", "period": "ago-26", "currency": "ARS"}

    store = _store_transaccional(Cursor(), estado)
    with pytest.raises(CierrePeriodoSiguienteCerrado):
        asyncio.run(store.revertir_cierre("clo-1", MARTIN, GROUP))
    assert params_siguiente == [(GROUP, "sep-26", "ARS")]
    assert estado == {"cierre_activo": True, "carry_en_papelera": False}


def test_editar_futuras_desplaza_el_periodo_de_toda_la_serie():
    estado = {"actualizaciones": []}

    class Cursor:
        async def execute(self, sql, params=None):
            if "UPDATE fincheck.shared_expenses SET description=" in sql:
                estado["actualizaciones"].append(params)

        async def fetchall(self):
            return [
                {
                    "id": "exp-1", "occurred_on": date(2026, 9, 1),
                    "occurrence_n": 1, "occurrences_total": 3,
                    "actual_occurred_on": date(2026, 9, 1), "version": 1,
                    "recurrence_id": "rec-1", "periodo_cerrado": False, "group_id": GROUP,
                },
                {
                    "id": "exp-2", "occurred_on": date(2026, 10, 1),
                    "occurrence_n": 2, "occurrences_total": 3,
                    "actual_occurred_on": date(2026, 9, 1), "version": 1,
                    "recurrence_id": "rec-1", "periodo_cerrado": False, "group_id": GROUP,
                },
                {
                    "id": "exp-3", "occurred_on": date(2026, 11, 1),
                    "occurrence_n": 3, "occurrences_total": 3,
                    "actual_occurred_on": date(2026, 9, 1), "version": 1,
                    "recurrence_id": "rec-1", "periodo_cerrado": False, "group_id": GROUP,
                },
            ]

        async def fetchone(self):
            return None  # sin cierre para ningún período destino

        async def executemany(self, sql, params):
            return None

    store = _store_transaccional(Cursor(), estado)
    editados = asyncio.run(store.editar_gastos_futuros(
        expense_id="exp-1", user_id=MARTIN,
        versiones_esperadas={"exp-1": 1, "exp-2": 1, "exp-3": 1},
        descripcion_base="Plantas", categoria="Hogar", moneda="ARS", monto=1000,
        occurred_on=date(2026, 8, 1), pagado_por_user_id=MARTIN,
        participantes_user_ids=[MARTIN, DANI], modo="igual",
        splits_por_user_id={MARTIN: {"amount": 500}, DANI: {"amount": 500}},
        splits_persona=None,
    ))

    assert editados == 3
    assert [p[2] for p in estado["actualizaciones"]] == [
        date(2026, 8, 1), date(2026, 9, 1), date(2026, 10, 1),
    ]
    assert [p[7] for p in estado["actualizaciones"]] == ["ago-26", "sep-26", "oct-26"]
    assert [p[0] for p in estado["actualizaciones"]] == [
        "Plantas (1/3)", "Plantas (2/3)", "Plantas (3/3)",
    ]


def test_editar_futuras_sincroniza_la_serie_fija_no_solo_mensual():
    estado = {"sql_recurrencia": "", "params_recurrencia": None}

    class Cursor:
        async def execute(self, sql, params=None):
            if "SET start_period" in sql:
                estado["start_period"] = params
            elif "UPDATE fincheck.shared_recurrences SET" in sql:
                estado["sql_recurrencia"] = sql
                estado["params_recurrencia"] = params

        async def fetchall(self):
            return [{
                "id": "exp-1", "occurred_on": date(2026, 9, 1),
                "occurrence_n": 1, "occurrences_total": 3,
                "actual_occurred_on": date(2026, 9, 1), "version": 1,
                "recurrence_id": "rec-fija", "periodo_cerrado": False, "group_id": GROUP,
            }]

        async def fetchone(self):
            return None  # sin cierre para el período destino

        async def executemany(self, sql, params):
            return None

    store = _store_transaccional(Cursor(), estado)
    asyncio.run(store.editar_gastos_futuros(
        expense_id="exp-1", user_id=MARTIN, versiones_esperadas={"exp-1": 1},
        descripcion_base="Plantas", categoria="Hogar", moneda="ARS", monto=56777,
        occurred_on=date(2026, 8, 1), pagado_por_user_id=DANI,
        participantes_user_ids=[MARTIN, DANI], modo="porcentaje",
        splits_por_user_id={
            MARTIN: {"amount": 28411, "percentage": 50},
            DANI: {"amount": 28411, "percentage": 50},
        },
        splits_persona={MARTIN: 50, DANI: 50},
    ))

    assert "recurrence_type='fija'" in estado["sql_recurrencia"]
    assert estado["params_recurrencia"] == (
        "Plantas", "Hogar", 56777, 56777, "percentage",
        f'{{"{MARTIN}": 50, "{DANI}": 50}}', "ARS", DANI, [MARTIN, DANI], "rec-fija",
    )
    # La ocurrencia 1 se corrio de sep-26 a ago-26: la plantilla la sigue.
    assert estado["start_period"] == ("ago-26", "rec-fija", 1)


def test_editar_futuras_toma_el_mutex_del_grupo_antes_de_lockear_las_filas():
    """Mismo orden que el materializador (mutex de grupo -> filas): si no, el
    materializador puede insertar una ocurrencia con la plantilla vieja."""
    sqls = []

    class Cursor:
        async def execute(self, sql, params=None):
            sqls.append(sql)

        async def fetchall(self):
            return [{
                "id": "exp-1", "occurred_on": date(2026, 8, 18), "occurrence_n": 1,
                "occurrences_total": None, "actual_occurred_on": date(2026, 8, 18),
                "version": 1, "recurrence_id": "rec-1", "periodo_cerrado": False, "group_id": GROUP,
            }]

        async def fetchone(self):
            return None

        async def executemany(self, sql, params):
            return None

    store = _store_transaccional(Cursor(), {})
    asyncio.run(store.editar_gastos_futuros(
        expense_id="exp-1", user_id=MARTIN, versiones_esperadas={"exp-1": 1},
        descripcion_base="Expensas", categoria="Hogar", moneda="ARS", monto=100,
        occurred_on=date(2026, 8, 18), pagado_por_user_id=MARTIN,
        participantes_user_ids=[MARTIN, DANI], modo="igual",
        splits_por_user_id={MARTIN: {"amount": 50}, DANI: {"amount": 50}}, splits_persona=None,
    ))

    idx_grupo = next(i for i, q in enumerate(sqls) if "FOR UPDATE OF g" in q)
    idx_filas = next(i for i, q in enumerate(sqls) if "SELECT objetivo.id" in q)
    assert idx_grupo < idx_filas


def _store_serie_editable(tipo, start_period, ultima_n, periodos_por_n=None):
    """Cursor falso con estado: sirve las filas de la serie a editar_gastos_futuros
    y a materializar_proximas_recurrencias, y aplica sus UPDATE/INSERT."""
    estado = {
        "start_period": start_period,
        "filas": [
            {"id": f"exp-{n}", "occurrence_n": n, "period": sumar_periodo(start_period, n - 1)}
            for n in range(1, ultima_n + 1)
        ],
    }
    base = _recurrencia(tipo=tipo)

    class Cursor:
        resultado = None

        async def execute(self, sql, params=None):
            self.resultado = None
            if "SELECT objetivo.id" in sql:
                n_actual = next(f["occurrence_n"] for f in estado["filas"] if f["id"] == params[0])
                actual = next(f for f in estado["filas"] if f["id"] == params[0])
                self.resultado = [{
                    "id": f["id"], "occurred_on": periodo_a_fecha(f["period"]),
                    "occurrence_n": f["occurrence_n"], "occurrences_total": None,
                    "actual_occurred_on": periodo_a_fecha(actual["period"]), "version": 1,
                    "recurrence_id": "rec-1", "group_id": GROUP, "periodo_cerrado": False,
                } for f in estado["filas"] if f["occurrence_n"] >= n_actual]
            elif "FROM fincheck.shared_period_closures" in sql:
                self.resultado = None
            elif "UPDATE fincheck.shared_expenses SET" in sql:
                fila = next(f for f in estado["filas"] if f["id"] == params[-1])
                fila["period"] = params[7]
            elif "SET start_period" in sql:
                nuevo, _rec_id, n = params
                # Emula el WHERE real: sin la condicion de tipo, siempre aplica.
                if "recurrence_type='mensual'" not in sql or tipo == "mensual" or n == 1:
                    estado["start_period"] = nuevo
            elif "FROM fincheck.shared_recurrences r" in sql:
                self.resultado = [{**base, "start_period": estado["start_period"]}]
            elif "SELECT occurrence_n" in sql:
                self.resultado = {"occurrence_n": max(f["occurrence_n"] for f in estado["filas"])}
            elif "INSERT INTO fincheck.shared_expenses" in sql:
                estado["filas"].append({
                    "id": f"exp-{params[11]}", "occurrence_n": params[11], "period": params[9]})
                self.resultado = {"id": f"exp-{params[11]}"}

        async def fetchall(self):
            return self.resultado

        async def fetchone(self):
            return self.resultado

        async def executemany(self, sql, params):
            return None

    store = _store_transaccional(Cursor(), estado)
    store._bloquear_grupos_con_recurrencias = AsyncMock()
    return store, estado


def _editar_desde(store, n, nuevo_periodo, estado):
    versiones = {f["id"]: 1 for f in estado["filas"] if f["occurrence_n"] >= n}
    asyncio.run(store.editar_gastos_futuros(
        expense_id=f"exp-{n}", user_id=MARTIN, versiones_esperadas=versiones, descripcion_base="Expensas",
        categoria="Hogar", moneda="ARS", monto=100, occurred_on=periodo_a_fecha(nuevo_periodo),
        pagado_por_user_id=MARTIN, participantes_user_ids=[MARTIN, DANI], modo="igual",
        splits_por_user_id={MARTIN: {"amount": 50}, DANI: {"amount": 50}}, splits_persona=None,
    ))


@pytest.mark.parametrize("n,start,delta", [
    (1, "ago-26", 1), (1, "ago-26", -1),
    (3, "jul-26", 1), (3, "jul-26", -1),
    (3, "oct-26", 1),   # la ultima (n=4) pasa de ene-27 a feb-27; n=3 de dic-26 a ene-27
    (3, "nov-26", -1),
    (4, "nov-26", 1),   # edita desde n=4 (feb-27) -> mar-27 cruzando anio en las anteriores no editadas
])
def test_editar_futuras_y_materializar_continua_desde_la_ultima_ocurrencia(n, start, delta):
    """Invariante: tras editar desde n, la proxima materializada es n_ultima+1 en
    el periodo de la ultima ocurrencia + 1 mes -- nunca en un periodo ya ocupado."""
    ultima = n + 1
    store, estado = _store_serie_editable("mensual", start, ultima)
    # Los ids se numeran por occurrence_n; id de la fila n -> exp-n
    periodo_n = sumar_periodo(start, n - 1)
    _editar_desde(store, n, sumar_periodo(periodo_n, delta), estado)
    ultimo_periodo = next(f["period"] for f in estado["filas"] if f["occurrence_n"] == ultima)
    assert ultimo_periodo == sumar_periodo(start, ultima - 1 + delta)

    creadas = asyncio.run(store.materializar_proximas_recurrencias(MARTIN, "dic-30"))

    assert [(c["occurrence_n"], c["periodo"]) for c in creadas] == [
        (ultima + 1, sumar_periodo(ultimo_periodo, 1))]
    periodos = [f["period"] for f in estado["filas"] if f["occurrence_n"] >= n]
    assert len(periodos) == len(set(periodos))


def test_editar_futuras_serie_fija_desde_n_mayor_a_1_conserva_start_period():
    store, estado = _store_serie_editable("fija", "jul-26", 3)
    _editar_desde(store, 2, "sep-26", estado)  # n=2 (ago-26) se corre un mes
    assert estado["start_period"] == "jul-26"


def test_editar_futuras_serie_fija_desde_n_1_si_reancla_start_period():
    store, estado = _store_serie_editable("fija", "jul-26", 3)
    _editar_desde(store, 1, "ago-26", estado)
    assert estado["start_period"] == "ago-26"


class TestResolverActorUserId:
    """Bug real 20-ago-26: un email autenticado no mapeado caía
    silenciosamente al UUID de Martin (webapp/backend/main.py exponía el
    resumen/categorías de Martin a cualquier otro usuario logueado, y los
    espejos Sheets->Postgres podían escribir datos de otra persona en su
    cuenta). None sigue siendo Martin a propósito (bot/local, o webapp con
    AUTH_ENABLED=False) -- solo un email real pero desconocido debe fallar."""

    def setup_method(self):
        shared_ledger_db._identity_cache.clear()

    def test_none_cae_a_martin(self, monkeypatch):
        monkeypatch.setattr(shared_ledger_db.config, "BOT_OWNER_USER_ID", MARTIN)
        assert resolver_actor_user_id(None) == MARTIN

    def test_email_activo_se_resuelve_y_cachea(self, monkeypatch):
        consultas = []

        def resolver(email):
            consultas.append(email)
            return DANI, "Daniela"

        monkeypatch.setattr(shared_ledger_db, "_query_identidad_por_email", resolver)
        assert resolver_actor_user_id("dani@example.com") == DANI
        assert resolver_actor_user_id(" DANI@example.com ") == DANI
        assert consultas == ["dani@example.com"]

    def test_email_desconocido_lanza_value_error(self, monkeypatch):
        monkeypatch.setattr(shared_ledger_db, "_query_identidad_por_email", lambda _email: None)
        with pytest.raises(ValueError, match="usuario activo"):
            resolver_actor_user_id("alguien-no-mapeado@gmail.com")

    def test_cache_expirado_refresca(self, monkeypatch):
        shared_ledger_db._identity_cache["dani@example.com"] = (DANI, "Daniela", 1.0)
        monkeypatch.setattr(shared_ledger_db.time, "monotonic", lambda: 1000.0)
        monkeypatch.setattr(
            shared_ledger_db, "_query_identidad_por_email", lambda _email: ("user-nuevo", "Daniela"))
        assert resolver_actor_user_id("dani@example.com") == "user-nuevo"


class TestObtenerSettlement:
    """Regresión (20-sep-26, auditoría de Seguridad): el mutex por grupo del
    18-sep (6b3d0bb) pisó por error el `set_request_context` de esta
    función de solo lectura con `self._bloquear_grupo(cur, group_id, ...)`
    -- `group_id` no es un parámetro de la función, así que cualquier
    borrado/restauración de un pago en Mis Pagos (que empieza llamando a
    obtener_settlement) tiraba NameError -> 500 siempre."""

    def test_no_referencia_group_id_indefinido(self):
        store, cur = _store_con_cursor(fetchone={"id": "stl-1", "group_id": GROUP})
        resultado = asyncio.run(store.obtener_settlement("stl-1", MARTIN))
        assert resultado == {"id": "stl-1", "group_id": GROUP}
        primer_sql = cur.execute.await_args_list[0].args[0]
        assert "set_request_context" in primer_sql


class TestListarRecurrenciasBloqueadas:
    def _store(self, series, cerrados):
        store = SharedLedgerStore("postgresql://x")
        store._ensure_open = AsyncMock()

        class Cursor:
            def __init__(self): self.params = None
            async def execute(self, sql, params=None): self.params = params
            async def fetchall(self): return series
            async def fetchone(self):
                # (group_id, period, currency)
                return cerrados[self.params[1]] if self.params[1] in cerrados else None

        class Ctx:
            def __init__(self, value=None): self.value = value
            async def __aenter__(self): return self.value
            async def __aexit__(self, *args): return False

        class Conn:
            def transaction(self): return Ctx()
            def cursor(self): return Ctx(Cursor())

        class Pool:
            def connection(self): return Ctx(Conn())

        store._pool = Pool()
        return store

    def _serie(self, id_, ultima_n, start="ago-26"):
        return {"id": id_, "description": "Expensas", "start_period": start,
                "group_id": GROUP, "currency": "ARS", "ultima_n": ultima_n}

    def test_avisa_la_serie_cuyo_proximo_periodo_esta_cerrado(self):
        store = self._store([self._serie("a", 4)], cerrados={"dic-26": self._cierre(DANI, MARTIN)})
        r = asyncio.run(store.listar_recurrencias_bloqueadas(MARTIN, "dic-26"))
        assert r == [{"id": "a", "descripcion": "Expensas", "periodo": "dic-26",
                      "persona": DANI, "moneda": "ARS"}]

    def _cierre(self, counterpart, closed_by):
        return {"counterpart_user_id": counterpart, "closed_by": closed_by}

    def test_la_persona_es_la_otra_punta_aunque_el_cierre_lo_haya_hecho_la_contraparte(self):
        """Hallazgo 9-oct-26: Hoy debe poder reabrir sin importar quién cerró."""
        store = self._store([self._serie("a", 4)], cerrados={"dic-26": self._cierre(MARTIN, DANI)})
        r = asyncio.run(store.listar_recurrencias_bloqueadas(MARTIN, "dic-26"))
        assert r[0]["persona"] == DANI

    def test_no_avisa_si_el_proximo_periodo_esta_abierto_o_fuera_del_horizonte(self):
        cierre = self._cierre(DANI, MARTIN)
        store = self._store(
            [self._serie("a", 4), self._serie("b", 8)], cerrados={"ene-27": cierre, "abr-27": cierre})
        # a -> dic-26 (abierto); b -> abr-27 (cerrado pero pasa el horizonte dic-26)
        assert asyncio.run(store.listar_recurrencias_bloqueadas(MARTIN, "dic-26")) == []


def test_pool_stats_expone_contadores_del_pool_compartido():
    stats = SharedLedgerStore("postgresql://u:p@localhost/stats").pool_stats()
    assert set(stats) == {"pool_size", "pool_available", "requests_waiting", "requests_num", "requests_wait_ms"}


def test_crear_recurrencia_con_gastos_empareja_cada_id_con_su_cuota_en_dos_tandas():
    """Perf (auditoría 19-28 nov-26): las ocurrencias van en UNA tanda
    (executemany returning=True) y los participantes en otra, en vez de dos
    viajes por cuota. Cada id devuelto tiene que quedar con SU cuota."""
    store = SharedLedgerStore.__new__(SharedLedgerStore)
    store._ensure_open = AsyncMock()
    llamadas = {"expenses": 0, "participantes": None}

    class Cursor:
        def __init__(self):
            self.ultimo = ""
            self.ids = []
        async def execute(self, sql, params=None):
            self.ultimo = sql
        async def executemany(self, sql, params, returning=False):
            self.ultimo = sql
            params = list(params)
            if "INSERT INTO fincheck.shared_expenses" in sql:
                llamadas["expenses"] += 1
                assert returning is True
                self.ids = [f"exp-{p[-2]}" for p in params]  # occurrence_n
            elif "shared_expense_participants" in sql:
                llamadas["participantes"] = params
        async def fetchone(self):
            if "shared_recurrences" in self.ultimo:
                return {"id": "rec-1"}
            return {"id": self.ids.pop(0)}
        def nextset(self):
            return bool(self.ids)

    cursor = Cursor()
    class Ctx:
        async def __aenter__(self): return self.value
        async def __aexit__(self, *a): return False
    class Conn:
        def transaction(self):
            ctx = Ctx(); ctx.value = None; return ctx
        def cursor(self):
            ctx = Ctx(); ctx.value = cursor; return ctx
    class Pool:
        def connection(self):
            ctx = Ctx(); ctx.value = Conn(); return ctx
    store._pool = Pool()
    store._bloquear_grupo = AsyncMock()

    r = asyncio.run(store.crear_recurrencia_con_gastos(
        group_id=GROUP, user_id=MARTIN, descripcion="Serie", categoria="Hogar", moneda="ARS",
        pagado_por_user_id=MARTIN, participantes_user_ids=[MARTIN, DANI], modo="igual",
        splits_persona=None, recurrence_type="fija", total_occurrences=3,
        amount=300, amount_type="total", start_period="ago-26",
        gastos=[{
            "descripcion": f"Serie ({n}/3)", "occurred_on": date(2026, 7 + n, 1), "monto": 100,
            "periodo": "ago-26", "occurrence_n": n, "occurrences_total": 3,
            "splits_por_user_id": {MARTIN: {"amount": 10 * n}, DANI: {"amount": 100 - 10 * n}},
        } for n in (1, 2, 3)],
    ))

    assert llamadas["expenses"] == 1
    assert r == {"recurrence_id": "rec-1", "primera_expense_id": "exp-1", "creado_ahora": True}
    assert llamadas["participantes"] == [
        ("exp-1", MARTIN, 10, None), ("exp-1", DANI, 90, None),
        ("exp-2", MARTIN, 20, None), ("exp-2", DANI, 80, None),
        ("exp-3", MARTIN, 30, None), ("exp-3", DANI, 70, None),
    ]
