"""Deshacer la carga completa de un movimiento aceptado (11-dic-26).

Cursor guionado: cada SQL que ejecuta services/deshacer_carga_db.py recibe la
respuesta que le toca según su texto, y se registra para verificar qué se
escribió (y, sobre todo, qué NO se escribió cuando la operación se rechaza).
La garantía de atomicidad real (una sola transacción) es estructural: todo
pasa por el mismo cursor; el test integrado contra Postgres está en
tests/test_deshacer_carga_integration.py (opt-in)."""
import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from services import deshacer_carga_db as dc
from services.deshacer_carga_db import (
    CargaAmbigua, CompartidoNoEncontrado, ConfirmadoPorResumen, DeshacerCargaStore, MovimientoNoCargado,
    MovimientoNoEncontrado, periodo_destino_ajuste,
)

MARTIN = "41bfbfa0-6f02-5c97-82b9-39c7f5a1de14"
DANI = "11111111-1111-1111-1111-111111111111"
GRUPO = "22222222-2222-2222-2222-222222222222"


class CursorGuionado:
    def __init__(self, respuestas):
        self.respuestas = respuestas  # [(fragmento_sql, resultado)] en orden de prioridad
        self.ejecutados = []
        self._ultimo = None

    async def execute(self, sql, params=None):
        self.ejecutados.append((" ".join(sql.split()), params))
        self._ultimo = " ".join(sql.split())

    async def executemany(self, sql, filas):
        self.ejecutados.append((" ".join(sql.split()), list(filas)))

    def _resultado(self):
        for fragmento, resultado in self.respuestas:
            if fragmento in self._ultimo:
                return resultado() if callable(resultado) else resultado
        return []

    async def fetchone(self):
        r = self._resultado()
        return r[0] if isinstance(r, list) and r else (r or None)

    async def fetchall(self):
        r = self._resultado()
        return r if isinstance(r, list) else [r]

    def sqls(self, fragmento):
        return [(s, p) for s, p in self.ejecutados if fragmento in s]


MOV_CARGADO = [{"status": "CARGADO", "reconciliation_transaction_id": None}]
TX = [{"id": "tx-1", "source_ref": "detected:mov-1", "shared_with_user_id": None}]
TX_COMPARTIDA = [{"id": "tx-1", "source_ref": "detected:mov-1", "shared_with_user_id": DANI}]


def correr(cur, id_mov="mov-1"):
    with patch.object(dc.SharedLedgerStore, "_bloquear_grupo", AsyncMock()) as bloqueo:
        resultado = asyncio.run(DeshacerCargaStore._deshacer_con_cursor(cur, MARTIN, id_mov))
    return resultado, bloqueo


def sin_escrituras(cur):
    return not any(s.startswith(("DELETE", "UPDATE", "INSERT")) for s, _ in cur.ejecutados)


class TestRechazos:
    def test_movimiento_inexistente(self):
        cur = CursorGuionado([("FROM fincheck.detected_movements WHERE user_id", [])])
        with pytest.raises(MovimientoNoEncontrado):
            correr(cur)
        assert sin_escrituras(cur)

    def test_movimiento_no_cargado(self):
        cur = CursorGuionado([("FROM fincheck.detected_movements WHERE user_id",
                               [{"status": "PENDIENTE", "reconciliation_transaction_id": None}])])
        with pytest.raises(MovimientoNoCargado):
            correr(cur)
        assert sin_escrituras(cur)

    def test_aceptado_como_respaldo_del_pdf_no_se_toca(self):
        cur = CursorGuionado([("FROM fincheck.detected_movements WHERE user_id",
                               [{"status": "CARGADO", "reconciliation_transaction_id": "tx-mail"}])])
        with pytest.raises(ConfirmadoPorResumen):
            correr(cur)
        assert sin_escrituras(cur)

    def test_mail_ya_reemplazado_por_el_resumen(self):
        cur = CursorGuionado([
            ("FROM fincheck.detected_movements WHERE user_id", MOV_CARGADO),
            ("FROM fincheck.transactions", []),
        ])
        with pytest.raises(ConfirmadoPorResumen):
            correr(cur)
        assert sin_escrituras(cur)

    def test_transaccion_referenciada_por_otra_reconciliacion(self):
        cur = CursorGuionado([
            ("WHERE reconciliation_transaction_id=", [{"?column?": 1}]),
            ("FROM fincheck.detected_movements WHERE user_id", MOV_CARGADO),
            ("FROM fincheck.transactions", TX),
        ])
        with pytest.raises(ConfirmadoPorResumen):
            correr(cur)
        assert sin_escrituras(cur)

    def test_dos_transacciones_para_el_mismo_movimiento(self):
        cur = CursorGuionado([
            ("FROM fincheck.detected_movements WHERE user_id", MOV_CARGADO),
            ("FROM fincheck.transactions", TX + [{"id": "tx-2", "source_ref": "x", "shared_with_user_id": None}]),
        ])
        with pytest.raises(CargaAmbigua):
            correr(cur)
        assert sin_escrituras(cur)


