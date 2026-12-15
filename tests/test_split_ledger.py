"""
tests/test_split_ledger.py — finance/split_ledger.py (motor del ledger
propio de gastos compartidos, jul-31).

Port de computeShares/calcBalances/simplifyDebts/validateExpense de
splitapp -- los casos de acá replican la semántica de ese código (división
igual/exacta/porcentaje, liquidaciones, greedy de deudas) más la extensión
propia: saldos POR MONEDA.

Correr: pytest tests/ -v
"""
from finance.split_ledger import (
    calc_balances_persona, clasificar_movimientos_saldados, compute_shares,
    escalar_splits_exacto, repartir_por_periodo, validar_gasto,
)

USER_A = "41bfbfa0-6f02-5c97-82b9-39c7f5a1de14"
USER_B = "ba08d6d4-088d-51f4-80e7-5fbf885bf5ee"


def _gasto(monto=1000, pagado_por="Martin", participantes=None, modo="igual",
           splits=None, moneda="ARS", es_pago=False, descripcion="Super", categoria="General"):
    return {
        "descripcion": descripcion, "monto": monto, "moneda": moneda,
        "pagado_por": pagado_por, "categoria": categoria,
        # None (no pasado) -> default; [] explícito se respeta (test de validación)
        "participantes": ["Martin", "Daniela"] if participantes is None else participantes,
        "modo": modo, "splits": splits or {}, "es_pago": es_pago,
    }


class TestComputeShares:
    def test_uuid_es_la_clave_de_identidad_del_motor(self):
        mov = _gasto(pagado_por=USER_A, participantes=[USER_A, USER_B])
        assert compute_shares(mov) == {USER_A: 500.0, USER_B: 500.0}
        assert calc_balances_persona([mov], USER_A) == {"ARS": {USER_B: 500.0}}

    def test_igual_en_tercios_asigna_el_centavo_al_pagador(self):
        shares = compute_shares(_gasto(monto=100, participantes=["Martin", "Daniela", "Bea"]))
        assert shares == {"Martin": 33.34, "Daniela": 33.33, "Bea": 33.33}
    def test_igual_divide_entre_participantes(self):
        shares = compute_shares(_gasto(monto=3000, participantes=["Martin", "Daniela", "Bea"]))
        assert shares == {"Martin": 1000, "Daniela": 1000, "Bea": 1000}

    def test_exacto_usa_los_montos_literales(self):
        shares = compute_shares(_gasto(monto=1000, modo="exacto",
                                        splits={"Martin": 300, "Daniela": 700}))
        assert shares == {"Martin": 300, "Daniela": 700}

    def test_porcentaje_calcula_sobre_el_total(self):
        shares = compute_shares(_gasto(monto=2000, modo="porcentaje",
                                        splits={"Martin": 25, "Daniela": 75}))
        assert shares == {"Martin": 500, "Daniela": 1500}

    def test_participante_sin_split_recibe_cero(self):
        shares = compute_shares(_gasto(monto=1000, modo="exacto", splits={"Daniela": 1000}))
        assert shares == {"Martin": 0, "Daniela": 1000}


class TestEscalarSplitsExacto:
    """Hallazgo real (auditoría Bugs 15-oct-26): una recurrencia "en cuotas"
    con monto_tipo="total" divide el monto entre las cuotas, pero reutilizaba
    los splits tal como los ingresó el usuario (suman al TOTAL) para validar
    cada ocurrencia -- 422 garantizado si cantidad > 1. Ver
    webapp/backend/shared_ledger_pg.py::ledger_crear_recurrencia."""

    def test_preserva_la_proporcion_cuando_divide_exacto(self):
        # 3000 en 3 cuotas de 1000 c/u, split 2000/1000 (2/3-1/3) sobre el total.
        escalados = escalar_splits_exacto({"Martin": 2000, "Daniela": 1000}, 3000, 1000)
        assert escalados == {"Martin": 666.67, "Daniela": 333.33}
        assert round(sum(escalados.values()), 2) == 1000

    def test_el_resto_de_redondeo_lo_absorbe_el_ultimo_participante(self):
        # 1000 en 3 cuotas: la última (333.34) no divide exacto por 3 -- el
        # resto de CADA escalado también tiene que cerrar al centavo.
        escalados = escalar_splits_exacto({"Martin": 700, "Daniela": 300}, 1000, 333.34)
        assert round(sum(escalados.values()), 2) == 333.34

    def test_sin_division_devuelve_los_splits_tal_cual(self):
        # monto_base inválido (0 o negativo): no hay con qué calcular la
        # proporción -- mejor devolver tal cual que dividir por cero.
        assert escalar_splits_exacto({"Martin": 100}, 0, 50) == {"Martin": 100}


