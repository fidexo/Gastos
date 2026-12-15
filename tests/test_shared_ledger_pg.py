"""
tests/test_shared_ledger_pg.py — webapp/backend/shared_ledger_pg.py, la
capa de API del ledger compartido sobre Postgres (reemplazo de Splitwise,
migración iniciada 18-ago-26, ver Skills/fincheck-supabase-migration y el
plan de esa fecha).

Se monta bajo /api/ledger como router productivo, en reemplazo del router
Sheets. Estos tests validan la ORQUESTACIÓN (permisos, validación,
armado de la respuesta) contra un `SharedLedgerStore` fake (AsyncMock), sin
Postgres real -- las queries SQL en sí ya se probaron a mano vía MCP contra
el esquema real (grupo Martin+Dani, inserts/updates/trigger de
validate_shared_members) antes de escribir este archivo.

Correr: pytest tests/test_shared_ledger_pg.py -v
"""
import asyncio
import datetime
import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import webapp.backend.main as wm
import webapp.backend.shared_ledger_pg as wlp
from services.shared_ledger_db import (
    BloqueoGrupoTimeout, CierreActivoExistente, CierrePeriodoSiguienteCerrado,
    ConflictoIdempotencia, ConflictoVersion,
    ConexionIntegranteError,
    EmailIntegranteEnUso,
    PeriodoCerradoConcurrente,
)

MARTIN = "41bfbfa0-6f02-5c97-82b9-39c7f5a1de14"
DANI = "ba08d6d4-088d-51f4-80e7-5fbf885bf5ee"
GROUP = "3d647f28-d3ef-5ce7-b462-19492754c543"
BEA = "50fc1b39-8825-5130-bfa2-c006bdf0d4a5"
GROUP_BEA = "67cad37a-c12e-590b-8239-88acba0a74bc"
PERSONA_POR_UID = {MARTIN: "Martin", DANI: "Daniela"}
UID_POR_PERSONA = {v: k for k, v in PERSONA_POR_UID.items()}

wm.app.dependency_overrides[wlp.require_user_id] = lambda: MARTIN
client = TestClient(wm.app)


def _fake_store():
    store = MagicMock()
    store.group_y_personas = AsyncMock(return_value=(GROUP, dict(PERSONA_POR_UID), dict(UID_POR_PERSONA)))
    store.listar_relaciones = AsyncMock(return_value=[
        {"user_id": DANI, "full_name": "Daniela", "first_name": "Daniela", "group_id": GROUP},
    ])
    store.miembros = AsyncMock(return_value=[
        {"user_id": MARTIN, "persona": "Martin", "estado": "active", "claimed": True, "expected_email": None},
        {"user_id": DANI, "persona": "Daniela", "estado": "active", "claimed": True, "expected_email": None},
    ])
    store.listar_movimientos = AsyncMock(return_value=[])
    store.listar_cierres = AsyncMock(return_value=[])
    store.listar_recurrencias = AsyncMock(return_value=[])
    store.cargar_compartido_completo = AsyncMock(return_value={"relaciones": [], "por_group_id": {}})
    store.obtener_gasto = AsyncMock(return_value=None)
    store.obtener_settlement = AsyncMock(return_value=None)
    store.existe_cierre_activo = AsyncMock(return_value=False)
    store.periodos_cerrados = AsyncMock(return_value=[])
    store.obtener_versiones_gastos_futuros = AsyncMock(return_value={"exp-1": 1, "exp-2": 1, "exp-3": 1})
    store.crear_gasto = AsyncMock(return_value="exp-1")
    store.editar_gasto = AsyncMock(return_value=None)
    store.editar_gasto_por_source_ref = AsyncMock(return_value=True)
    store.serie_por_source_ref = AsyncMock(return_value=None)
    store.fecha_de_gasto_por_source_ref = AsyncMock(return_value=(datetime.date(2026, 9, 20), "sep-26"))
    store.editar_gastos_futuros = AsyncMock(return_value=3)
    store.marcar_papelera_gasto = AsyncMock()
    store.marcar_papelera_gasto_por_source_ref = AsyncMock(return_value=True)
    store.marcar_papelera_gastos_futuros = AsyncMock(return_value=3)
    store.restaurar_gasto = AsyncMock()
    store.restaurar_gasto_por_source_ref = AsyncMock(return_value=True)
    store.restaurar_gastos_futuros = AsyncMock(return_value=0)
    store.marcar_papelera_settlement = AsyncMock()
    store.restaurar_settlement = AsyncMock()
    store.obtener_pago_idempotente = AsyncMock(return_value=[])
    store.crear_settlements = AsyncMock(return_value=[
        {"id": "stl-1", "periodo": "ago-26", "monto": 300.0},
    ])
    store.crear_cierre = AsyncMock(return_value="clo-1")
    store.crear_cierre_con_carry = AsyncMock(return_value=("clo-1", "carry-1", 500.0))
    store.revertir_cierre = AsyncMock(return_value=None)
    store.crear_recurrencia = AsyncMock(return_value="rec-1")
    store.crear_recurrencia_con_gastos = AsyncMock(
        return_value={"recurrence_id": "rec-1", "primera_expense_id": "exp-1", "creado_ahora": True})
    store.archivar_integrante = AsyncMock()
    store.reactivar_integrante = AsyncMock()
    store.crear_persona_bilateral = AsyncMock(return_value=(BEA, GROUP_BEA))
    store.asignar_email_integrante = AsyncMock(return_value={
        "resultado": "updated", "real_user_id": None, "real_display_name": None,
        "connection_request_id": None,
    })
    store.listar_conexiones = AsyncMock(return_value=[])
    store.aceptar_conexion = AsyncMock()
    store.rechazar_conexion = AsyncMock()
    store._ensure_open = AsyncMock()
    store._pool = MagicMock()
    return store


def test_sincronizar_gasto_manual_actualiza_ledger_por_source_ref(fake_store):
    asyncio.run(wlp.sincronizar_gasto_manual(
        user_id=MARTIN, source_ref="app:tx-1", compartido_con_anterior=DANI,
        compartido_con=DANI, descripcion="Cena", categoria="Hogar",
        monto_total=1000, valor_compartido=400, fecha=datetime.date(2026, 9, 1),
    ))

    kwargs = fake_store.editar_gasto_por_source_ref.await_args.kwargs
    assert kwargs["group_id"] == GROUP
    assert kwargs["source_ref"] == "gasto_manual:app:tx-1"
    assert kwargs["splits_por_user_id"][DANI]["amount"] == 400
    fake_store.restaurar_gasto_por_source_ref.assert_not_awaited()


def test_edicion_de_pdf_reusa_identidad_migrada_y_no_crea_segunda_deuda(fake_store):
    """Último tramo mail recurrente -> PDF -> edición desde Movimientos:
    tras migrar la plantilla, la edición busca exactamente el destino nuevo."""
    asyncio.run(wlp.sincronizar_gasto_manual(
        user_id=MARTIN, source_ref="pdf:ext-1", compartido_con_anterior=DANI,
        compartido_con=DANI, descripcion="Cena corregida", categoria="Hogar",
        monto_total=1200, valor_compartido=500, fecha=datetime.date(2026, 9, 1),
    ))

    assert fake_store.editar_gasto_por_source_ref.await_args.kwargs["source_ref"] == "gasto_manual:pdf:ext-1"
    fake_store.crear_gasto.assert_not_awaited()


_CUOTA_ABIERTA = {"id": "exp-2", "occurred_on": datetime.date(2026, 10, 1),
                  "description": "Heladera (2/3)", "category": "Hogar", "currency": "ARS"}


def _serie(activa=_CUOTA_ABIERTA, borrada=None, parte_dani=400):
    return {"amount": 1000, "splits": {MARTIN: 1000 - parte_dani, DANI: parte_dani},
            "primera_activa": activa, "primera_borrada": borrada}


def _kwargs_serie(**extra):
    return dict(
        user_id=MARTIN, source_ref="detected:mov-1", compartido_con_anterior=DANI,
        compartido_con=DANI, descripcion="Heladera", categoria="Hogar",
        monto_total=1000, valor_compartido=400, fecha=datetime.date(2026, 9, 1),
        conservar_periodo=True, **extra)


def test_cuotas_papelera_y_restaurar_desde_movimientos_mueven_las_cuotas_abiertas(fake_store):
    """Antes daba 409 "No se encontró la deuda compartida original" y el gasto
    personal no se podía borrar."""
    fake_store.marcar_papelera_gasto_por_source_ref = AsyncMock(return_value=False)
    fake_store.restaurar_gasto_por_source_ref = AsyncMock(return_value=False)
    fake_store.serie_por_source_ref = AsyncMock(return_value=_serie())
    asyncio.run(wlp.sincronizar_gasto_manual(**_kwargs_serie(papelera=True)))
    fake_store.marcar_papelera_gastos_futuros.assert_awaited_once_with("exp-2", MARTIN)

    fake_store.serie_por_source_ref = AsyncMock(return_value=_serie(
        activa=None, borrada={**_CUOTA_ABIERTA, "deleted_at": "t"}))
    asyncio.run(wlp.sincronizar_gasto_manual(**_kwargs_serie(papelera=False)))
    fake_store.restaurar_gastos_futuros.assert_awaited_once_with("exp-2", MARTIN)


def test_cuotas_cambiar_reparto_edita_las_cuotas_abiertas(fake_store):
    fake_store.editar_gasto_por_source_ref = AsyncMock(return_value=False)
    fake_store.serie_por_source_ref = AsyncMock(return_value=_serie(parte_dani=500))
    asyncio.run(wlp.sincronizar_gasto_manual(**_kwargs_serie()))
    kwargs = fake_store.editar_gastos_futuros.await_args.kwargs
    assert kwargs["expense_id"] == "exp-2"
    assert kwargs["descripcion_base"] == "Heladera"
    assert kwargs["splits_persona"] == {MARTIN: 600, DANI: 400}
    assert kwargs["occurred_on"] == datetime.date(2026, 10, 1)
    fake_store.crear_gasto.assert_not_awaited()


def test_cuotas_dejar_de_compartir_y_volver_a_compartir(fake_store):
    fake_store.marcar_papelera_gasto_por_source_ref = AsyncMock(return_value=False)
    fake_store.serie_por_source_ref = AsyncMock(return_value=_serie())
    asyncio.run(wlp.sincronizar_gasto_manual(**{**_kwargs_serie(), "compartido_con": None}))
    fake_store.marcar_papelera_gastos_futuros.assert_awaited_once_with("exp-2", MARTIN)

    # Volver a compartir restaura el lote en vez de crear una deuda nueva.
    fake_store.editar_gasto_por_source_ref = AsyncMock(return_value=False)
    fake_store.serie_por_source_ref = AsyncMock(side_effect=[
        _serie(activa=None, borrada={**_CUOTA_ABIERTA, "deleted_at": "t"}), _serie()])
    asyncio.run(wlp.sincronizar_gasto_manual(**{**_kwargs_serie(), "compartido_con_anterior": None}))
    fake_store.restaurar_gastos_futuros.assert_awaited_once_with("exp-2", MARTIN)
    fake_store.crear_gasto.assert_not_awaited()
    fake_store.editar_gastos_futuros.assert_not_awaited()


def test_cuotas_volver_a_compartir_con_otra_persona_no_crea_un_gasto_unico(fake_store):
    """La serie quedó en el grupo de la persona anterior: un alta única
    perdería las cuotas siguientes (hallazgo Codex 9-dic-26)."""
    fake_store.editar_gasto_por_source_ref = AsyncMock(return_value=False)
    fake_store.serie_por_source_ref = AsyncMock(
        side_effect=lambda group_id, *_: None if group_id else _serie(activa=None))
    with pytest.raises(wlp.HTTPException) as exc:
        asyncio.run(wlp.sincronizar_gasto_manual(**{**_kwargs_serie(), "compartido_con_anterior": None}))
    assert exc.value.status_code == 409
    fake_store.crear_gasto.assert_not_awaited()