class TestSinCompartir:
    def test_borra_el_gasto_reabre_el_movimiento_y_limpia_su_deshacer(self):
        cur = CursorGuionado([
            ("WHERE reconciliation_transaction_id=", []),
            ("FROM fincheck.detected_movements WHERE user_id", MOV_CARGADO),
            ("FROM fincheck.transactions", TX),
        ])
        resultado, bloqueo = correr(cur)

        assert resultado == {"ajustes": [], "gastos_borrados": 0}
        bloqueo.assert_not_awaited()
        # El movimiento se bloquea antes de decidir.
        assert "FOR UPDATE" in cur.sqls("FROM fincheck.detected_movements WHERE user_id")[0][0]
        assert cur.sqls("DELETE FROM fincheck.transactions")[0][1] == (MARTIN, "tx-1")
        reabrir = cur.sqls("UPDATE fincheck.detected_movements")[0]
        assert "status='PENDIENTE'" in reabrir[0] and "resolved_at=NULL" in reabrir[0]
        assert reabrir[1] == (MARTIN, "mov-1")
        undo = cur.sqls("DELETE FROM fincheck.pending_changes")[0][1]
        assert undo == (MARTIN, "aceptar_movimiento:mov-1:gasto", "movimiento:mov-1", "mov-1")
        assert not cur.sqls("shared_expenses SET") and not cur.sqls("INSERT")


def _gastos_ledger(*gastos):
    return lambda: [dict(g) for g in gastos]