class TestValidarGasto:
    def test_gasto_valido(self):
        assert validar_gasto(_gasto()) is None

    def test_sin_descripcion(self):
        assert validar_gasto(_gasto(descripcion="  ")) is not None

    def test_sin_categoria(self):
        # ago-5, pedido de Martin: la categoría pasa a ser obligatoria.
        assert "categoría" in validar_gasto(_gasto(categoria=""))
        assert "categoría" in validar_gasto(_gasto(categoria="   "))

    def test_monto_cero(self):
        assert validar_gasto(_gasto(monto=0)) is not None

    def test_sin_participantes(self):
        assert validar_gasto(_gasto(participantes=[])) is not None

    def test_v1_rechaza_mas_de_una_contraparte(self):
        mov = _gasto(monto=3000, participantes=["Martin", "Daniela", "Bea"])
        assert "una contraparte" in validar_gasto(mov)

    def test_pagador_ausente_de_participantes_es_rechazado(self):
        """compute_shares asigna el centavo sobrante al pagador (regla de
        producto documentada en su docstring) -- esa regla deja de tener
        sentido si el pagador no participa del gasto, así que la creación
        tiene que rechazarla acá, no confiar en la convención."""
        mov = _gasto(monto=1000, pagado_por="Bea", participantes=["Martin", "Daniela"])
        assert "pagador debe participar" in validar_gasto(mov)

    def test_exacto_que_no_cierra(self):
        mov = _gasto(monto=1000, modo="exacto", splits={"Martin": 100, "Daniela": 100})
        assert "suma exacta" in validar_gasto(mov)

    def test_exacto_con_diferencia_rechazado(self):
        mov = _gasto(monto=1000, modo="exacto", splits={"Martin": 500, "Daniela": 499.5})
        assert "centavo" in validar_gasto(mov)

    def test_porcentajes_que_no_suman_100(self):
        mov = _gasto(modo="porcentaje", splits={"Martin": 50, "Daniela": 40})
        assert "100%" in validar_gasto(mov)

    def test_modo_desconocido(self):
        assert validar_gasto(_gasto(modo="mitades")) is not None

    def test_porcentaje_negativo_rechazado_aunque_la_suma_cierre(self):
        # Regresión (auditoría ago-26): -50 + 150 = 100, la suma cierra pero
        # cada parte por separado es inválida -- hallazgo real, un split
        # negativo compensado por otro que excede el total pasaba la validación.
        mov = _gasto(modo="porcentaje", splits={"Martin": -50, "Daniela": 150})
        assert "negativa" in validar_gasto(mov)

    def test_porcentaje_individual_mayor_a_100_rechazado(self):
        mov = _gasto(modo="porcentaje", splits={"Martin": -20, "Daniela": 120})
        assert validar_gasto(mov) is not None

    def test_exacto_negativo_rechazado_aunque_la_suma_cierre(self):
        mov = _gasto(monto=1000, modo="exacto", splits={"Martin": -500, "Daniela": 1500})
        assert "negativa" in validar_gasto(mov)

    def test_exacto_individual_mayor_al_total_rechazado(self):
        mov = _gasto(monto=1000, modo="exacto", splits={"Martin": 1500, "Daniela": -500})
        assert validar_gasto(mov) is not None


class TestMovimientosSaldados:
    def test_pago_cancela_la_deuda_mas_antigua_del_mismo_par_y_moneda(self):
        gasto = {**_gasto(monto=1000), "id": "g-1", "fecha_serial": 10}
        pago = {**_gasto(monto=500, pagado_por="Daniela", participantes=["Martin"], es_pago=True),
                "id": "p-1", "fecha_serial": 11}
        assert clasificar_movimientos_saldados([gasto, pago]) == {"p-1": True, "g-1": True}

    def test_no_cruza_monedas_ni_deudas_sin_cancelar(self):
        gasto = {**_gasto(monto=1000), "id": "g-ars", "fecha_serial": 10}
        pago_usd = {**_gasto(monto=500, moneda="USD", pagado_por="Daniela", participantes=["Martin"], es_pago=True),
                    "id": "p-usd", "fecha_serial": 11}
        assert clasificar_movimientos_saldados([gasto, pago_usd])["g-ars"] is False

    def test_un_pago_se_reparte_fifo_entre_dos_deudas(self):
        gasto_1 = {**_gasto(monto=600), "id": "g-1", "fecha_serial": 10}
        gasto_2 = {**_gasto(monto=1000), "id": "g-2", "fecha_serial": 11}
        pago = {**_gasto(monto=500, pagado_por="Daniela", participantes=["Martin"], es_pago=True),
                "id": "p-1", "fecha_serial": 12}
        assert clasificar_movimientos_saldados([gasto_1, gasto_2, pago]) == {
            "p-1": True, "g-1": True, "g-2": False,
        }


