"""
tests/test_mis_pagos.py — services/mis_pagos.py.

Lo que sobrevivió (y se reconstruyó, ago-26) del viejo PagosService tras
sacarle el sistema de deuda de tarjetas adicionales: "cuánto corresponde
a MIS propios gastos fijos este mes y si ya los pagué" -- sin tipos de
pago, sin familia, sin traslados, sin adelantos. 100% Postgres desde el
8-sep-26 (desligar Sheets) -- ya no toca la hoja PAGOS ni VENCIMIENTOS.

Correr: pytest tests/ -v
"""
import asyncio
from datetime import date

from services.family_payments_db import ResultadoUpsertPago
from services.mis_pagos import (
    _dia_n_o_habil,
    _vencimiento_desde_lote,
    estado_mes_postgres,
)


class TestDiaNoHabil:
    """14-sep-26, migración 0057: reemplaza el diccionario hardcodeado
    CONCEPTOS_DIA_10 -- due_day/ajustar_habil son ahora self-service por
    concepto, pero el cálculo de la fecha real es el mismo."""

    def test_dia_fijo_sin_ajuste(self):
        assert _dia_n_o_habil(2026, 8, 10, ajustar_habil=False) == date(2026, 8, 10)

    def test_ajusta_sabado_al_lunes(self):
        # 10-oct-2026 es sábado.
        assert _dia_n_o_habil(2026, 10, 10, ajustar_habil=True) == date(2026, 10, 12)

    def test_ajusta_domingo_al_lunes(self):
        # 11-oct-2026 es domingo.
        assert _dia_n_o_habil(2026, 10, 11, ajustar_habil=True) == date(2026, 10, 12)

    def test_sin_ajustar_fin_de_semana_queda_tal_cual(self):
        assert _dia_n_o_habil(2026, 10, 10, ajustar_habil=False) == date(2026, 10, 10)

    def test_dia_31_en_febrero_clampea_al_ultimo_dia_real(self):
        assert _dia_n_o_habil(2026, 2, 31, ajustar_habil=False) == date(2026, 2, 28)


def test_vencimiento_amex_usa_la_red_persistida_por_el_parser_santander():
    tarjetas = {"amex": date(2026, 10, 8)}
    assert _vencimiento_desde_lote("Amex", date(2026, 10, 1), tarjetas, {}) == date(2026, 10, 8)


def test_vencimiento_fijo_usa_dia_y_ajuste_habil():
    # 10-oct-2026 es sábado -> lunes 12.
    fijos = {"depto": (10, True)}
    assert _vencimiento_desde_lote("depto", date(2026, 10, 1), {}, fijos) == date(2026, 10, 12)
    assert _vencimiento_desde_lote("otro", date(2026, 10, 1), {}, fijos) is None


def test_conceptos_de_tarjeta_usan_la_red_canonica_de_cards():
    # Bug real (auditoría 19-nov-26): "Master" -> "Mastercard" nunca
    # matcheaba cards.network = 'MC' (lower() no alcanza). Las redes
    # canónicas son las de card_aliases (migración 0055) y las de producción.
    from services.mis_pagos import CONCEPTO_A_TARJETA_VENCIMIENTOS
    canonicas = {"visa", "mc", "mp", "amex"}
    for concepto, red in CONCEPTO_A_TARJETA_VENCIMIENTOS.items():
        assert red.lower() in canonicas, (concepto, red)