def test_cuotas_pasar_a_otra_persona_avisa_que_va_por_compartido(fake_store):
    fake_store.marcar_papelera_gasto_por_source_ref = AsyncMock(return_value=False)
    fake_store.serie_por_source_ref = AsyncMock(return_value=_serie())
    with pytest.raises(wlp.HTTPException) as exc:
        asyncio.run(wlp.sincronizar_gasto_manual(**{**_kwargs_serie(), "compartido_con_anterior": BEA}))
    assert exc.value.status_code == 409 and "Compartido" in exc.value.detail
    fake_store.marcar_papelera_gastos_futuros.assert_not_awaited()


def test_editar_gasto_compartido_en_cuotas_no_crea_deuda_suelta(fake_store):
    """8-dic-26: la serie aceptada en Registros guarda el source_ref solo en la
    plantilla; editar la descripción creaba un gasto suelto y duplicaba la cuota."""
    fake_store.editar_gasto_por_source_ref = AsyncMock(return_value=False)
    fake_store.serie_por_source_ref = AsyncMock(return_value=_serie())
    kwargs = dict(
        user_id=MARTIN, source_ref="detected:mov-1", compartido_con_anterior=DANI,
        compartido_con=DANI, descripcion="Cena corregida", categoria="Hogar",
        monto_total=1000, valor_compartido=400, fecha=datetime.date(2026, 9, 1),
        conservar_periodo=True,
    )
    asyncio.run(wlp.sincronizar_gasto_manual(**kwargs))
    fake_store.crear_gasto.assert_not_awaited()

    with pytest.raises(wlp.HTTPException) as exc:
        asyncio.run(wlp.sincronizar_gasto_manual(**{**kwargs, "monto_total": 1500}))
    assert exc.value.status_code == 409
    fake_store.crear_gasto.assert_not_awaited()
    fake_store.crear_recurrencia_con_gastos.assert_not_awaited()


def test_sincronizar_conservando_periodo_no_manda_fecha_ni_periodo(fake_store):
    asyncio.run(wlp.sincronizar_gasto_manual(
        user_id=MARTIN, source_ref="detected:mov-1", compartido_con_anterior=DANI,
        compartido_con=DANI, descripcion="Cena", categoria="Hogar",
        monto_total=1000, valor_compartido=400, fecha=datetime.date(2026, 10, 1),
        conservar_periodo=True,
    ))

    kwargs = fake_store.editar_gasto_por_source_ref.await_args.kwargs
    assert kwargs["occurred_on"] is None and kwargs["periodo"] is None
    fake_store.existe_cierre_activo.assert_not_awaited()


def test_cambio_de_contraparte_en_tarjeta_hereda_la_fecha_real_de_la_deuda_vieja(fake_store):
    fake_store.editar_gasto_por_source_ref = AsyncMock(return_value=False)
    fake_store.crear_gasto = AsyncMock(return_value=("exp-1", True))
    asyncio.run(wlp.sincronizar_gasto_manual(
        user_id=MARTIN, source_ref="app:tx-1", compartido_con_anterior=BEA,
        compartido_con=DANI, descripcion="Cena", categoria="Hogar",
        monto_total=1000, valor_compartido=400, fecha=datetime.date(2026, 10, 1),
        conservar_periodo=True,
    ))

    fake_store.marcar_papelera_gasto_por_source_ref.assert_awaited_once()
    assert fake_store.crear_gasto.await_args.kwargs["occurred_on"] == datetime.date(2026, 9, 20)
    assert fake_store.crear_gasto.await_args.kwargs["periodo"] == "sep-26"


def test_cambio_de_contraparte_resuelve_cada_contraparte_una_sola_vez(fake_store):
    """Auditoría 12-dic-26 (rendimiento): antes la nueva contraparte se
    resolvía 3 veces (validar, cierre, operación final), 4 consultas cada una."""
    asyncio.run(wlp.sincronizar_gasto_manual(
        user_id=MARTIN, source_ref="app:tx-1", compartido_con_anterior=BEA,
        compartido_con=DANI, descripcion="Cena", categoria="Hogar",
        monto_total=1000, valor_compartido=400, fecha=datetime.date(2026, 10, 1),
        conservar_periodo=True,
    ))
    contrapartes = [c.kwargs["contraparte_user_id"] for c in fake_store.group_y_personas.await_args_list]
    assert sorted(contrapartes) == sorted([BEA, DANI])
    fake_store.editar_gasto_por_source_ref.assert_awaited_once()


def test_cambio_de_contraparte_en_tarjeta_409_sin_archivar_si_periodo_destino_cerrado(fake_store):
    fake_store.existe_cierre_activo = AsyncMock(return_value=True)
    with pytest.raises(wlp.HTTPException) as exc:
        asyncio.run(wlp.sincronizar_gasto_manual(
            user_id=MARTIN, source_ref="app:tx-1", compartido_con_anterior=BEA,
            compartido_con=DANI, descripcion="Cena", categoria="Hogar",
            monto_total=1000, valor_compartido=400, fecha=datetime.date(2026, 10, 1),
            conservar_periodo=True,
        ))
    assert exc.value.status_code == 409
    fake_store.marcar_papelera_gasto_por_source_ref.assert_not_awaited()


def test_cambio_de_contraparte_422_sin_archivar_si_el_reparto_es_invalido(fake_store):
    with pytest.raises(wlp.HTTPException) as exc:
        asyncio.run(wlp.sincronizar_gasto_manual(
            user_id=MARTIN, source_ref="app:tx-1", compartido_con_anterior=BEA,
            compartido_con=DANI, descripcion="Cena", categoria="Hogar",
            monto_total=1000, valor_compartido=1500, fecha=datetime.date(2026, 10, 1),
        ))
    assert exc.value.status_code == 422
    fake_store.marcar_papelera_gasto_por_source_ref.assert_not_awaited()


def test_cambio_de_contraparte_sin_conservar_periodo_usa_la_fecha_recibida(fake_store):
    fake_store.editar_gasto_por_source_ref = AsyncMock(return_value=False)
    fake_store.crear_gasto = AsyncMock(return_value=("exp-1", True))
    asyncio.run(wlp.sincronizar_gasto_manual(
        user_id=MARTIN, source_ref="app:tx-1", compartido_con_anterior=BEA,
        compartido_con=DANI, descripcion="Cena", categoria="Hogar",
        monto_total=1000, valor_compartido=400, fecha=datetime.date(2026, 10, 1),
    ))
    fake_store.fecha_de_gasto_por_source_ref.assert_not_awaited()
    assert fake_store.crear_gasto.await_args.kwargs["occurred_on"] == datetime.date(2026, 10, 1)


def test_sincronizar_gasto_de_registros_reusa_source_ref_del_ledger(fake_store):
    asyncio.run(wlp.sincronizar_gasto_manual(
        user_id=MARTIN, source_ref="detected:mov-1", compartido_con_anterior=DANI,
        compartido_con=DANI, descripcion="Cena", categoria="Hogar",
        monto_total=1000, valor_compartido=400, fecha=datetime.date(2026, 9, 1),
    ))

    assert fake_store.editar_gasto_por_source_ref.await_args.kwargs["source_ref"] == "movimiento:mov-1"
    fake_store.restaurar_gasto_por_source_ref.assert_not_awaited()
    fake_store.crear_gasto.assert_not_awaited()


def test_sincronizar_gasto_manual_archiva_al_quitar_compartido(fake_store):
    asyncio.run(wlp.sincronizar_gasto_manual(
        user_id=MARTIN, source_ref="app:tx-1", compartido_con_anterior=DANI,
        compartido_con=None, descripcion="Cena", categoria="Hogar",
        monto_total=1000, valor_compartido=None, fecha=datetime.date(2026, 9, 1),
    ))

    fake_store.marcar_papelera_gasto_por_source_ref.assert_awaited_once_with(
        GROUP, "gasto_manual:app:tx-1", MARTIN)


def test_sincronizar_papelera_y_restaurar_de_registros_usan_identidad_existente(fake_store):
    base = dict(
        user_id=MARTIN, source_ref="detected:mov-2", compartido_con_anterior=DANI,
        compartido_con=DANI, descripcion="Cena", categoria="Hogar",
        monto_total=1000, valor_compartido=400, fecha=datetime.date(2026, 9, 1),
    )
    asyncio.run(wlp.sincronizar_gasto_manual(**base, papelera=True))
    asyncio.run(wlp.sincronizar_gasto_manual(**base, papelera=False))

    fake_store.marcar_papelera_gasto_por_source_ref.assert_awaited_once_with(
        GROUP, "movimiento:mov-2", MARTIN)
    fake_store.restaurar_gasto_por_source_ref.assert_awaited_once_with(
        GROUP, "movimiento:mov-2", MARTIN)


@pytest.fixture(autouse=True)
def fake_store(monkeypatch):
    store = _fake_store()
    store.pool_stats = MagicMock(return_value={"requests_waiting": 0})
    monkeypatch.setattr(wlp, "_store", store)
    monkeypatch.setattr(wlp, "_categorias_validas", AsyncMock(return_value=["Ajustes", "Hogar"]))
    return store