class TestCompartido:
    def _cursor(self, gastos, recurrencias=(), cierres=(), participantes=()):
        return CursorGuionado([
            ("WHERE reconciliation_transaction_id=", []),
            ("FROM fincheck.detected_movements WHERE user_id", MOV_CARGADO),
            ("SELECT group_id FROM fincheck.shared_expenses", [{"group_id": GRUPO}]),
            ("FROM fincheck.shared_recurrences WHERE group_id = ANY", [{"id": r, "archived_at": None} for r in recurrencias]),
            ("FROM fincheck.shared_expenses e WHERE e.group_id = ANY", _gastos_ledger(*gastos)),
            ("FROM fincheck.shared_period_closures WHERE group_id=%s AND currency", [{"period": p} for p in cierres]),
            ("FROM fincheck.shared_expense_participants", list(participantes)),
            ("INSERT INTO fincheck.shared_expenses", [{"id": "aj-1"}]),
            ("FROM fincheck.transactions", TX_COMPARTIDA),
        ])

    def test_mes_abierto_borra_la_deuda_sin_ajuste(self):
        gasto = {"id": "e-1", "group_id": GRUPO, "period": "dic-26", "currency": "ARS", "paid_by": MARTIN,
                 "description": "Cena", "source_ref": "movimiento:mov-1", "deleted_at": None,
                 "recurrence_id": None, "cerrado": False}
        cur = self._cursor([gasto])
        resultado, bloqueo = correr(cur)

        assert resultado == {"ajustes": [], "gastos_borrados": 1}
        bloqueo.assert_awaited_once()
        assert cur.sqls("DELETE FROM fincheck.shared_expenses WHERE id = ANY")[0][1] == (["e-1"],)
        assert not cur.sqls("INSERT INTO fincheck.shared_expenses")
        # Las refs buscadas incluyen la de aceptar y la de Movimientos.
        assert cur.sqls("SELECT group_id FROM fincheck.shared_expenses")[0][1][0] == ["movimiento:mov-1"]

    def test_mes_cerrado_no_se_toca_y_se_anula_en_el_mes_siguiente_al_ultimo_cierre(self):
        gasto = {"id": "e-1", "group_id": GRUPO, "period": "nov-26", "currency": "ARS", "paid_by": MARTIN,
                 "description": "Cena", "source_ref": "movimiento:mov-1", "deleted_at": None,
                 "recurrence_id": None, "cerrado": True}
        cur = self._cursor([gasto], cierres=["oct-26", "nov-26"],
                           participantes=[{"user_id": MARTIN, "share_amount": 5000},
                                          {"user_id": DANI, "share_amount": 5000}])
        with patch.object(dc, "periodo_actual", return_value="nov-26"):
            resultado, _ = correr(cur)

        assert resultado["gastos_borrados"] == 0
        assert resultado["ajustes"] == [{
            "descripcion": "Anulación: Cena (era de nov-26, cerrado)",
            "periodo_original": "nov-26", "periodo_ajuste": "dic-26", "monto": 5000.0}]
        alta = cur.sqls("INSERT INTO fincheck.shared_expenses")[0]
        assert "'Ajustes'" in alta[0] and "'ajuste_deshacer'" in alta[0] and "ON CONFLICT" in alta[0]
        group, desc, fecha, monto, moneda, pagador, creador, periodo, ref = alta[1]
        assert (pagador, creador, monto, periodo, ref) == (DANI, MARTIN, 5000.0, "dic-26", f"anulacion:e-1:{DANI}")
        # La otra persona "paga" y quien cargó le debe su parte: anula el saldo.
        partes = cur.sqls("INSERT INTO fincheck.shared_expense_participants")[0][1]
        assert partes == [("aj-1", DANI, 0), ("aj-1", MARTIN, 5000.0)]
        # El gasto cerrado no se borra, pero libera su identidad.
        assert not cur.sqls("DELETE FROM fincheck.shared_expenses")
        renombre = cur.sqls("UPDATE fincheck.shared_expenses SET source_ref")[0][1]
        assert renombre == ("movimiento:mov-1:deshecho:e-1", "e-1")

    def test_serie_con_cuotas_cerradas_y_abiertas(self):
        base = {"group_id": GRUPO, "currency": "ARS", "paid_by": MARTIN, "description": "Heladera 1/3",
                "source_ref": None, "deleted_at": None, "recurrence_id": "rec-1"}
        cur = self._cursor(
            [{**base, "id": "e-1", "period": "nov-26", "cerrado": True},
             {**base, "id": "e-2", "period": "dic-26", "cerrado": False},
             {**base, "id": "e-3", "period": "ene-27", "cerrado": False}],
            recurrencias=["rec-1"], cierres=["nov-26"],
            participantes=[{"user_id": MARTIN, "share_amount": 1000}, {"user_id": DANI, "share_amount": 1000}])
        with patch.object(dc, "periodo_actual", return_value="dic-26"):
            resultado, _ = correr(cur)

        assert resultado["gastos_borrados"] == 2
        assert cur.sqls("DELETE FROM fincheck.shared_expenses WHERE id = ANY")[0][1] == (["e-2", "e-3"],)
        assert [a["periodo_ajuste"] for a in resultado["ajustes"]] == ["dic-26"]
        # La plantilla queda (una cuota cerrada la referencia): archivada y con
        # la identidad liberada, para que volver a aceptar cree otra serie.
        archivo = cur.sqls("UPDATE fincheck.shared_recurrences")[0]
        assert "archived_at=COALESCE" in archivo[0] and "':deshecho:'" in archivo[0]
        assert not cur.sqls("DELETE FROM fincheck.shared_recurrences")

    def test_serie_toda_abierta_borra_la_plantilla(self):
        base = {"group_id": GRUPO, "currency": "ARS", "paid_by": MARTIN, "description": "Heladera",
                "source_ref": None, "deleted_at": None, "recurrence_id": "rec-1", "cerrado": False}
        cur = self._cursor([{**base, "id": "e-1", "period": "dic-26"}], recurrencias=["rec-1"])
        correr(cur)
        assert cur.sqls("DELETE FROM fincheck.shared_recurrences")[0][1] == ("rec-1",)

    def test_cuota_cerrada_ya_borrada_no_genera_ajuste(self):
        gasto = {"id": "e-1", "group_id": GRUPO, "period": "nov-26", "currency": "ARS", "paid_by": MARTIN,
                 "description": "Cena", "source_ref": "movimiento:mov-1", "deleted_at": "2026-11-20",
                 "recurrence_id": None, "cerrado": True}
        cur = self._cursor([gasto], cierres=["nov-26"])
        resultado, _ = correr(cur)
        assert resultado["ajustes"] == []
        assert not cur.sqls("INSERT INTO fincheck.shared_expenses")