class TestEstadoMesPostgres:
    """estado_mes_postgres: agrupado de pagos por concepto (slug)."""

    def _fakes(self, monkeypatch, pagos_pg, montos=None, vencimientos_tarjeta=None, dias_vencimiento_fijos=None):
        import services.family_payments_db as family_payments_db
        import services.resumen_db as resumen_db

        class _FakeResumenStore:
            def __init__(self, _url):
                pass

            async def close(self):
                pass

            async def listar_periodos(self, _user_id):
                return [date(2026, 8, 1)]

            async def calcular_montos_mis_pagos(self, _user_id, _mes_str, _periodo):
                return montos if montos is not None else {
                    "expensas": {"label": "Expensas", "monto": 50000.0},
                }


            async def vencimientos_del_mes(self, _user_id, _periodo):
                tarjetas = {red.lower(): f for red, f in (vencimientos_tarjeta or {}).items()}
                return tarjetas, dict(dias_vencimiento_fijos or {"expensas": (10, False)})

        class _FakeFamilyPaymentsStore:
            def __init__(self, _url):
                pass

            async def close(self):
                pass

            async def listar_pagos_propios(self, _user_id, _mes_str):
                return pagos_pg

        monkeypatch.setattr(resumen_db, "ResumenStore", _FakeResumenStore)
        monkeypatch.setattr(family_payments_db, "FamilyPaymentsStore", _FakeFamilyPaymentsStore)

    def test_cada_concepto_trae_su_vencimiento(self, monkeypatch):
        """12-dic-26: Mis Pagos ordena por urgencia con "vence" (ISO o None)."""
        self._fakes(monkeypatch, pagos_pg=[], montos={
            "Visa": {"label": "Visa", "monto": 1000.0, "tarjeta": True},
            "depto": {"label": "Depto", "monto": 500.0},
            "abl": {"label": "ABL", "monto": 100.0},
        }, vencimientos_tarjeta={"Visa": date(2026, 8, 13)},
            dias_vencimiento_fijos={"depto": (8, True)})

        c = asyncio.run(estado_mes_postgres("postgres://fake", "user-1", "ago-26"))["conceptos"]

        assert c["Visa"]["vence"] == "2026-08-13"
        assert c["depto"]["vence"] == "2026-08-10"  # 8-ago-26 es sábado: corre al lunes
        assert c["abl"]["vence"] is None

    def test_lista_los_pagos_del_concepto(self, monkeypatch):
        # Expensas vence el día 10 fijo (CONCEPTOS_DIA_10) -- sin tarjeta de
        # por medio, no hace falta fakear vencimientos_del_mes.
        self._fakes(monkeypatch, pagos_pg=[
            {"id": "p1", "occurred_on": date(2026, 8, 5), "period": "ago-26",
             "concepto": "expensas", "amount": 50000, "nota": ""},
            {"id": "p2", "occurred_on": date(2026, 8, 15), "period": "ago-26",
             "concepto": "expensas", "amount": 50000, "nota": ""},
        ])

        estado = asyncio.run(estado_mes_postgres("postgres://fake", "user-1", "ago-26"))

        pagos = estado["conceptos"]["expensas"]["pagos"]
        assert [p["id"] for p in pagos] == ["p1", "p2"]
        assert estado["conceptos"]["expensas"]["label"] == "Expensas"
        # "puntual" se retiró el 29-nov-26 (nunca se mostraba).
        assert "puntual" not in pagos[0] and "_occurred_on" not in pagos[0]

    def test_mes_sin_nada_que_pagar_queda_al_100(self, monkeypatch):
        """corresponde_total == 0 no divide por cero: el mes se muestra como
        100% cubierto (no hay nada pendiente)."""
        self._fakes(monkeypatch, pagos_pg=[],
                    montos={"expensas": {"label": "Expensas", "monto": 0.0}})

        estado = asyncio.run(estado_mes_postgres("postgres://fake", "user-1", "ago-26"))

        assert estado["corresponde_total"] == 0
        assert estado["pct"] == 100.0

    def test_dos_conceptos_distintos_no_se_mezclan(self, monkeypatch):
        # Expensas (día 10 fijo) y Visa (vencimiento de tarjeta, distinto)
        # en el mismo mes -- el agrupado por concepto no debe cruzar el
        # vencimiento de uno con los pagos del otro.
        self._fakes(
            monkeypatch,
            pagos_pg=[
                {"id": "p1", "occurred_on": date(2026, 8, 5), "period": "ago-26",
                 "concepto": "expensas", "amount": 50000, "nota": ""},
                {"id": "p2", "occurred_on": date(2026, 8, 5), "period": "ago-26",
                 "concepto": "Visa", "amount": 30000, "nota": ""},
            ],
            montos={
                "expensas": {"label": "Expensas", "monto": 50000.0},
                "Visa": {"label": "Visa", "monto": 30000.0},
            },
            vencimientos_tarjeta={"Visa": date(2026, 8, 1)},
        )

        estado = asyncio.run(estado_mes_postgres("postgres://fake", "user-1", "ago-26"))

        assert [p["id"] for p in estado["conceptos"]["expensas"]["pagos"]] == ["p1"]
        assert [p["id"] for p in estado["conceptos"]["Visa"]["pagos"]] == ["p2"]

    def test_dos_conceptos_con_mismo_label_no_mezclan_montos_ni_pagos(self, monkeypatch):
        """Regresión (15-sep-26, fix de identidad de concepto): antes,
        estado_mes_postgres agrupaba por label -- dos conceptos activos con
        el mismo label (nada lo impedía crear) mezclaban sus pagos y uno de
        los dos "corresponde" pisaba al otro en el dict."""
        self._fakes(
            monkeypatch,
            pagos_pg=[
                {"id": "p1", "occurred_on": date(2026, 8, 5), "period": "ago-26",
                 "concepto": "depto", "amount": 150000, "nota": ""},
                {"id": "p2", "occurred_on": date(2026, 8, 6), "period": "ago-26",
                 "concepto": "depto_centro", "amount": 90000, "nota": ""},
            ],
            montos={
                "depto": {"label": "Depto", "monto": 150000.0},
                "depto_centro": {"label": "Depto", "monto": 90000.0},
            },
        )

        estado = asyncio.run(estado_mes_postgres("postgres://fake", "user-1", "ago-26"))

        assert estado["conceptos"]["depto"]["pagado"] == 150000.0
        assert estado["conceptos"]["depto_centro"]["pagado"] == 90000.0
        assert len(estado["conceptos"]["depto"]["pagos"]) == 1
        assert len(estado["conceptos"]["depto_centro"]["pagos"]) == 1
        assert estado["corresponde_total"] == 240000.0
        assert estado["pagado_total"] == 240000.0