class TestListar:
    def test_api_ledger_esta_montado_una_vez_y_resuelve_al_router_postgres(self):
        # wm.app.routes no expone .path directo para routers incluidos en
        # esta version de FastAPI (quedan envueltos en _IncludedRouter) --
        # el contrato real ("un solo GET /api/ledger, sin duplicar con el
        # router Sheets viejo") se verifica via OpenAPI, que si resuelve el
        # arbol completo de rutas incluidas.
        operaciones = wm.app.openapi()["paths"]["/api/ledger"]
        assert list(operaciones.keys()) == ["get"]

    def test_request_con_persona_bea_resuelve_su_grupo(self, fake_store):
        async def resolver(_user_id, contraparte_user_id=None):
            if contraparte_user_id == BEA:
                personas = {MARTIN: "Martin", BEA: "Bea"}
                return GROUP_BEA, personas, {v: k for k, v in personas.items()}
            return GROUP, dict(PERSONA_POR_UID), dict(UID_POR_PERSONA)

        fake_store.group_y_personas = AsyncMock(side_effect=resolver)

        r = client.get(f"/api/ledger?persona={BEA}")

        assert r.status_code == 200
        fake_store.group_y_personas.assert_awaited_once_with(MARTIN, contraparte_user_id=BEA)
        fake_store.listar_movimientos.assert_awaited_once_with(
            GROUP_BEA, MARTIN, incluir_papelera=True,
        )

    def test_sin_persona_sigue_usando_grupo_martin_daniela(self, fake_store):
        r = client.get("/api/ledger")

        assert r.status_code == 200
        fake_store.group_y_personas.assert_awaited_once_with(MARTIN, contraparte_user_id=None)
        fake_store.listar_movimientos.assert_awaited_once_with(
            GROUP, MARTIN, incluir_papelera=True,
        )

    def test_relaciones_devuelve_todos_los_perfiles(self, fake_store):
        relaciones = [
            {"user_id": DANI, "full_name": "Daniela", "first_name": "Daniela", "group_id": GROUP},
            {"user_id": BEA, "full_name": "Bea", "first_name": "Bea", "group_id": GROUP_BEA},
        ]
        fake_store.listar_relaciones = AsyncMock(return_value=relaciones)

        r = client.get("/api/ledger/relaciones")

        assert r.status_code == 200
        assert r.json() == {"relaciones": relaciones}
        fake_store.listar_relaciones.assert_awaited_once_with(MARTIN)

    def test_compartido_equivale_a_endpoints_existentes_y_usa_una_llamada(self, fake_store):
        relacion = {
            "user_id": DANI, "id": DANI, "full_name": "Daniela", "first_name": "Daniela",
            "nombre": "Daniela", "group_id": GROUP,
        }
        recurrencia = {
            "id": "rec-1", "description": "Expensas", "recurrence_type": "mensual",
            "start_period": "ago-26", "amount": 306000, "amount_type": "cuota",
            "currency": "ARS", "category": "Hogar", "paid_by": MARTIN,
            "participant_ids": [MARTIN, DANI], "total_occurrences": None,
        }
        fake_store.listar_recurrencias.return_value = [recurrencia]
        ledger_viejo = client.get(f"/api/ledger?persona={DANI}").json()
        recurrencias_viejas = client.get(f"/api/ledger/recurrencias?persona={DANI}").json()["recurrencias"]
        fake_store.cargar_compartido_completo.return_value = {
            "relaciones": [relacion],
            "por_group_id": {GROUP: {
                "persona_por_user_id": dict(PERSONA_POR_UID),
                "movimientos": [], "cierres": [], "recurrencias": [recurrencia],
            }},
        }
        fake_store.reset_mock()

        r = client.get("/api/ledger/compartido")

        assert r.status_code == 200
        assert r.json()["relaciones"] == [relacion]
        assert r.json()["por_persona"][DANI] == {
            "ledger": ledger_viejo, "recurrencias": recurrencias_viejas,
        }
        fake_store.cargar_compartido_completo.assert_awaited_once_with(MARTIN)
        fake_store.listar_relaciones.assert_not_awaited()
        fake_store.group_y_personas.assert_not_awaited()
        fake_store.listar_movimientos.assert_not_awaited()
        fake_store.listar_cierres.assert_not_awaited()
        fake_store.listar_recurrencias.assert_not_awaited()

    def test_compartido_degrada_solo_la_relacion_que_falla(self, fake_store):
        relaciones = [
            {"user_id": DANI, "group_id": GROUP},
            {"user_id": BEA, "group_id": GROUP_BEA},
        ]
        fake_store.cargar_compartido_completo.return_value = {
            "relaciones": relaciones,
            "por_group_id": {
                GROUP: {
                    "persona_por_user_id": dict(PERSONA_POR_UID),
                    "movimientos": [], "cierres": [], "recurrencias": [],
                },
                GROUP_BEA: {
                    "persona_por_user_id": {BEA: "Bea"},
                    "movimientos": [], "cierres": [], "recurrencias": [],
                },
            },
        }

        r = client.get("/api/ledger/compartido")

        assert r.status_code == 200
        assert "ledger" in r.json()["por_persona"][DANI]
        assert "error" in r.json()["por_persona"][BEA]
        fake_store.cargar_compartido_completo.assert_awaited_once_with(MARTIN)

    @pytest.mark.parametrize("path", [
        "/api/ledger/recurrencias/importar-splitwise",
        "/api/ledger/recurrencias/descartar",
        "/api/ledger/splitwise",
        "/api/ledger/conciliaciones",
        "/api/ledger/sincronizaciones/reintentar",
    ])
    def test_endpoints_exclusivos_de_sheets_fueron_retirados(self, path):
        assert path not in wm.app.openapi()["paths"]

    def test_grupo_inexistente_404(self, fake_store):
        fake_store.group_y_personas = AsyncMock(return_value=(None, {}, {}))
        r = client.get("/api/ledger")
        assert r.status_code == 404

    def test_lista_vacia(self, fake_store):
        r = client.get("/api/ledger")
        assert r.status_code == 200
        body = r.json()
        assert body["persona"] == MARTIN
        assert body["persona_nombre"] == "Martin"
        assert body["movimientos"] == []
        assert body["saldos"] == {}
        assert body["sincronizados_ahora"] == []  # nunca hay que replicar en Postgres

    def test_calcula_saldos_reales_con_un_gasto(self, fake_store):
        """Prueba la integración real con finance/split_ledger.py (no
        mockeado) -- Martin pagó $1000 ARS repartido igual con Daniela,
        Daniela le debe a Martin $500."""
        fake_store.listar_movimientos = AsyncMock(return_value=[{
            "id": "exp-1", "fecha_serial": 1000, "descripcion": "Super", "categoria": "Hogar",
            "moneda": "ARS", "monto": 1000.0, "pagado_por": MARTIN, "participantes": [MARTIN, DANI],
            "modo": "igual", "splits": {}, "es_pago": False, "estado": "activo", "periodo": "ago-26",
        }])
        r = client.get("/api/ledger")
        assert r.status_code == 200
        assert r.json()["saldos"]["ARS"][DANI] == 500.0

    def test_saldo_no_cuenta_dos_veces_un_periodo_cerrado_con_carry(self, fake_store):
        """Cierre de ago-26 (Daniela debía 500) con carry de 500 en sep-26: el
        saldo total es 500, no 1000 (regresión 1-oct-26, caso Ramiro)."""
        def mov(id_, periodo, splits, modo):
            return {
                "id": id_, "fecha_serial": 1000, "descripcion": id_, "categoria": "Hogar",
                "moneda": "ARS", "monto": 1000.0 if modo == "igual" else 500.0,
                "pagado_por": MARTIN, "participantes": [MARTIN, DANI], "modo": modo,
                "splits": splits, "es_pago": False, "estado": "activo", "periodo": periodo,
            }
        fake_store.listar_movimientos = AsyncMock(return_value=[
            mov("ago", "ago-26", {}, "igual"),
            mov("carry", "sep-26", {MARTIN: 0.0, DANI: 500.0}, "exacto"),
        ])
        fake_store.listar_cierres = AsyncMock(return_value=[{
            "period": "ago-26", "counterpart_user_id": DANI, "currency": "ARS", "reverted_at": None,
        }])

        r = client.get("/api/ledger")

        assert r.status_code == 200
        assert r.json()["saldos"]["ARS"][DANI] == 500.0

    def test_get_devuelve_movimientos_saldos_y_transferencias(self, fake_store):
        fake_store.listar_movimientos = AsyncMock(return_value=[{
            "id": "exp-completo", "fecha_serial": 46233, "fecha": "30/07/2026",
            "descripcion": "Super", "categoria": "Hogar", "moneda": "ARS",
            "monto": 1000.0, "pagado_por": MARTIN,
            "participantes": [MARTIN, DANI], "modo": "igual", "splits": {},
            "es_pago": False, "estado": "activo", "periodo": "jul-26",
        }])

        r = client.get("/api/ledger")

        assert r.status_code == 200
        data = r.json()
        assert data["movimientos"][0]["fecha"] == "30/07/2026"
        assert data["saldos"] == {"ARS": {DANI: 500.0}}
        assert data["transferencias"] == {
            "ARS": [{"de": DANI, "a": MARTIN, "monto": 500.0}],
        }
        assert set(data) == {
            "persona", "persona_nombre", "movimientos", "saldados", "papelera", "saldos",
            "transferencias", "periodos", "sincronizados_ahora",
        }

    def test_get_emite_timing_sin_cambiar_respuesta(self, fake_store, caplog):
        fake_store.listar_movimientos = AsyncMock(return_value=[{
            "id": "exp-1", "fecha_serial": 1000, "descripcion": "Super", "categoria": "Hogar",
            "moneda": "ARS", "monto": 1000.0, "pagado_por": MARTIN,
            "participantes": [MARTIN, DANI], "modo": "igual", "splits": {},
            "es_pago": False, "estado": "activo", "periodo": "ago-26",
        }])

        with caplog.at_level(logging.INFO, logger=wlp.__name__):
            r = client.get("/api/ledger")

        assert r.status_code == 200
        assert r.json()["movimientos"][0]["id"] == "exp-1"
        assert r.json()["saldos"] == {"ARS": {DANI: 500.0}}
        linea = next(record.getMessage() for record in caplog.records if record.name == wlp.__name__)
        assert linea.startswith("ledger_timing contexto=")
        assert " movimientos=" in linea and " cierres=" in linea and " procesamiento=" in linea
        assert "gastos=1 pagos=0 cierres_count=0 periodos=1 pool=" in linea

    def test_integrantes_se_cargan_en_endpoint_lazy(self, fake_store):
        fake_store.miembros = AsyncMock(return_value=[
            {"user_id": MARTIN, "full_name": "Martin", "first_name": "Martin", "estado": "active", "claimed": True, "expected_email": None},
            {"user_id": DANI, "full_name": "Daniela", "first_name": "Daniela", "estado": "archived", "claimed": False, "expected_email": "dani@x.com"},
        ])

        r = client.get("/api/ledger/integrantes")

        assert r.status_code == 200
        assert r.json()["integrantes"] == [
            {"user_id": MARTIN, "full_name": "Martin", "first_name": "Martin", "nombre": "Martin", "estado": "activo", "claimed": True, "expected_email": None},
            {"user_id": DANI, "full_name": "Daniela", "first_name": "Daniela", "nombre": "Daniela", "estado": "archivado", "claimed": False, "expected_email": "dani@x.com"},
        ]

    def test_consultar_sincronizaciones_no_reintenta(self, fake_store):
        r = client.get("/api/ledger/sincronizaciones")

        assert r.status_code == 200
        assert r.json() == {"sincronizaciones_pendientes": []}
        fake_store.group_y_personas.assert_not_awaited()
        fake_store.listar_movimientos.assert_not_awaited()

    def test_contrato_saldo_es_bilateral_desde_la_persona_conectada(self, fake_store):
        bea = "50fc1b39-8825-5130-bfa2-c006bdf0d4a5"
        fake_store.group_y_personas = AsyncMock(return_value=(
            GROUP,
            {MARTIN: "Martin", DANI: "Daniela", bea: "Bea"},
            {"Martin": MARTIN, "Daniela": DANI, "Bea": bea},
        ))
        fake_store.listar_movimientos = AsyncMock(return_value=[{
            "id": "exp-bea", "fecha_serial": 46233, "descripcion": "Saldo inicial",
            "categoria": "Ajustes", "moneda": "ARS", "monto": 200.0,
            "pagado_por": bea, "participantes": [bea, MARTIN],
            "modo": "exacto", "splits": {bea: 0, MARTIN: 200},
            "es_pago": False, "estado": "activo", "periodo": "jul-26",
        }])

        r = client.get("/api/ledger")

        assert r.status_code == 200
        assert r.json()["saldos"] == {"ARS": {bea: -200.0}}
        assert r.json()["transferencias"] == {
            "ARS": [{"de": MARTIN, "a": bea, "monto": 200.0}],
        }


class TestVerComoAdmin:
    """require_user_id_lectura (26-ago-26, pedido de Martin): un admin puede
    pedir ?ver_como=<email> en los GET del ledger para ver a otro usuario
    de solo lectura -- ver skill fincheck-arquitectura. Nunca aplica a los
    endpoints de escritura (no declaran el parámetro, FastAPI lo ignora)."""

    def test_no_admin_con_ver_como_403(self, fake_store, monkeypatch):
        monkeypatch.setattr(wlp, "es_admin", AsyncMock(return_value=False))

        r = client.get("/api/ledger/relaciones?ver_como=dani@example.com")

        assert r.status_code == 403
        fake_store.listar_relaciones.assert_not_awaited()

    def test_admin_con_email_desconocido_404(self, fake_store, monkeypatch):
        monkeypatch.setattr(wlp, "es_admin", AsyncMock(return_value=True))
        monkeypatch.setattr(wlp.auth, "user_id_por_email", AsyncMock(return_value=None))

        r = client.get("/api/ledger/relaciones?ver_como=nadie@ejemplo.com")

        assert r.status_code == 404

    def test_admin_ve_el_ledger_del_target_no_el_propio(self, fake_store, monkeypatch):
        monkeypatch.setattr(wlp, "es_admin", AsyncMock(return_value=True))
        monkeypatch.setattr(wlp.auth, "user_id_por_email", AsyncMock(return_value=DANI))

        r = client.get("/api/ledger?ver_como=dani@example.com")

        assert r.status_code == 200
        # group_y_personas se llamó con el id de Dani (target), no con MARTIN
        # (el admin autenticado) -- si esto alguna vez llamara con MARTIN,
        # "ver como" mostraría el propio ledger del admin, no el de Dani.
        fake_store.group_y_personas.assert_awaited_with(DANI, contraparte_user_id=None)

    def test_escritura_ignora_ver_como_sigue_siendo_el_admin(self, fake_store, monkeypatch):
        monkeypatch.setattr(wlp, "es_admin", AsyncMock(return_value=True))
        monkeypatch.setattr(wlp.auth, "user_id_por_email", AsyncMock(return_value=DANI))
        body = {
            "descripcion": "Super", "fecha": "2026-08-18", "monto": 1000, "moneda": "ARS",
            "categoria": "Hogar", "pagado_por": MARTIN, "participantes": [MARTIN, DANI],
            "modo": "igual", "splits": {}, "version": None, "alcance": "solo",
        }

        r = client.post("/api/ledger/gastos?ver_como=dani@example.com", json=body)

        assert r.status_code == 200
        # crear_gasto se llamó con MARTIN (el propio admin) -- "ver como" no
        # aplica a la escritura, el endpoint ni siquiera lee el parámetro.
        assert fake_store.crear_gasto.await_args.kwargs["user_id"] == MARTIN