class TestRepartirPorPeriodo:
    """ago-5: liquidar ya no tageaba todo el pago al período más viejo sin
    importar el monto -- si Daniela debía $95.000 de jul-26 y $85.400 de
    ago-26, pagar $140.000 dejaba TODO tageado a jul-26, mostrando ago-26
    con su deuda completa intacta pese a haberse cobrado $45.000 de ahí."""

    def _periodo(self, periodo, saldo):
        return {"periodo": periodo, "moneda": "ARS", "persona": "Daniela", "saldo": saldo, "cerrado": False}

    def test_monto_exacto_al_periodo_mas_viejo(self):
        abiertos = [self._periodo("jul-26", 95000), self._periodo("ago-26", 85400)]
        assert repartir_por_periodo(abiertos, 95000) == [{"periodo": "jul-26", "monto": 95000}]

    def test_partial_cruza_al_segundo_periodo(self):
        abiertos = [self._periodo("jul-26", 95000), self._periodo("ago-26", 85400)]
        assert repartir_por_periodo(abiertos, 140000) == [
            {"periodo": "jul-26", "monto": 95000},
            {"periodo": "ago-26", "monto": 45000},
        ]

    def test_saldar_todo_cubre_todos_los_periodos_abiertos(self):
        abiertos = [self._periodo("jul-26", 95000), self._periodo("ago-26", 85400)]
        assert repartir_por_periodo(abiertos, 180400) == [
            {"periodo": "jul-26", "monto": 95000},
            {"periodo": "ago-26", "monto": 85400},
        ]

    def test_monto_menor_al_primer_periodo_no_toca_el_segundo(self):
        abiertos = [self._periodo("jul-26", 95000), self._periodo("ago-26", 85400)]
        assert repartir_por_periodo(abiertos, 40000) == [{"periodo": "jul-26", "monto": 40000}]

    def test_excede_lo_abierto_conocido_deja_remanente_sin_periodo(self):
        abiertos = [self._periodo("jul-26", 95000)]
        assert repartir_por_periodo(abiertos, 100000) == [
            {"periodo": "jul-26", "monto": 95000},
            {"periodo": None, "monto": 5000},
        ]

    def test_sin_periodos_abiertos_todo_el_monto_queda_sin_periodo(self):
        assert repartir_por_periodo([], 500) == [{"periodo": None, "monto": 500}]

    def test_periodo_con_saldo_negativo_se_saltea(self):
        # saldo negativo = a favor, no una deuda por cobrar en ese período.
        abiertos = [self._periodo("jul-26", -1000), self._periodo("ago-26", 85400)]
        assert repartir_por_periodo(abiertos, 85400) == [{"periodo": "ago-26", "monto": 85400}]

    def test_centavos_no_se_pierden(self):
        abiertos = [self._periodo("jul-26", 33.34), self._periodo("ago-26", 66.66)]
        partes = repartir_por_periodo(abiertos, 100)
        assert partes == [{"periodo": "jul-26", "monto": 33.34}, {"periodo": "ago-26", "monto": 66.66}]


class TestLiquidacionesEnBalance:
    """Auditoría 15-nov-26: la rama es_pago de calc_balances_persona no tenía
    ningún assert directo (los tests de cierre la mockean)."""

    def _movs(self):
        gasto = _gasto(monto=1000, pagado_por=USER_A, participantes=[USER_A, USER_B])
        # USER_B le paga 300 a USER_A: pagado_por = quien paga, participantes[0] = receptor.
        pago = _gasto(monto=300, pagado_por=USER_B, participantes=[USER_A], es_pago=True)
        return [gasto, pago]

    def test_quien_recibe_la_liquidacion_ve_bajar_lo_que_le_deben(self):
        assert calc_balances_persona(self._movs(), USER_A) == {"ARS": {USER_B: 200.0}}

    def test_quien_paga_la_liquidacion_ve_bajar_lo_que_debe(self):
        assert calc_balances_persona(self._movs(), USER_B) == {"ARS": {USER_A: -200.0}}