class TestRegistrarPagoPostgresConceptoDinamico:
    """Bug real (auditoría 5-sep-26, pedido de Martin de no hardcodear en vez
    de sumar "Amex" a mano): registrar_pago_postgres validaba el concepto
    contra una lista fija (Visa/Master/MP/UVA/Expensas), pero /api/mis-pagos
    (GET) ya le muestra a un usuario en resumen_parcial (ej. Dani, con Amex
    real) conceptos que esa lista no contempla -- el POST los rechazaba con
    422 aunque el GET los hubiera mostrado como pendientes. El fix valida
    contra calcular_montos_mis_pagos, la MISMA fuente que ya usa el GET, sin
    lista aparte."""

    def _fakes(self, monkeypatch, montos, upserts):
        import services.family_payments_db as family_payments_db
        import services.resumen_db as resumen_db

        class _FakeResumenStore:
            def __init__(self, _url):
                pass

            async def close(self):
                pass

            async def calcular_montos_mis_pagos(self, _user_id, _mes_str, _periodo):
                return montos

        class _FakeFamilyPaymentsStore:
            def __init__(self, _url):
                pass

            async def close(self):
                pass

            async def upsert_pago(self, **kwargs):
                upserts.append(kwargs)
                return ResultadoUpsertPago(id="pago-nuevo", insertado=True)

        monkeypatch.setattr(resumen_db, "ResumenStore", _FakeResumenStore)
        monkeypatch.setattr(family_payments_db, "FamilyPaymentsStore", _FakeFamilyPaymentsStore)

    def test_acepta_concepto_fuera_de_la_lista_fija_si_el_resumen_lo_muestra(self, monkeypatch):
        from services.mis_pagos import registrar_pago_postgres

        upserts = []
        self._fakes(monkeypatch, montos={
            "Visa": {"label": "Visa", "monto": 1000.0},
            "Amex": {"label": "Amex", "monto": 2000.0},
        }, upserts=upserts)

        resultado = asyncio.run(registrar_pago_postgres(
            "postgres://fake", "dani-id", "ago-26", "Amex", 2000.0, date(2026, 8, 5)))

        assert resultado["concepto"] == "Amex"
        assert resultado["label"] == "Amex"
        assert upserts[-1]["concepto"] == "Amex"

    def test_persiste_el_slug_y_devuelve_el_label_para_un_concepto_manual(self, monkeypatch):
        """El POST recibe/valida/persiste `concepto` como el slug estable
        (nunca el label editable -- 15-sep-26, fix de identidad de
        concepto), y devuelve `label` aparte solo para mostrar (toast del
        frontend, mensaje de /deshacer)."""
        from services.mis_pagos import registrar_pago_postgres

        upserts = []
        self._fakes(monkeypatch, montos={
            "expensas": {"label": "Expensas", "monto": 50000.0},
        }, upserts=upserts)

        resultado = asyncio.run(registrar_pago_postgres(
            "postgres://fake", "user-1", "ago-26", "expensas", 50000.0, date(2026, 8, 5)))

        assert resultado["concepto"] == "expensas"
        assert resultado["label"] == "Expensas"
        assert upserts[-1]["concepto"] == "expensas"

    def test_idempotency_key_se_usa_como_source_ref(self, monkeypatch):
        """14-sep-26, auditoría cruzada: antes source_ref era SIEMPRE
        aleatorio (secrets.token_hex) -- un reintento del mismo pago nunca
        podía disparar el ON CONFLICT y siempre creaba una fila nueva."""
        from services.mis_pagos import registrar_pago_postgres

        upserts = []
        self._fakes(monkeypatch, montos={"Visa": {"label": "Visa", "monto": 1000.0}}, upserts=upserts)

        asyncio.run(registrar_pago_postgres(
            "postgres://fake", "user-1", "ago-26", "Visa", 1000.0, date(2026, 8, 5),
            idempotency_key="clave-fija-123"))

        assert upserts[-1]["source_ref"] == "propio:clave-fija-123"

    def test_sin_idempotency_key_sigue_generando_una_aleatoria(self, monkeypatch):
        from services.mis_pagos import registrar_pago_postgres

        upserts = []
        self._fakes(monkeypatch, montos={"Visa": {"label": "Visa", "monto": 1000.0}}, upserts=upserts)

        asyncio.run(registrar_pago_postgres(
            "postgres://fake", "user-1", "ago-26", "Visa", 1000.0, date(2026, 8, 5)))
        asyncio.run(registrar_pago_postgres(
            "postgres://fake", "user-1", "ago-26", "Visa", 1000.0, date(2026, 8, 5)))

        assert upserts[0]["source_ref"].startswith("propio:")
        assert upserts[0]["source_ref"] != upserts[1]["source_ref"]

    def test_propaga_insertado_del_store_para_que_el_caller_no_duplique_el_undo(self, monkeypatch):
        """Bug real encontrado por Codex revisando el commit (14-sep-26):
        sin propagar `insertado`, webapp/backend/paneles.py::crear_pago_propio
        no tenía forma de saber si upsert_pago insertó de cero o pisó una
        fila existente (ON CONFLICT, reintento con la misma idempotency_key)
        -- llamaba a push_cambio siempre, duplicando la entrada de
        /deshacer para el mismo payment_id."""
        from services.family_payments_db import ResultadoUpsertPago
        from services.mis_pagos import registrar_pago_postgres

        import services.family_payments_db as family_payments_db
        import services.resumen_db as resumen_db

        class _FakeResumenStore:
            def __init__(self, _url):
                pass

            async def close(self):
                pass

            async def calcular_montos_mis_pagos(self, _user_id, _mes_str, _periodo):
                return {"Visa": {"label": "Visa", "monto": 1000.0}}

        class _FakeFamilyPaymentsStore:
            def __init__(self, _url):
                pass

            async def close(self):
                pass

            async def upsert_pago(self, **_kwargs):
                return ResultadoUpsertPago(id="pago-x", insertado=False)

        monkeypatch.setattr(resumen_db, "ResumenStore", _FakeResumenStore)
        monkeypatch.setattr(family_payments_db, "FamilyPaymentsStore", _FakeFamilyPaymentsStore)

        resultado = asyncio.run(registrar_pago_postgres(
            "postgres://fake", "user-1", "ago-26", "Visa", 1000.0, date(2026, 8, 5),
            idempotency_key="clave-repetida"))

        assert resultado["insertado"] is False

    def test_sigue_rechazando_un_concepto_que_no_corresponde_a_este_usuario_mes(self, monkeypatch):
        from services.mis_pagos import registrar_pago_postgres

        self._fakes(monkeypatch, montos={"Visa": {"label": "Visa", "monto": 1000.0}}, upserts=[])

        try:
            asyncio.run(registrar_pago_postgres(
                "postgres://fake", "dani-id", "ago-26", "Netflix", 500.0, date(2026, 8, 5)))
            assert False, "debía rechazar un concepto que calcular_montos_mis_pagos no devuelve"
        except ValueError as e:
            assert "Netflix" in str(e)