class TestCrearGasto:
    BODY = {
        "descripcion": "Super", "fecha": "2026-08-18", "monto": 1000, "moneda": "ARS",
        "categoria": "Hogar", "pagado_por": MARTIN, "participantes": [MARTIN, DANI],
        "modo": "igual", "splits": {},
    }

    def test_ok(self, fake_store):
        r = client.post("/api/ledger/gastos", json=self.BODY)
        assert r.status_code == 200
        assert r.json()["id"] == "exp-1"
        fake_store.crear_gasto.assert_awaited_once()
        kwargs = fake_store.crear_gasto.call_args.kwargs
        assert kwargs["pagado_por_user_id"] == MARTIN
        assert set(kwargs["participantes_user_ids"]) == {MARTIN, DANI}
        assert kwargs["splits_por_user_id"][MARTIN]["amount"] == 500.0
        assert kwargs["splits_por_user_id"][DANI]["amount"] == 500.0

    def test_rechaza_participante_archivado(self, fake_store):
        fake_store.miembros = AsyncMock(return_value=[
            {"user_id": MARTIN, "estado": "active"},
            {"user_id": DANI, "estado": "archived"},
        ])

        r = client.post("/api/ledger/gastos", json=self.BODY)

        assert r.status_code == 422
        assert r.json()["detail"] == (
            "El pagador y los participantes deben ser integrantes activos.")
        fake_store.crear_gasto.assert_not_awaited()

    def test_lock_timeout_da_503(self, fake_store):
        fake_store.crear_gasto = AsyncMock(side_effect=BloqueoGrupoTimeout(GROUP))
        r = client.post("/api/ledger/gastos", json=self.BODY)
        assert r.status_code == 503

    def test_periodo_con_cierre_activo_da_409(self, fake_store):
        fake_store.existe_cierre_activo = AsyncMock(return_value=True)

        r = client.post("/api/ledger/gastos", json=self.BODY)

        assert r.status_code == 409
        assert r.json()["detail"] == "Ese periodo ya esta cerrado, no se puede modificar"
        fake_store.existe_cierre_activo.assert_awaited_once_with(
            GROUP, "ago-26", "ARS", MARTIN)
        fake_store.crear_gasto.assert_not_awaited()

    def test_persona_bea_escribe_en_el_grupo_bea(self, fake_store):
        personas = {MARTIN: "Martin", BEA: "Bea"}
        fake_store.group_y_personas = AsyncMock(return_value=(
            GROUP_BEA, personas, {v: k for k, v in personas.items()},
        ))
        fake_store.miembros = AsyncMock(return_value=[
            {"user_id": MARTIN, "persona": "Martin", "estado": "active"},
            {"user_id": BEA, "persona": "Bea", "estado": "active"},
        ])
        body = {**self.BODY, "participantes": [MARTIN, BEA]}

        r = client.post(f"/api/ledger/gastos?persona={BEA}", json=body)

        assert r.status_code == 200
        fake_store.group_y_personas.assert_awaited_once_with(MARTIN, contraparte_user_id=BEA)
        assert fake_store.crear_gasto.call_args.kwargs["group_id"] == GROUP_BEA
        assert set(fake_store.crear_gasto.call_args.kwargs["participantes_user_ids"]) == {MARTIN, BEA}

    def test_no_participa_403(self, fake_store):
        """Martin (autenticado, ver dependency_overrides arriba) no figura
        ni como pagador ni como participante -- el chequeo de involucramiento
        corre ANTES que validar_gasto en el endpoint, así que esto da 403,
        no el 422 que daría validar_gasto por sí solo."""
        body = {**self.BODY, "pagado_por": DANI, "participantes": [DANI]}
        r = client.post("/api/ledger/gastos", json=body)
        assert r.status_code == 403

    def test_categoria_invalida_422(self, fake_store, monkeypatch):
        monkeypatch.setattr(wlp, "_categorias_validas", AsyncMock(return_value=["Hogar"]))
        body = {**self.BODY, "categoria": "NoExiste"}
        r = client.post("/api/ledger/gastos", json=body)
        assert r.status_code == 422

    def test_crear_gasto_acepta_categoria_propia_del_usuario(self, fake_store, monkeypatch):
        monkeypatch.setattr(wlp, "_categorias_validas", AsyncMock(return_value=["Hogar", "Mascotas"]))
        body = {
            **self.BODY, "categoria": "Mascotas", "descripcion": "Veterinaria",
        }

        r = client.post("/api/ledger/gastos", json=body)

        assert r.status_code == 200
        assert fake_store.crear_gasto.call_args.kwargs["categoria"] == "Mascotas"

    def test_modo_exacto_no_recalcula_splits(self, fake_store):
        body = {**self.BODY, "modo": "exacto", "splits": {MARTIN: 300, DANI: 700}}
        r = client.post("/api/ledger/gastos", json=body)
        assert r.status_code == 200
        kwargs = fake_store.crear_gasto.call_args.kwargs
        assert kwargs["splits_por_user_id"][MARTIN]["amount"] == 300.0
        assert kwargs["splits_por_user_id"][DANI]["amount"] == 700.0


class TestCompartirMovimientoPendiente:
    def test_gasto_unico_en_periodo_cerrado_va_al_primer_mes_abierto_con_el_original_en_el_nombre(self, fake_store):
        # 11-dic-26 (decisión de Martin): el mes cerrado no se reabre ni da
        # 409; la deuda va después del último cierre, con "(de ago-26)".
        fake_store.existe_cierre_activo = AsyncMock(return_value=True)
        fake_store.periodos_cerrados = AsyncMock(return_value=["ago-26", "sep-26"])
        fake_store.crear_gasto = AsyncMock(return_value=("exp-1", True))

        with patch("services.deshacer_carga_db.periodo_actual", return_value="sep-26"):
            asyncio.run(wlp.compartir_movimiento_pendiente(
                user_id=MARTIN,
                compartido_con=DANI,
                descripcion="Kiosco",
                categoria="Hogar",
                monto_total=5000,
                valor_compartido=2500,
                fecha=datetime.date(2026, 8, 18),
                source_ref="movimiento:1",
            ))

        kwargs = fake_store.crear_gasto.await_args.kwargs
        assert kwargs["liberar_inactivo"] is True
        assert kwargs["periodo"] == "oct-26"
        assert kwargs["descripcion"] == "Kiosco (de ago-26)"
        assert kwargs["source_ref"] == "movimiento:1"

    def test_recurrencia_con_una_cuota_en_mes_cerrado_arranca_despues_del_ultimo_cierre(self, fake_store):
        async def cierre_activo(_group_id, periodos, _moneda, _user_id):
            return "sep-26" in periodos

        fake_store.existe_cierre_activo = AsyncMock(side_effect=cierre_activo)
        fake_store.periodos_cerrados = AsyncMock(return_value=["sep-26"])
        fake_store.crear_recurrencia_con_gastos = AsyncMock(return_value={
            "recurrence_id": "rec-1", "creado_ahora": True, "primera_expense_id": "exp-1"})

        with patch("services.deshacer_carga_db.periodo_actual", return_value="ago-26"):
            asyncio.run(wlp.compartir_movimiento_pendiente(
                user_id=MARTIN,
                compartido_con=DANI,
                descripcion="Seguro",
                categoria="Hogar",
                monto_total=3000,
                valor_compartido=1500,
                fecha=datetime.date(2026, 8, 1),
                recurrencia_tipo="fija",
                cantidad=3,
                source_ref="movimiento:2",
            ))

        # Un solo viaje para todos los períodos de la serie (auditoría 21-nov-26).
        fake_store.existe_cierre_activo.assert_awaited_once_with(
            GROUP, ["ago-26", "sep-26", "oct-26"], "ARS", MARTIN)
        kwargs = fake_store.crear_recurrencia_con_gastos.await_args.kwargs
        assert kwargs["start_period"] == "oct-26"
        assert [g["periodo"] for g in kwargs["gastos"]] == ["oct-26", "nov-26", "dic-26"]

    def test_recurrencia_con_periodo_explicito_arranca_en_ese_mes(self, fake_store):
        """30-nov-26: serie de tarjeta arranca en el mes de cierre, no en el
        mes de `fecha` (mes del resumen elegido al aceptar)."""
        fake_store.crear_recurrencia_con_gastos = AsyncMock(return_value={
            "recurrence_id": "rec-1", "creado_ahora": True, "primera_expense_id": "exp-1"})

        asyncio.run(wlp.compartir_movimiento_pendiente(
            user_id=MARTIN, compartido_con=DANI, descripcion="Viaje", categoria="Hogar",
            monto_total=3000, valor_compartido=1500, fecha=datetime.date(2027, 1, 1),
            recurrencia_tipo="fija", cantidad=2, source_ref="movimiento:3", periodo="dic-26",
        ))

        kwargs = fake_store.crear_recurrencia_con_gastos.await_args.kwargs
        assert kwargs["start_period"] == "dic-26"
        assert [g["periodo"] for g in kwargs["gastos"]] == ["dic-26", "ene-27"]

    def test_recurrencia_sin_cierre_conocido_arranca_en_el_mes_de_fecha(self, fake_store):
        """Si no se encontró el cierre de la tarjeta (periodo=None), la serie
        cae al mes elegido al aceptar (`fecha`), como antes del 30-nov-26."""
        fake_store.crear_recurrencia_con_gastos = AsyncMock(return_value={
            "recurrence_id": "rec-1", "creado_ahora": True, "primera_expense_id": "exp-1"})

        asyncio.run(wlp.compartir_movimiento_pendiente(
            user_id=MARTIN, compartido_con=DANI, descripcion="Viaje", categoria="Hogar",
            monto_total=3000, valor_compartido=1500, fecha=datetime.date(2027, 1, 1),
            recurrencia_tipo="fija", cantidad=2, source_ref="movimiento:4", periodo=None,
        ))

        kwargs = fake_store.crear_recurrencia_con_gastos.await_args.kwargs
        assert kwargs["start_period"] == "ene-27"
        assert [g["periodo"] for g in kwargs["gastos"]] == ["ene-27", "feb-27"]