class TestRevisionCodex:
    def test_compartido_sin_deuda_visible_no_borra_el_gasto(self):
        # Ej. la otra persona salió del grupo y RLS oculta la deuda: borrar
        # solo el gasto personal la dejaría colgada.
        cur = CursorGuionado([
            ("WHERE reconciliation_transaction_id=", []),
            ("FROM fincheck.detected_movements WHERE user_id", MOV_CARGADO),
            ("SELECT group_id FROM fincheck.shared_expenses", []),
            ("FROM fincheck.transactions", TX_COMPARTIDA),
        ])
        with pytest.raises(CompartidoNoEncontrado):
            correr(cur)
        assert not cur.sqls("DELETE FROM fincheck.transactions")
        assert not cur.sqls("UPDATE fincheck.detected_movements")

    def test_carga_con_compartido_pendiente_se_puede_deshacer(self):
        cur = CursorGuionado([
            ("WHERE reconciliation_transaction_id=", []),
            ("FROM fincheck.detected_movements WHERE user_id",
             [{"status": "CARGADO_SIN_LEDGER", "reconciliation_transaction_id": None}]),
            ("SELECT group_id FROM fincheck.shared_expenses", []),
            ("FROM fincheck.transactions", TX_COMPARTIDA),
        ])
        resultado, _ = correr(cur)
        assert resultado == {"ajustes": [], "gastos_borrados": 0}
        assert cur.sqls("DELETE FROM fincheck.transactions")
        assert "ledger_pending=NULL" in cur.sqls("UPDATE fincheck.detected_movements")[0][0]

    def test_crear_gasto_libera_la_identidad_en_la_misma_transaccion(self):
        from services.shared_ledger_db import SharedLedgerStore
        cur = CursorGuionado([("INSERT INTO fincheck.shared_expenses", [{"id": "e-nuevo"}])])

        class Pool:
            closed = False

            def connection(self):
                return _Ctx(_Conn(cur))

        store = SharedLedgerStore.__new__(SharedLedgerStore)
        store._pool = Pool()
        with patch.object(SharedLedgerStore, "_bloquear_grupo", AsyncMock()):
            asyncio.run(store.crear_gasto(
                group_id=GRUPO, user_id=MARTIN, descripcion="Cena", categoria="Hogar", moneda="ARS",
                monto=1000, occurred_on=__import__("datetime").date(2026, 12, 1), pagado_por_user_id=MARTIN,
                participantes_user_ids=[MARTIN, DANI], modo="exacto",
                splits_por_user_id={MARTIN: {"amount": 500}, DANI: {"amount": 500}},
                source_ref="movimiento:mov-1", liberar_inactivo=True))
        sqls = [s for s, _ in cur.ejecutados]
        borrado = next(i for i, s in enumerate(sqls) if s.startswith("DELETE FROM fincheck.shared_expenses"))
        alta = next(i for i, s in enumerate(sqls) if s.startswith("INSERT INTO fincheck.shared_expenses"))
        assert borrado < alta  # mismo cursor, antes del alta
        assert "deleted_at IS NOT NULL" in sqls[borrado]


class _Ctx:
    def __init__(self, valor):
        self.valor = valor

    async def __aenter__(self):
        return self.valor

    async def __aexit__(self, *exc):
        return False


class _Conn:
    def __init__(self, cur):
        self.cur = cur

    def transaction(self):
        return _Ctx(None)

    def cursor(self):
        return _Ctx(self.cur)


class TestPeriodoDestino:
    def test_sin_cierres_es_el_mes_actual(self):
        assert periodo_destino_ajuste([], hoy="dic-26") == "dic-26"

    def test_cierre_posterior_al_mes_actual_empuja_al_siguiente(self):
        # Un mes abierto ANTERIOR a otro cerrado no sirve (Codex).
        assert periodo_destino_ajuste(["nov-26", "ene-27"], hoy="dic-26") == "feb-27"

    def test_cierres_viejos_no_mueven_el_mes_actual(self):
        assert periodo_destino_ajuste(["sep-26", "oct-26"], hoy="dic-26") == "dic-26"

    def test_orden_por_fecha_y_no_por_texto(self):
        # "sep-26" > "ene-27" como texto; tiene que ganar ene-27.
        assert periodo_destino_ajuste(["sep-26", "ene-27"], hoy="sep-26") == "feb-27"