class TestAlertasParaHoyPostgres:
    """Auditoría 30-sep-26: la lógica real de alertas_para_hoy_postgres
    (alimenta /api/para-hoy) nunca se ejercitaba -- el único test que la
    nombraba la reemplazaba por un AsyncMock que devuelve []."""

    def _correr(self, monkeypatch, estado, vencimientos, hoy):
        import services.mis_pagos as mis_pagos

        # 12-dic-26: el vencimiento viene en el estado ("vence"), ya no se
        # pide de nuevo por concepto.
        if estado:
            estado = {"conceptos": {
                c: {**d, "vence": vencimientos[c].isoformat() if c in vencimientos else None}
                for c, d in estado["conceptos"].items()}}

        async def _estado(_url, _user_id, _mes):
            return estado

        monkeypatch.setattr(mis_pagos, "estado_mes_postgres", _estado)
        return asyncio.run(mis_pagos.alertas_para_hoy_postgres("db", "u1", "sep-26", hoy))

    def test_alerta_solo_lo_vencido_o_que_vence_hoy_y_no_cubierto(self, monkeypatch):
        estado = {"conceptos": {
            "visa": {"label": "Visa", "corresponde": 100000.0, "pagado": 40000.0, "cubierto": False},
            "expensas": {"label": "Expensas", "corresponde": 50000.0, "pagado": 0.0, "cubierto": False},
            "uva": {"label": "UVA", "corresponde": 80000.0, "pagado": 80000.0, "cubierto": True},
            "mp": {"label": "MP", "corresponde": 0.0, "pagado": 0.0, "cubierto": False},
            "sin_venc": {"label": "Sin venc", "corresponde": 10.0, "pagado": 0.0, "cubierto": False},
        }}
        vencimientos = {
            "visa": date(2026, 9, 28),      # vencida hace 2 días
            "expensas": date(2026, 10, 5),  # futura: no alerta
            "uva": date(2026, 9, 1),        # cubierta: no alerta
            "mp": date(2026, 9, 1),         # corresponde 0: no alerta
        }

        alertas = self._correr(monkeypatch, estado, vencimientos, date(2026, 9, 30))

        assert alertas == [{
            "tipo": "mi_pago", "concepto": "visa", "label": "Visa",
            "monto": 60000.0, "fecha": "2026-09-28", "dias": -2,
        }]

    def test_vence_hoy_alerta_con_dias_cero(self, monkeypatch):
        estado = {"conceptos": {"visa": {"label": "Visa", "corresponde": 1000.0, "pagado": 0.0, "cubierto": False}}}

        alertas = self._correr(monkeypatch, estado, {"visa": date(2026, 9, 30)}, date(2026, 9, 30))

        assert [a["dias"] for a in alertas] == [0]

    def test_mes_sin_estado_devuelve_lista_vacia(self, monkeypatch):
        assert self._correr(monkeypatch, None, {}, date(2026, 9, 30)) == []