class TestEditarGasto:
    def _gasto_existente(self, version=1):
        return {
            "id": "exp-1", "group_id": GROUP, "version": version, "paid_by": MARTIN,
            "period": "ago-26", "currency": "ARS",
        }

    def test_conflicto_version_409(self, fake_store):
        fake_store.obtener_gasto = AsyncMock(return_value=self._gasto_existente(version=2))
        fake_store.editar_gasto = AsyncMock(side_effect=ConflictoVersion(
            expense_id="exp-1", version_esperada=1, version_actual=2))
        body = {**TestCrearGasto.BODY, "version": "1"}
        r = client.put("/api/ledger/gastos/exp-1", json=body)
        assert r.status_code == 409

    def test_no_encontrado_404(self, fake_store):
        fake_store.obtener_gasto = AsyncMock(return_value=None)
        r = client.put("/api/ledger/gastos/exp-1", json=TestCrearGasto.BODY)
        assert r.status_code == 404

    def test_ok(self, fake_store):
        fake_store.obtener_gasto = AsyncMock(return_value=self._gasto_existente())
        r = client.put("/api/ledger/gastos/exp-1", json=TestCrearGasto.BODY)
        assert r.status_code == 200
        fake_store.existe_cierre_activo.assert_awaited_once_with(GROUP, "ago-26", "ARS", MARTIN)
        fake_store.editar_gasto.assert_awaited_once()

    def test_contrato_participante_puede_modificar_aunque_no_sea_el_creador(self, fake_store):
        fake_store.obtener_gasto = AsyncMock(return_value={
            **self._gasto_existente(), "created_by": DANI, "paid_by": DANI,
        })

        r = client.put("/api/ledger/gastos/exp-1", json=TestCrearGasto.BODY)

        assert r.status_code == 200
        fake_store.editar_gasto.assert_awaited_once()

    def test_periodo_con_cierre_activo_da_409(self, fake_store):
        fake_store.obtener_gasto = AsyncMock(return_value=self._gasto_existente())
        fake_store.existe_cierre_activo = AsyncMock(return_value=True)
        r = client.put("/api/ledger/gastos/exp-1", json=TestCrearGasto.BODY)
        assert r.status_code == 409
        assert r.json()["detail"] == "Ese periodo ya esta cerrado, no se puede modificar"
        fake_store.editar_gasto.assert_not_awaited()
        fake_store.editar_gastos_futuros.assert_not_awaited()

    def test_periodo_se_cierra_justo_al_guardar_da_409(self, fake_store):
        """Bug real de concurrencia (1-sep-26, Codex): el chequeo de arriba
        (existe_cierre_activo) puede dar False y que el período se cierre
        justo antes de que este UPDATE confirme -- el store lo detecta
        atómicamente y levanta PeriodoCerradoConcurrente en vez de aplicar
        el cambio sobre un período que ya no está abierto."""
        fake_store.obtener_gasto = AsyncMock(return_value=self._gasto_existente())
        fake_store.editar_gasto = AsyncMock(side_effect=PeriodoCerradoConcurrente("exp-1"))
        r = client.put("/api/ledger/gastos/exp-1", json=TestCrearGasto.BODY)
        assert r.status_code == 409
        assert "cerró" in r.json()["detail"]

    def test_alcance_futuras_edita_serie_desde_ocurrencia(self, fake_store):
        fake_store.obtener_gasto = AsyncMock(return_value={
            **self._gasto_existente(), "recurrence_id": "rec-1", "occurrence_n": 2,
        })
        r = client.put("/api/ledger/gastos/exp-1", json={**TestCrearGasto.BODY, "alcance": "futuras"})
        assert r.status_code == 200
        assert r.json()["editados"] == 3
        fake_store.editar_gastos_futuros.assert_awaited_once()
        assert fake_store.editar_gastos_futuros.call_args.kwargs["versiones_esperadas"] == {
            "exp-1": 1, "exp-2": 1, "exp-3": 1,
        }
        assert fake_store.editar_gastos_futuros.call_args.kwargs["splits_persona"] is None
        fake_store.editar_gasto.assert_not_awaited()

    def test_hermana_futura_con_version_desactualizada_da_409(self, fake_store):
        fake_store.obtener_gasto = AsyncMock(return_value={
            **self._gasto_existente(), "recurrence_id": "rec-1", "occurrence_n": 2,
        })
        fake_store.editar_gastos_futuros = AsyncMock(side_effect=ConflictoVersion(
            expense_id="exp-2", version_esperada=1, version_actual=2,
        ))
        r = client.put(
            "/api/ledger/gastos/exp-1",
            json={**TestCrearGasto.BODY, "alcance": "futuras"},
        )
        assert r.status_code == 409
        assert fake_store.editar_gastos_futuros.call_args.kwargs["versiones_esperadas"]["exp-2"] == 1

    def test_alcance_solo_no_toca_resto_serie(self, fake_store):
        fake_store.obtener_gasto = AsyncMock(return_value={**self._gasto_existente(), "recurrence_id": "rec-1"})
        r = client.put("/api/ledger/gastos/exp-1", json={**TestCrearGasto.BODY, "alcance": "solo"})
        assert r.status_code == 200
        fake_store.editar_gasto.assert_awaited_once()
        fake_store.editar_gastos_futuros.assert_not_awaited()


class TestEliminarRestaurar:
    def test_eliminar_manda_a_papelera(self, fake_store):
        fake_store.obtener_gasto = AsyncMock(return_value={
            "id": "exp-1", "group_id": GROUP, "period": "ago-26", "currency": "ARS",
        })
        r = client.delete("/api/ledger/gastos/exp-1")
        assert r.status_code == 200
        fake_store.existe_cierre_activo.assert_awaited_once_with(GROUP, "ago-26", "ARS", MARTIN)
        fake_store.marcar_papelera_gasto.assert_awaited_once_with("exp-1", MARTIN)

    def test_eliminar_periodo_con_cierre_activo_da_409(self, fake_store):
        fake_store.obtener_gasto = AsyncMock(return_value={
            "id": "exp-1", "group_id": GROUP, "period": "ago-26", "currency": "ARS",
        })
        fake_store.existe_cierre_activo = AsyncMock(return_value=True)
        r = client.delete("/api/ledger/gastos/exp-1")
        assert r.status_code == 409
        assert r.json()["detail"] == "Ese periodo ya esta cerrado, no se puede modificar"
        fake_store.marcar_papelera_gasto.assert_not_awaited()
        fake_store.marcar_papelera_gastos_futuros.assert_not_awaited()

    def test_eliminar_periodo_se_cierra_justo_al_guardar_da_409(self, fake_store):
        fake_store.obtener_gasto = AsyncMock(return_value={
            "id": "exp-1", "group_id": GROUP, "period": "ago-26", "currency": "ARS",
        })
        fake_store.marcar_papelera_gasto = AsyncMock(side_effect=PeriodoCerradoConcurrente("exp-1"))
        r = client.delete("/api/ledger/gastos/exp-1")
        assert r.status_code == 409
        assert "cerró" in r.json()["detail"]

    def test_eliminar_futuras_archiva_desde_ocurrencia(self, fake_store):
        fake_store.obtener_gasto = AsyncMock(return_value={
            "id": "exp-1", "group_id": GROUP, "recurrence_id": "rec-1", "occurrence_n": 2,
        })
        r = client.delete("/api/ledger/gastos/exp-1?alcance=futuras")
        assert r.status_code == 200
        assert r.json()["eliminados"] == 3
        fake_store.marcar_papelera_gastos_futuros.assert_awaited_once_with("exp-1", MARTIN)
        fake_store.marcar_papelera_gasto.assert_not_awaited()

    def test_restaurar(self, fake_store):
        fake_store.obtener_gasto = AsyncMock(return_value={
            "id": "exp-1", "group_id": GROUP, "period": "ago-26", "currency": "ARS",
        })
        r = client.post("/api/ledger/gastos/exp-1/restaurar")
        assert r.status_code == 200
        fake_store.restaurar_gasto.assert_awaited_once_with("exp-1", MARTIN)

    def test_eliminar_pago_manda_el_settlement_a_su_papelera(self, fake_store):
        fake_store.obtener_settlement = AsyncMock(return_value={
            "id": "stl-1", "group_id": GROUP, "period": "ago-26", "currency": "ARS",
        })
        r = client.delete("/api/ledger/gastos/stl-1")
        assert r.status_code == 200
        fake_store.marcar_papelera_settlement.assert_awaited_once_with("stl-1", MARTIN)
        fake_store.marcar_papelera_gasto.assert_not_awaited()

    def test_restaurar_pago_recupera_el_settlement(self, fake_store):
        fake_store.obtener_settlement = AsyncMock(return_value={
            "id": "stl-1", "group_id": GROUP, "period": "ago-26", "currency": "ARS",
        })
        r = client.post("/api/ledger/gastos/stl-1/restaurar")
        assert r.status_code == 200
        fake_store.restaurar_settlement.assert_awaited_once_with("stl-1", MARTIN)
        fake_store.restaurar_gasto.assert_not_awaited()

    def test_restaurar_futuras_recupera_el_lote_completo(self, fake_store):
        """26-ago-26, pedido real de Martin: borró una cuota con
        alcance=futuras, 19 cuotas quedaron en papelera, y no había forma
        de restaurarlas juntas -- espejo de test_eliminar_futuras_archiva_
        desde_ocurrencia."""
        fake_store.obtener_gasto = AsyncMock(return_value={
            "id": "exp-1", "group_id": GROUP, "recurrence_id": "rec-1", "occurrence_n": 2,
        })
        fake_store.restaurar_gastos_futuros = AsyncMock(return_value=19)

        r = client.post("/api/ledger/gastos/exp-1/restaurar?alcance=futuras")

        assert r.status_code == 200
        assert r.json()["restaurados"] == 19
        fake_store.restaurar_gastos_futuros.assert_awaited_once_with("exp-1", MARTIN)
        fake_store.restaurar_gasto.assert_not_awaited()

    def test_restaurar_futuras_sin_recurrencia_restaura_solo_esa(self, fake_store):
        fake_store.obtener_gasto = AsyncMock(return_value={"id": "exp-1", "group_id": GROUP})

        r = client.post("/api/ledger/gastos/exp-1/restaurar?alcance=futuras")

        assert r.status_code == 200
        fake_store.restaurar_gasto.assert_awaited_once_with("exp-1", MARTIN)
        fake_store.restaurar_gastos_futuros.assert_not_awaited()

    def test_restaurar_pago_no_admite_alcance_futuras_422(self, fake_store):
        fake_store.obtener_gasto = AsyncMock(return_value=None)
        fake_store.obtener_settlement = AsyncMock(return_value={"id": "stl-1", "group_id": GROUP})

        r = client.post("/api/ledger/gastos/stl-1/restaurar?alcance=futuras")

        assert r.status_code == 422
        fake_store.restaurar_settlement.assert_not_awaited()

    def test_restaurar_alcance_invalido_422(self, fake_store):
        fake_store.obtener_gasto = AsyncMock(return_value={"id": "exp-1", "group_id": GROUP})
        r = client.post("/api/ledger/gastos/exp-1/restaurar?alcance=otro")
        assert r.status_code == 422

    def test_restaurar_periodo_con_cierre_activo_da_409(self, fake_store):
        fake_store.obtener_gasto = AsyncMock(return_value={
            "id": "exp-1", "group_id": GROUP, "period": "ago-26", "currency": "ARS",
        })
        fake_store.existe_cierre_activo = AsyncMock(return_value=True)
        r = client.post("/api/ledger/gastos/exp-1/restaurar")
        assert r.status_code == 409
        fake_store.restaurar_gasto.assert_not_awaited()

    def test_de_otro_grupo_404(self, fake_store):
        fake_store.obtener_gasto = AsyncMock(return_value={"id": "exp-1", "group_id": "otro-grupo"})
        r = client.delete("/api/ledger/gastos/exp-1")
        assert r.status_code == 404

    def test_contrato_no_participante_no_edita_ni_restaura(self, fake_store):
        # RLS hace que una persona ajena al grupo no pueda obtener la fila.
        fake_store.obtener_gasto = AsyncMock(return_value=None)
        fake_store.obtener_settlement = AsyncMock(return_value=None)

        editar = client.put("/api/ledger/gastos/exp-ajeno", json=TestCrearGasto.BODY)
        restaurar = client.post("/api/ledger/gastos/exp-ajeno/restaurar")

        assert editar.status_code == 404
        assert restaurar.status_code == 404
        fake_store.editar_gasto.assert_not_awaited()
        fake_store.restaurar_gasto.assert_not_awaited()

    @pytest.mark.parametrize("operacion", ["editar", "eliminar", "restaurar"])
    def test_saldo_inicial_esta_protegido_en_todas_las_mutaciones(self, fake_store, operacion):
        fake_store.obtener_gasto = AsyncMock(return_value={
            "id": "saldo-1", "group_id": GROUP, "version": 1,
            "period": "ago-26", "currency": "ARS", "origen": "saldo_inicial",
        })

        if operacion == "editar":
            r = client.put("/api/ledger/gastos/saldo-1", json=TestCrearGasto.BODY)
        elif operacion == "eliminar":
            r = client.delete("/api/ledger/gastos/saldo-1")
        else:
            r = client.post("/api/ledger/gastos/saldo-1/restaurar")

        assert r.status_code == 422
        assert r.json()["detail"] == "El saldo inicial esta protegido."
        fake_store.editar_gasto.assert_not_awaited()
        fake_store.editar_gastos_futuros.assert_not_awaited()
        fake_store.marcar_papelera_gasto.assert_not_awaited()
        fake_store.marcar_papelera_gastos_futuros.assert_not_awaited()
        fake_store.restaurar_gasto.assert_not_awaited()

    @pytest.mark.parametrize("operacion", ["editar", "eliminar", "restaurar"])
    def test_saldo_favor_de_cierre_esta_protegido(self, fake_store, operacion):
        # Auditoría 15-nov-26: el carry de un cierre se podía borrar/editar
        # porque el mes siguiente sigue abierto.
        fake_store.obtener_gasto = AsyncMock(return_value={
            "id": "carry-1", "group_id": GROUP, "version": 1,
            "period": "sep-26", "currency": "ARS", "origen": "saldo_favor",
        })

        if operacion == "editar":
            r = client.put("/api/ledger/gastos/carry-1", json=TestCrearGasto.BODY)
        elif operacion == "eliminar":
            r = client.delete("/api/ledger/gastos/carry-1")
        else:
            r = client.post("/api/ledger/gastos/carry-1/restaurar")

        assert r.status_code == 422
        assert "reabri el cierre" in r.json()["detail"]
        fake_store.editar_gasto.assert_not_awaited()
        fake_store.editar_gastos_futuros.assert_not_awaited()
        fake_store.marcar_papelera_gasto.assert_not_awaited()
        fake_store.marcar_papelera_gastos_futuros.assert_not_awaited()
        fake_store.restaurar_gasto.assert_not_awaited()

    def test_contrato_saldo_inicial_esta_protegido(self, fake_store):
        fake_store.obtener_gasto = AsyncMock(return_value={
            "id": "saldo-1", "group_id": GROUP, "version": 1,
            "period": "ago-26", "currency": "ARS", "origen": "saldo_inicial",
        })

        r = client.delete("/api/ledger/gastos/saldo-1")

        assert r.status_code == 422
        assert "saldo inicial" in r.json()["detail"].lower()
        fake_store.marcar_papelera_gasto.assert_not_awaited()