class TestEndpoint:
    def _llamar(self, efecto):
        from webapp.backend import main as wm
        store = AsyncMock()
        store.deshacer = AsyncMock(side_effect=efecto) if isinstance(efecto, Exception) else AsyncMock(return_value=efecto)
        with patch("services.deshacer_carga_db.DeshacerCargaStore", return_value=store), \
                patch.object(wm, "_user_id_postgres", return_value=MARTIN):
            return asyncio.run(wm.deshacer_carga_movimiento("mov-1", _auth="martin@test"))

    def test_ok_devuelve_los_ajustes(self):
        r = self._llamar({"ajustes": [{"monto": 1}], "gastos_borrados": 1})
        assert r == {"ok": True, "ajustes": [{"monto": 1}], "gastos_borrados": 1}

    @pytest.mark.parametrize("error,status,codigo", [
        (MovimientoNoEncontrado("x"), 404, "no_encontrado"),
        (MovimientoNoCargado("x"), 409, "no_cargado"),
        (ConfirmadoPorResumen("x"), 409, "confirmado_por_resumen"),
        (CargaAmbigua("x"), 409, "ambiguo"),
        (CompartidoNoEncontrado("x"), 409, "compartido_no_encontrado"),
    ])
    def test_errores_con_codigo(self, error, status, codigo):
        from fastapi import HTTPException
        with pytest.raises(HTTPException) as exc:
            self._llamar(error)
        assert exc.value.status_code == status
        assert exc.value.detail == {"codigo": codigo, "mensaje": "x"}


class TestReaceptarReviveLaPapelera:
    def _sql(self, revivir):
        from services.personal_data_db import PersonalDataStore
        cur = CursorGuionado([("INSERT INTO fincheck.transactions", [{"id": "tx-1", "inserted": False}])])
        asyncio.run(PersonalDataStore._upsert_transaccion_con_cursor(
            cur, user_id=MARTIN, source="gastos_bot", source_ref="detected:mov-1",
            occurred_on=__import__("datetime").date(2026, 12, 1), description="Cena",
            monto_con_signo=1000, external_ref="mov-1", revivir_papelera=revivir))
        return cur.sqls("INSERT INTO fincheck.transactions")[0][0]

    def test_aceptar_limpia_deleted_at(self):
        assert "deleted_at = NULL" in self._sql(True)

    def test_el_resto_de_los_callers_no(self):
        assert "deleted_at" not in self._sql(False)


class TestLiberarSourceRefInactivo:
    """Auditoría de cobertura 12-dic-26: ramas de meses cerrados y de series."""

    def _correr(self, recurrencias=(), quedan_gastos=False):
        from services.shared_ledger_db import SharedLedgerStore
        cur = CursorGuionado([
            ("FROM fincheck.shared_recurrences", [{"id": r} for r in recurrencias]),
            ("SELECT 1 FROM fincheck.shared_expenses WHERE recurrence_id", [{"x": 1}] if quedan_gastos else []),
        ])
        asyncio.run(SharedLedgerStore._liberar_source_ref_inactivo_con_cursor(cur, GRUPO, "movimiento:mov-1"))
        return cur

    def test_borra_meses_abiertos_y_renombra_los_cerrados_sin_tocar_la_deuda_activa(self):
        cur = self._correr()
        borrado, renombre = cur.sqls("DELETE FROM fincheck.shared_expenses")[0], cur.sqls("UPDATE fincheck.shared_expenses")[0]
        assert "deleted_at IS NOT NULL" in borrado[0] and "NOT EXISTS" in borrado[0] and "reverted_at IS NULL" in borrado[0]
        assert ":deshecho:" in renombre[0] and "deleted_at IS NOT NULL" in renombre[0]
        assert borrado[1] == renombre[1] == (GRUPO, "movimiento:mov-1")
        assert cur.ejecutados.index(borrado) < cur.ejecutados.index(renombre)
        assert not cur.sqls("shared_recurrences SET") and not cur.sqls("DELETE FROM fincheck.shared_recurrences")

    def test_serie_archivada_sin_gastos_que_conservar_se_borra(self):
        cur = self._correr(recurrencias=["r-1"])
        assert cur.sqls("DELETE FROM fincheck.shared_recurrences")[0][1] == ("r-1",)
        assert not cur.sqls("UPDATE fincheck.shared_recurrences")

    def test_serie_archivada_con_meses_cerrados_se_renombra(self):
        cur = self._correr(recurrencias=["r-1"], quedan_gastos=True)
        renombre = cur.sqls("UPDATE fincheck.shared_recurrences")
        assert renombre and ":deshecho:" in renombre[0][0] and renombre[0][1] == ("r-1",)
        assert not cur.sqls("DELETE FROM fincheck.shared_recurrences")


def test_endpoint_compartido_ocupado_da_409():
    from fastapi import HTTPException
    from services.shared_ledger_db import BloqueoGrupoTimeout
    with pytest.raises(HTTPException) as exc:
        TestEndpoint()._llamar(BloqueoGrupoTimeout(GRUPO))
    assert exc.value.status_code == 409 and exc.value.detail["codigo"] == "ocupado"