class TestLiquidar:
    BODY = {
        "de": DANI, "a": MARTIN, "monto": 300, "moneda": "ARS",
        "fecha": "2026-08-18", "idempotency_key": "pago-test-1",
    }

    def test_ok_dentro_de_lo_debido(self, fake_store):
        fake_store.listar_movimientos = AsyncMock(return_value=[{
            "id": "exp-1", "fecha_serial": 1000, "descripcion": "Super", "categoria": "Hogar",
            "moneda": "ARS", "monto": 1000.0, "pagado_por": MARTIN, "participantes": [MARTIN, DANI],
            "modo": "igual", "splits": {}, "es_pago": False, "estado": "activo", "periodo": "ago-26",
        }])
        r = client.post("/api/ledger/liquidar", json=self.BODY)
        assert r.status_code == 200
        fake_store.crear_settlements.assert_awaited_once()
        kwargs = fake_store.crear_settlements.call_args.kwargs
        assert kwargs["paid_by_user_id"] == DANI
        assert kwargs["paid_to_user_id"] == MARTIN
        assert kwargs["partes"] == [{"periodo": "ago-26", "monto": 300.0}]
        assert kwargs["idempotency_key"] == "pago-test-1"

    def test_lock_timeout_da_503(self, fake_store):
        fake_store.listar_movimientos = AsyncMock(return_value=[{
            "id": "exp-1", "fecha_serial": 1000, "descripcion": "Super", "categoria": "Hogar",
            "moneda": "ARS", "monto": 1000.0, "pagado_por": MARTIN,
            "participantes": [MARTIN, DANI], "modo": "igual", "splits": {},
            "es_pago": False, "estado": "activo", "periodo": "ago-26",
        }])
        fake_store.crear_settlements = AsyncMock(side_effect=BloqueoGrupoTimeout(GROUP))
        r = client.post("/api/ledger/liquidar", json=self.BODY)
        assert r.status_code == 503

    def test_reintento_devuelve_el_pago_original_sin_recalcular(self, fake_store):
        fake_store.obtener_pago_idempotente = AsyncMock(return_value=[
            {"id": "stl-original", "periodo": "jul-26", "monto": 300.0},
        ])
        r = client.post("/api/ledger/liquidar", json=self.BODY)
        assert r.status_code == 200
        assert r.json()["pagos"][0]["id"] == "stl-original"
        fake_store.listar_movimientos.assert_not_awaited()
        fake_store.crear_settlements.assert_not_awaited()

    def test_multiparte_persiste_cada_periodo_en_una_sola_llamada(self, fake_store):
        base = {
            "fecha_serial": 1000, "descripcion": "Gasto", "categoria": "Hogar",
            "moneda": "ARS", "monto": 400.0, "pagado_por": MARTIN,
            "participantes": [MARTIN, DANI], "modo": "igual", "splits": {},
            "es_pago": False, "estado": "activo",
        }
        fake_store.listar_movimientos = AsyncMock(return_value=[
            {**base, "id": "exp-jul", "periodo": "jul-26"},
            {**base, "id": "exp-ago", "periodo": "ago-26"},
        ])
        fake_store.crear_settlements = AsyncMock(return_value=[
            {"id": "stl-jul", "periodo": "jul-26", "monto": 200.0},
            {"id": "stl-ago", "periodo": "ago-26", "monto": 100.0},
        ])
        r = client.post("/api/ledger/liquidar", json=self.BODY)
        assert r.status_code == 200
        assert fake_store.crear_settlements.call_args.kwargs["partes"] == [
            {"periodo": "jul-26", "monto": 200.0},
            {"periodo": "ago-26", "monto": 100.0},
        ]

    def test_reutilizar_clave_para_otro_pago_da_409(self, fake_store):
        fake_store.obtener_pago_idempotente = AsyncMock(side_effect=ConflictoIdempotencia())
        r = client.post("/api/ledger/liquidar", json=self.BODY)
        assert r.status_code == 409
        fake_store.crear_settlements.assert_not_awaited()

    def test_sin_clave_idempotente_da_422(self, fake_store):
        body = {k: v for k, v in self.BODY.items() if k != "idempotency_key"}
        r = client.post("/api/ledger/liquidar", json=body)
        assert r.status_code == 422
        fake_store.crear_settlements.assert_not_awaited()

    def test_supera_saldo_sin_confirmar_409(self, fake_store):
        fake_store.listar_movimientos = AsyncMock(return_value=[])  # sin deuda pendiente
        r = client.post("/api/ledger/liquidar", json=self.BODY)
        assert r.status_code == 409
        assert r.json()["detail"]["codigo"] == "pago_supera_saldo"

    def test_excedente_en_periodo_ya_cerrado_da_409(self, fake_store):
        """Hallazgo real, auditoría 18-sep: el remanente de un pago que
        supera la deuda conocida cae en periodo_actual() (repartir_por_
        periodo con periodo=None) sin pasar por el filtro "not cerrado" de
        periodos_abiertos -- si ese periodo ya está cerrado para esta
        contraparte/moneda, el settlement se colaba igual, sin chequeo."""
        fake_store.listar_movimientos = AsyncMock(return_value=[])  # sin deuda pendiente
        fake_store.existe_cierre_activo = AsyncMock(return_value=True)
        r = client.post("/api/ledger/liquidar", json={**self.BODY, "confirmar_excedente": True})
        assert r.status_code == 409
        assert "cerrado" in r.json()["detail"].lower()
        fake_store.crear_settlements.assert_not_awaited()

    def test_persona_igual_422(self, fake_store):
        r = client.post("/api/ledger/liquidar", json={**self.BODY, "a": DANI})
        assert r.status_code == 422

    def test_periodo_se_cierra_durante_la_transaccion_da_409(self, fake_store):
        """El chequeo previo (existe_cierre_activo) puede dar False y que el
        período se cierre justo antes de que crear_settlements confirme --
        mismo espíritu que TestCierresAtomicos.test_periodo_siguiente_ya_
        cerrado_da_409, acá para el chequeo atómico dentro de crear_settlements."""
        fake_store.listar_movimientos = AsyncMock(return_value=[{
            "id": "exp-1", "fecha_serial": 1000, "descripcion": "Super", "categoria": "Hogar",
            "moneda": "ARS", "monto": 1000.0, "pagado_por": MARTIN, "participantes": [MARTIN, DANI],
            "modo": "igual", "splits": {}, "es_pago": False, "estado": "activo", "periodo": "ago-26",
        }])
        fake_store.crear_settlements = AsyncMock(side_effect=PeriodoCerradoConcurrente("stl-1"))
        r = client.post("/api/ledger/liquidar", json=self.BODY)
        assert r.status_code == 409


class TestCierresAtomicos:
    GASTO = {
        "id": "exp-1", "fecha_serial": 739464, "descripcion": "Super", "categoria": "Hogar",
        "moneda": "ARS", "monto": 1000.0, "pagado_por": MARTIN,
        "participantes": [MARTIN, DANI], "modo": "igual", "splits": {},
        "es_pago": False, "estado": "activo", "periodo": "ago-26",
    }
    BODY = {"persona": DANI, "periodo": "ago-26", "moneda": "ARS"}

    def test_cierre_y_carry_se_envian_en_una_operacion(self, fake_store):
        r = client.post("/api/ledger/cierres", json=self.BODY)
        assert r.status_code == 200
        kwargs = fake_store.crear_cierre_con_carry.call_args.kwargs
        assert kwargs == {
            "group_id": GROUP, "user_id": MARTIN, "currency": "ARS",
            "counterpart_user_id": DANI, "period": "ago-26",
        }
        assert r.json()["saldo_a_favor"] == 500.0
        fake_store.listar_movimientos.assert_not_awaited()
        fake_store.crear_gasto.assert_not_awaited()
        fake_store.crear_cierre.assert_not_awaited()

    def test_segundo_cierre_activo_da_409(self, fake_store):
        fake_store.listar_movimientos = AsyncMock(return_value=[self.GASTO])
        fake_store.crear_cierre_con_carry = AsyncMock(side_effect=CierreActivoExistente())
        r = client.post("/api/ledger/cierres", json=self.BODY)
        assert r.status_code == 409

    def test_lock_timeout_al_cerrar_da_503(self, fake_store):
        fake_store.crear_cierre_con_carry = AsyncMock(side_effect=BloqueoGrupoTimeout(GROUP))
        r = client.post("/api/ledger/cierres", json=self.BODY)
        assert r.status_code == 503

    def test_periodo_siguiente_ya_cerrado_da_409(self, fake_store):
        # Cerrar ago-26 con saldo a favor arma un carry en sep-26 (ver
        # test_cierre_y_carry_se_envian_en_una_operacion) -- si sep-26 ya
        # tiene su propio cierre activo, insertar el carry ahí lo dejaría
        # con un net_amount que no refleja la plata trasladada, sin aviso
        # (hallazgo de auditoría, 17-sep-26).
        fake_store.listar_movimientos = AsyncMock(return_value=[self.GASTO])
        fake_store.crear_cierre_con_carry = AsyncMock(side_effect=CierrePeriodoSiguienteCerrado())
        r = client.post("/api/ledger/cierres", json=self.BODY)
        assert r.status_code == 409
        assert "sep-26" in r.json()["detail"]

    def test_reversion_delega_cierre_y_papelera_juntos(self, fake_store):
        fake_store.listar_cierres = AsyncMock(return_value=[{
            "id": "clo-1", "counterpart_user_id": DANI, "period": "ago-26",
            "currency": "ARS", "reverted_at": None,
        }])
        fake_store.revertir_cierre = AsyncMock(return_value="carry-1")
        r = client.post("/api/ledger/cierres/revertir", json=self.BODY)
        assert r.status_code == 200
        assert r.json()["carry_eliminado"] is True
        fake_store.revertir_cierre.assert_awaited_once_with("clo-1", MARTIN, GROUP)
        fake_store.marcar_papelera_gasto.assert_not_awaited()

    def test_reabre_un_cierre_que_hizo_la_contraparte(self, fake_store):
        """Hallazgo 9-oct-26: Hoy reabre el período sin importar quién cerró;
        si cerró Dani, Martin es el counterpart_user_id del cierre."""
        fake_store.listar_cierres = AsyncMock(return_value=[{
            "id": "clo-1", "counterpart_user_id": MARTIN, "closed_by": DANI,
            "period": "ago-26", "currency": "ARS", "reverted_at": None,
        }])
        fake_store.revertir_cierre = AsyncMock(return_value=None)

        r = client.post("/api/ledger/cierres/revertir", json=self.BODY)

        assert r.status_code == 200
        fake_store.revertir_cierre.assert_awaited_once_with("clo-1", MARTIN, GROUP)

    def test_lock_timeout_al_revertir_da_503(self, fake_store):
        fake_store.listar_cierres = AsyncMock(return_value=[{
            "id": "clo-1", "counterpart_user_id": DANI, "period": "ago-26",
            "currency": "ARS", "reverted_at": None,
        }])
        fake_store.revertir_cierre = AsyncMock(side_effect=BloqueoGrupoTimeout(GROUP))
        r = client.post("/api/ledger/cierres/revertir", json=self.BODY)
        assert r.status_code == 503

    def test_revertir_cierre_sin_saldo_favor_no_encuentra_carry_pero_igual_revierte(self, fake_store):
        fake_store.listar_cierres = AsyncMock(return_value=[{
            "id": "clo-1", "counterpart_user_id": DANI, "period": "ago-26",
            "currency": "ARS", "reverted_at": None,
        }])
        fake_store.revertir_cierre = AsyncMock(return_value=None)

        r = client.post("/api/ledger/cierres/revertir", json=self.BODY)

        assert r.status_code == 200
        assert r.json()["carry_eliminado"] is False
        fake_store.revertir_cierre.assert_awaited_once_with("clo-1", MARTIN, GROUP)

    def test_revertir_con_periodo_siguiente_cerrado_da_409(self, fake_store):
        # Auditoría 8-nov-26: simétrico a test_periodo_siguiente_ya_cerrado_da_409.
        fake_store.listar_cierres = AsyncMock(return_value=[{
            "id": "clo-1", "counterpart_user_id": DANI, "period": "ago-26",
            "currency": "ARS", "reverted_at": None,
        }])
        fake_store.revertir_cierre = AsyncMock(side_effect=CierrePeriodoSiguienteCerrado())

        r = client.post("/api/ledger/cierres/revertir", json=self.BODY)

        assert r.status_code == 409
        assert "sep-26" in r.json()["detail"]

    def test_revertir_cierre_inexistente_404(self, fake_store):
        fake_store.listar_cierres = AsyncMock(return_value=[])

        r = client.post("/api/ledger/cierres/revertir", json=self.BODY)

        assert r.status_code == 404
        fake_store.revertir_cierre.assert_not_awaited()

    def test_revertir_cierre_ya_revertido_409(self, fake_store):
        fake_store.listar_cierres = AsyncMock(return_value=[{
            "id": "clo-1", "counterpart_user_id": DANI, "period": "ago-26",
            "currency": "ARS",
            "reverted_at": datetime.datetime(2026, 8, 2, tzinfo=datetime.timezone.utc),
        }])

        r = client.post("/api/ledger/cierres/revertir", json=self.BODY)

        assert r.status_code == 409
        fake_store.revertir_cierre.assert_not_awaited()


class TestCrearRecurrencia:
    BODY = {
        "descripcion": "Heladera", "mes_inicio": "ago-26", "tipo": "fija", "cantidad": 3,
        "monto": 3000, "monto_tipo": "total", "moneda": "ARS", "categoria": "Hogar",
        "pagado_por": MARTIN, "participantes": [MARTIN, DANI], "modo": "igual", "splits": {},
    }

    def test_envia_serie_completa_a_operacion_atomica(self, fake_store):
        r = client.post("/api/ledger/recurrencias", json=self.BODY)
        assert r.status_code == 200
        assert r.json()["ocurrencias_creadas"] == 3
        kwargs = fake_store.crear_recurrencia_con_gastos.call_args.kwargs
        assert len(kwargs["gastos"]) == 3
        assert [g["occurrence_n"] for g in kwargs["gastos"]] == [1, 2, 3]
        assert kwargs["amount"] == 3000
        assert kwargs["amount_type"] == "total"
        assert kwargs["start_period"] == "ago-26"
        fake_store.crear_recurrencia.assert_not_awaited()
        fake_store.crear_gasto.assert_not_awaited()

    def test_lock_timeout_da_503(self, fake_store):
        fake_store.crear_recurrencia_con_gastos = AsyncMock(
            side_effect=BloqueoGrupoTimeout(GROUP))
        r = client.post("/api/ledger/recurrencias", json=self.BODY)
        assert r.status_code == 503

    def test_rechaza_modalidad_de_monto_desconocida(self, fake_store):
        r = client.post(
            "/api/ledger/recurrencias", json={**self.BODY, "monto_tipo": "mensual"},
        )
        assert r.status_code == 422
        fake_store.crear_recurrencia_con_gastos.assert_not_awaited()

    def test_crear_recurrencia_categoria_no_reconocida_da_422(self, fake_store, monkeypatch):
        monkeypatch.setattr(wlp, "_categorias_validas", AsyncMock(return_value=["Hogar"]))

        r = client.post(
            "/api/ledger/recurrencias",
            json={**self.BODY, "categoria": "General"},
        )

        assert r.status_code == 422
        assert "no reconocida" in r.json()["detail"]
        fake_store.crear_recurrencia_con_gastos.assert_not_awaited()

    def test_crear_recurrencia_fija_rechaza_cuota_mas_alla_del_total_declarado(self, fake_store):
        r = client.post("/api/ledger/recurrencias", json={
            **self.BODY, "numero_inicial": 2, "numero_total": 3,
        })

        assert r.status_code == 422
        assert "cuota 4" in r.json()["detail"].lower()
        fake_store.crear_recurrencia_con_gastos.assert_not_awaited()

    def test_crear_recurrencia_fija_acepta_cuota_inicial_incluida_en_el_total(self, fake_store):
        r = client.post("/api/ledger/recurrencias", json={
            **self.BODY, "numero_inicial": 1, "numero_total": 3,
        })

        assert r.status_code == 200
        assert r.json()["ocurrencias_creadas"] == 3
        gastos = fake_store.crear_recurrencia_con_gastos.call_args.kwargs["gastos"]
        assert [g["occurrence_n"] for g in gastos] == [1, 2, 3]
        assert [g["occurrences_total"] for g in gastos] == [3, 3, 3]

    # Hallazgo real (auditoría Bugs 15-oct-26): "Montos exactos" + "Total de
    # la compra" (monto_tipo="total") con cantidad > 1 siempre daba 422 --
    # los splits entrados suman al TOTAL, pero cada ocurrencia se valida
    # contra su monto por-cuota (importes_cuotas lo divide). Ver
    # finance.split_ledger.escalar_splits_exacto.
    def test_crear_recurrencia_modo_exacto_con_monto_total_reescala_splits_por_cuota(self, fake_store):
        r = client.post("/api/ledger/recurrencias", json={
            **self.BODY, "modo": "exacto", "splits": {MARTIN: 2000, DANI: 1000},
        })

        assert r.status_code == 200
        gastos = fake_store.crear_recurrencia_con_gastos.call_args.kwargs["gastos"]
        assert [g["monto"] for g in gastos] == [1000, 1000, 1000]
        for g in gastos:
            splits = g["splits_por_user_id"]
            assert round(splits[MARTIN]["amount"] + splits[DANI]["amount"], 2) == 1000
            # Misma proporción 2/3-1/3 del total, ahora sobre el monto de la cuota.
            assert splits[MARTIN]["amount"] == 666.67
            assert splits[DANI]["amount"] == 333.33
        # La definición de la serie (shared_recurrences.splits) conserva el
        # "recipe" tal como lo ingresó el usuario, contra el total -- no se
        # reescala, solo cada ocurrencia persistida en shared_expenses.
        assert fake_store.crear_recurrencia_con_gastos.call_args.kwargs["splits_persona"] == {
            MARTIN: 2000, DANI: 1000,
        }

    def test_get_devuelve_monto_modalidad_y_mes_reales(self, fake_store):
        fake_store.listar_recurrencias = AsyncMock(return_value=[{
            "id": "rec-1", "description": "Expensas", "recurrence_type": "mensual",
            "start_period": "ago-26", "amount": 306000, "amount_type": "cuota",
            "currency": "ARS", "category": "Hogar", "paid_by": MARTIN,
            "participant_ids": [MARTIN, DANI], "total_occurrences": None,
        }])
        r = client.get("/api/ledger/recurrencias")
        assert r.status_code == 200
        serie = r.json()["recurrencias"][0]
        assert serie["monto"] == 306000
        assert serie["monto_tipo"] == "cuota"
        assert serie["mes_inicio"] == "ago-26"


class TestAgregarIntegrante:
    @pytest.fixture(autouse=True)
    def _actor_admin(self, monkeypatch):
        # Antes es_admin() devolvía True sin auth por base (falla abierta,
        # corregido 19-nov-26): estos tests prueban el camino del admin.
        monkeypatch.setattr(wlp, "es_admin", AsyncMock(return_value=True))

    def test_crea_persona_y_grupo_bilateral(self, fake_store):
        r = client.post("/api/ledger/integrantes", json={
            "nombre": " Bea ", "expected_email": "bea@example.com",
        })

        assert r.status_code == 200
        assert r.json() == {
            "ok": True, "user_id": BEA, "full_name": "Bea", "first_name": "Bea",
            "nombre": "Bea", "id": BEA, "group_id": GROUP_BEA,
        }
        fake_store.crear_persona_bilateral.assert_awaited_once_with(
            MARTIN, "Bea", "bea@example.com",
        )

    def test_nombre_vacio_se_rechaza(self, fake_store):
        r = client.post("/api/ledger/integrantes", json={"nombre": "   "})

        assert r.status_code == 422
        fake_store.crear_persona_bilateral.assert_not_awaited()

    def test_email_ya_usado_por_otra_persona_da_409(self, fake_store):
        """Auditoria de Codex (20-ago-26, migracion 0020): expected_email no
        puede pisar el mail de un usuario real ni de otro placeholder."""
        fake_store.crear_persona_bilateral = AsyncMock(side_effect=EmailIntegranteEnUso())
        r = client.post("/api/ledger/integrantes", json={
            "nombre": "Otra", "expected_email": "daniela@example.com",
        })

        assert r.status_code == 409

    def test_no_admin_no_puede_reservar_expected_email(self, fake_store, monkeypatch):
        """Gap de seguridad real (auditoria de Codex, 21-ago-26): sin este
        gate, cualquier usuario activo podía reservar el mail de una
        víctima TODAVÍA NO registrada -- 0020 sólo bloquea mails ya
        registrados."""
        monkeypatch.setattr(wlp, "es_admin", AsyncMock(return_value=False))
        r = client.post("/api/ledger/integrantes", json={
            "nombre": "Bea", "expected_email": "bea@example.com",
        })

        assert r.status_code == 403
        fake_store.crear_persona_bilateral.assert_not_awaited()

    def test_no_admin_puede_agregar_integrante_sin_expected_email(self, fake_store, monkeypatch):
        """El gate sólo restringe expected_email -- agregar un placeholder
        sin mail sigue disponible para cualquier usuario, comportamiento
        de siempre."""
        monkeypatch.setattr(wlp, "es_admin", AsyncMock(return_value=False))
        r = client.post("/api/ledger/integrantes", json={"nombre": "Bea"})

        assert r.status_code == 200
        fake_store.crear_persona_bilateral.assert_awaited_once_with(MARTIN, "Bea", None)


class TestArchivarReactivarIntegrante:
    def test_archivar_a_uno_mismo_409(self, fake_store):
        r = client.post(f"/api/ledger/integrantes/{MARTIN}/archivar")
        assert r.status_code == 409

    def test_archivar_inexistente_404(self, fake_store):
        r = client.post("/api/ledger/integrantes/NoExiste/archivar")
        assert r.status_code == 404

    def test_archivar_con_saldo_pendiente_409(self, fake_store):
        fake_store.listar_movimientos = AsyncMock(return_value=[{
            "id": "exp-1", "fecha_serial": 1000, "descripcion": "Super", "categoria": "Hogar",
            "moneda": "ARS", "monto": 1000.0, "pagado_por": MARTIN, "participantes": [MARTIN, DANI],
            "modo": "igual", "splits": {}, "es_pago": False, "estado": "activo", "periodo": "ago-26",
        }])
        r = client.post(f"/api/ledger/integrantes/{DANI}/archivar")
        assert r.status_code == 409

    def test_archivar_ok(self, fake_store):
        r = client.post(f"/api/ledger/integrantes/{DANI}/archivar")
        assert r.status_code == 200
        fake_store.archivar_integrante.assert_awaited_once_with(GROUP, DANI, MARTIN)

    def test_reactivar_ok(self, fake_store):
        r = client.post(f"/api/ledger/integrantes/{DANI}/reactivar")
        assert r.status_code == 200
        fake_store.reactivar_integrante.assert_awaited_once_with(GROUP, DANI, MARTIN)

    def test_reactivar_inexistente_404(self, fake_store):
        r = client.post("/api/ledger/integrantes/NoExiste/reactivar")
        assert r.status_code == 404


class TestAsignarEmailIntegrante:
    """PATCH /api/ledger/integrantes/{nombre}/email (26-ago-26, pedido real
    de Martin): completar/cambiar el expected_email de un integrante creado
    solo con nombre -- 0019 lo declaraba opcional "se puede completar
    después" pero nunca existió un endpoint para hacerlo."""

    @pytest.fixture(autouse=True)
    def _actor_admin(self, monkeypatch):
        # Antes es_admin() devolvía True sin auth por base (falla abierta,
        # corregido 19-nov-26): estos tests prueban el camino del admin.
        monkeypatch.setattr(wlp, "es_admin", AsyncMock(return_value=True))


    def test_no_admin_403(self, fake_store, monkeypatch):
        monkeypatch.setattr(wlp, "es_admin", AsyncMock(return_value=False))
        r = client.patch(f"/api/ledger/integrantes/{DANI}/email", json={"expected_email": "dani@x.com"})

        assert r.status_code == 403
        fake_store.asignar_email_integrante.assert_not_awaited()

    def test_a_uno_mismo_409(self, fake_store):
        r = client.patch(f"/api/ledger/integrantes/{MARTIN}/email", json={"expected_email": "martin@x.com"})
        assert r.status_code == 409

    def test_inexistente_404(self, fake_store):
        r = client.patch("/api/ledger/integrantes/NoExiste/email", json={"expected_email": "x@x.com"})
        assert r.status_code == 404

    def test_ok(self, fake_store):
        r = client.patch(f"/api/ledger/integrantes/{DANI}/email", json={"expected_email": "dani@x.com"})

        assert r.status_code == 200
        fake_store.asignar_email_integrante.assert_awaited_once_with(MARTIN, DANI, "dani@x.com", False)

    def test_limpiar_mail_con_none(self, fake_store):
        r = client.patch(f"/api/ledger/integrantes/{DANI}/email", json={"expected_email": None})

        assert r.status_code == 200
        fake_store.asignar_email_integrante.assert_awaited_once_with(MARTIN, DANI, None, False)

    def test_email_ya_usado_409(self, fake_store):
        fake_store.asignar_email_integrante = AsyncMock(side_effect=EmailIntegranteEnUso())
        r = client.patch(f"/api/ledger/integrantes/{DANI}/email", json={"expected_email": "usado@x.com"})
        assert r.status_code == 409

    def test_cuenta_real_requiere_confirmacion_y_devuelve_nombre(self, fake_store):
        fake_store.asignar_email_integrante.return_value = {
            "resultado": "confirmation_required", "real_user_id": BEA,
            "real_display_name": "Bea Perez", "connection_request_id": None,
        }
        r = client.patch(f"/api/ledger/integrantes/{DANI}/email", json={"expected_email": "bea@x.com"})

        assert r.status_code == 200
        assert r.json()["confirmation_required"] is True
        assert r.json()["real_name"] == "Bea Perez"

    def test_confirmar_crea_pedido_pendiente(self, fake_store):
        fake_store.asignar_email_integrante.return_value = {
            "resultado": "request_pending", "real_user_id": BEA,
            "real_display_name": "Bea Perez", "connection_request_id": "req-1",
        }
        r = client.patch(
            f"/api/ledger/integrantes/{DANI}/email",
            json={"expected_email": "bea@x.com", "confirmar_conexion": True},
        )

        assert r.status_code == 200
        assert r.json()["request_pending"] is True
        fake_store.asignar_email_integrante.assert_awaited_once_with(MARTIN, DANI, "bea@x.com", True)


class TestConexiones:
    def test_lista_pedidos_recibidos_y_enviados(self, fake_store):
        fake_store.listar_conexiones.return_value = [{"id": "req-1", "rol": "recibido"}]

        r = client.get("/api/ledger/conexiones")

        assert r.status_code == 200
        assert r.json() == {"conexiones": [{"id": "req-1", "rol": "recibido"}]}
        fake_store.listar_conexiones.assert_awaited_once_with(MARTIN)

    def test_aceptar_solo_delega_en_fusion_atomica(self, fake_store):
        r = client.post("/api/ledger/conexiones/req-1/aceptar")

        assert r.status_code == 200
        assert r.json()["status"] == "accepted"
        fake_store.aceptar_conexion.assert_awaited_once_with("req-1", MARTIN)

    def test_aceptar_colision_devuelve_error_legible(self, fake_store):
        fake_store.aceptar_conexion.side_effect = ConexionIntegranteError("colision de membresia")

        r = client.post("/api/ledger/conexiones/req-1/aceptar")

        assert r.status_code == 409
        assert "colision de membresia" in r.json()["detail"]
        assert "administrador" in r.json()["detail"]

    def test_rechazar(self, fake_store):
        r = client.post("/api/ledger/conexiones/req-1/rechazar")

        assert r.status_code == 200
        assert r.json()["status"] == "declined"
        fake_store.rechazar_conexion.assert_awaited_once_with("req-1", MARTIN)


class TestActividad:
    def test_persona_igual_422(self, fake_store):
        r = client.get(f"/api/ledger/actividad?persona={MARTIN}")
        assert r.status_code == 422

    def test_filtra_movimientos_ajenos_a_la_contraparte(self, fake_store):
        # gasto entre Martin y Daniela (visible) + uno que no involucra a
        # Daniela (no debería aparecer si se pide actividad con ella).
        fake_store.listar_movimientos = AsyncMock(return_value=[
            {"id": "exp-1", "descripcion": "Super", "monto": 1000.0, "moneda": "ARS",
             "pagado_por": MARTIN, "participantes": [MARTIN, DANI], "es_pago": False,
             "estado": "activo", "creado_en": "2026-08-18T10:00:00+00:00"},
            {"id": "exp-2", "descripcion": "Otro", "monto": 500.0, "moneda": "ARS",
             "pagado_por": MARTIN, "participantes": [MARTIN], "es_pago": False,
             "estado": "activo", "creado_en": "2026-08-17T10:00:00+00:00"},
        ])
        r = client.get(f"/api/ledger/actividad?persona={DANI}")
        assert r.status_code == 200
        actividad = r.json()["actividad"]
        assert len(actividad) == 1
        assert actividad[0]["revert"] == {"tipo": "papelera", "id": "exp-1"}
        assert actividad[0]["revertible"] is True

    def test_incluye_cierres_de_la_contraparte(self, fake_store):
        fake_store.listar_cierres = AsyncMock(return_value=[{
            "counterpart_user_id": DANI, "closed_by": MARTIN, "period": "jul-26",
            "currency": "ARS", "net_amount": 200.0, "reverted_at": None,
            "closed_at": datetime.datetime(2026, 8, 1, tzinfo=datetime.timezone.utc),
        }])
        r = client.get(f"/api/ledger/actividad?persona={DANI}")
        assert r.status_code == 200
        actividad = r.json()["actividad"]
        assert actividad[0]["tipo"] == "cierre"
        assert actividad[0]["revertible"] is True

    def test_pago_revertible_apunta_al_camino_que_resuelve_settlements(self, fake_store):
        fake_store.listar_movimientos = AsyncMock(return_value=[{
            "id": "stl-1", "descripcion": "Pago", "monto": 300.0, "moneda": "ARS",
            "pagado_por": DANI, "participantes": [MARTIN], "es_pago": True,
            "estado": "activo", "creado_en": "2026-08-18T10:00:00+00:00",
        }])
        r = client.get(f"/api/ledger/actividad?persona={DANI}")
        assert r.status_code == 200
        assert r.json()["actividad"][0]["revert"] == {"tipo": "papelera", "id": "stl-1"}

    def test_cierre_revertido_no_es_revertible(self, fake_store):
        fake_store.listar_cierres = AsyncMock(return_value=[{
            "counterpart_user_id": DANI, "closed_by": MARTIN, "period": "jul-26",
            "currency": "ARS", "net_amount": 200.0,
            "closed_at": datetime.datetime(2026, 8, 1, tzinfo=datetime.timezone.utc),
            "reverted_at": datetime.datetime(2026, 8, 2, tzinfo=datetime.timezone.utc),
        }])
        r = client.get(f"/api/ledger/actividad?persona={DANI}")
        assert r.status_code == 200
        actividad = r.json()["actividad"]
        assert actividad[0]["tipo"] == "cierre_revertido"
        assert actividad[0]["revertible"] is False

    def test_actividad_alta_ya_en_papelera_no_es_revertible(self, fake_store):
        fake_store.listar_movimientos = AsyncMock(return_value=[{
            "id": "exp-1", "descripcion": "Super", "monto": 1000.0, "moneda": "ARS",
            "pagado_por": MARTIN, "participantes": [MARTIN, DANI],
            "es_pago": False, "estado": "papelera",
            "creado_en": "2026-08-18T10:00:00+00:00",
        }])

        r = client.get(f"/api/ledger/actividad?persona={DANI}")

        assert r.status_code == 200
        item = r.json()["actividad"][0]
        assert item["tipo"] == "gasto"
        assert item["revertible"] is False
        assert item["revert"] == {"tipo": "papelera", "id": "exp-1"}

    def test_actividad_incluye_cierre_revertible_con_monto_trasladado(self, fake_store):
        fake_store.listar_cierres = AsyncMock(return_value=[{
            "id": "clo-1", "counterpart_user_id": DANI, "closed_by": MARTIN,
            "period": "ago-26", "currency": "ARS", "net_amount": 38600.0,
            "reverted_at": None,
            "closed_at": datetime.datetime(2026, 9, 1, tzinfo=datetime.timezone.utc),
        }])

        r = client.get(f"/api/ledger/actividad?persona={DANI}")

        assert r.status_code == 200
        item = r.json()["actividad"][0]
        assert item == {
            # 2026-09-01T00:00 UTC -- hora de Argentina (UTC-3, ago-20,
            # pedido de Martin) es 31/08 21:00, un día antes.
            "timestamp": "31/08/2026 21:00",
            "tipo": "cierre", "descripcion": "Cerró ago-26, trasladó a sep-26",
            "monto": 38600.0, "moneda": "ARS", "revertible": True,
            "revert": {
                "tipo": "cierre", "periodo": "ago-26",
                "persona": DANI, "moneda": "ARS",
            },
        }

    def test_eliminar_esta_y_siguientes_archiva_serie_mensual(self, fake_store):
        fake_store.obtener_gasto = AsyncMock(return_value={
            "id": "exp-ago", "group_id": GROUP, "recurrence_id": "rec-mensual",
            "occurrence_n": 1, "period": "ago-26", "currency": "ARS",
        })
        fake_store.marcar_papelera_gastos_futuros = AsyncMock(return_value=2)

        r = client.delete("/api/ledger/gastos/exp-ago?alcance=futuras")

        assert r.status_code == 200
        assert r.json()["eliminados"] == 2
        fake_store.marcar_papelera_gastos_futuros.assert_awaited_once_with("exp-ago", MARTIN)
