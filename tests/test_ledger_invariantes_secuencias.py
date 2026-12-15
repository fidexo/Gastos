"""Invariantes entre transactions y shared_expenses bajo secuencias reproducibles."""

import asyncio
import copy
import random
from datetime import date
from unittest.mock import AsyncMock

import pytest

from finance.ledger_periodos import fecha_a_periodo, saldos_abiertos
import services.personal_data_db as personal_data_db
import webapp.backend.gastos as gastos
import webapp.backend.shared_ledger_pg as ledger_pg


MARTIN = "41bfbfa0-6f02-5c97-82b9-39c7f5a1de14"
DANI = "ba08d6d4-088d-51f4-80e7-5fbf885bf5ee"
BEA = "50fc1b39-8825-5130-bfa2-c006bdf0d4a5"
GRUPOS = {DANI: "grupo-dani", BEA: "grupo-bea"}
TX_ID = "tx-1"


class PersonalEnMemoria:
    estado = None

    def __init__(self, _database_url):
        pass

    async def obtener_transaccion(self, _user_id, transaction_id):
        fila = self.estado[transaction_id]
        return copy.deepcopy(fila)

    async def actualizar_transaccion(self, _user_id, transaction_id, **cambios):
        self.estado[transaction_id].update(cambios)
        return True

    async def marcar_papelera_por_id(self, _user_id, transaction_id, *, restaurar=False):
        self.estado[transaction_id]["deleted_at"] = None if restaurar else "borrado"
        return True

    async def close(self):
        pass


class LedgerEnMemoria:
    """Fake estatal equivalente a los AsyncMock del ledger, pero conserva historia."""

    def __init__(self):
        self.filas = []
        self.fallar_proxima_edicion = False
        self.existe_cierre_activo = AsyncMock(return_value=False)
        self.periodos_cerrados = AsyncMock(return_value=[])

    async def group_y_personas(self, user_id, contraparte_user_id=None):
        contraparte = contraparte_user_id or DANI
        personas = {user_id: "Martin", contraparte: "Contraparte"}
        return GRUPOS[contraparte], personas, {v: k for k, v in personas.items()}

    async def miembros(self, group_id, _user_id):
        contraparte = next(uid for uid, grupo in GRUPOS.items() if grupo == group_id)
        return [
            {"user_id": MARTIN, "estado": "active"},
            {"user_id": contraparte, "estado": "active"},
        ]

    def _fila(self, group_id, source_ref):
        return next((f for f in self.filas
                     if f["group_id"] == group_id and f["source_ref"] == source_ref), None)

    async def crear_gasto(self, *, group_id, source_ref, occurred_on, monto,
                          splits_por_user_id, retornar_insertado=False, **_kwargs):
        fila = self._fila(group_id, source_ref)
        creado = fila is None
        if fila is None:
            fila = {"id": f"exp-{len(self.filas) + 1}", "group_id": group_id,
                    "source_ref": source_ref}
            self.filas.append(fila)
        fila.update(amount=float(monto), occurred_on=occurred_on,
                    period=fecha_a_periodo(occurred_on), splits=copy.deepcopy(splits_por_user_id),
                    deleted_at=None)
        return (fila["id"], creado) if retornar_insertado else fila["id"]

    async def editar_gasto_por_source_ref(self, *, group_id, source_ref, monto,
                                          occurred_on, periodo, splits_por_user_id, **_kwargs):
        if self.fallar_proxima_edicion:
            self.fallar_proxima_edicion = False
            raise RuntimeError("fallo inyectado")
        fila = self._fila(group_id, source_ref)
        if fila is None or fila["deleted_at"] is not None:
            return False
        fila.update(amount=float(monto), splits=copy.deepcopy(splits_por_user_id))
        if occurred_on is not None:
            fila.update(occurred_on=occurred_on, period=periodo)
        return True

    async def marcar_papelera_gasto_por_source_ref(self, group_id, source_ref, _user_id):
        fila = self._fila(group_id, source_ref)
        if fila is None:
            return False
        fila["deleted_at"] = "borrado"
        return True

    async def restaurar_gasto_por_source_ref(self, group_id, source_ref, _user_id):
        fila = self._fila(group_id, source_ref)
        if fila is None:
            return False
        fila["deleted_at"] = None
        return True

    async def fecha_de_gasto_por_source_ref(self, group_id, source_ref, _user_id):
        fila = self._fila(group_id, source_ref)
        return (fila["occurred_on"], fila.get("period")) if fila else None

    async def serie_por_source_ref(self, _group_id, _source_ref, _user_id):
        return None  # estas secuencias no crean series en cuotas


def correr(coro):
    return asyncio.run(coro)


@pytest.fixture
def escenario(monkeypatch):
    transacciones = {
        TX_ID: {
            "id": TX_ID, "source": "gastos_tc", "source_ref": "detected:mov-1",
            "amount": 1000.0, "description": "Cena", "category_name": "Hogar",
            "occurred_on": date(2026, 10, 1), "shared_type": "amount",
            "shared_value": 400.0, "shared_with_user_id": DANI, "deleted_at": None,
        }
    }
    PersonalEnMemoria.estado = transacciones
    ledger = LedgerEnMemoria()
    monkeypatch.setattr(personal_data_db, "PersonalDataStore", PersonalEnMemoria)
    monkeypatch.setattr(gastos, "_user_id_postgres", lambda _email: MARTIN)
    monkeypatch.setattr(ledger_pg, "_store", ledger)

    # La transacción guarda octubre (mes de resumen), el ledger septiembre
    # (fecha real del consumo): ése es el estado inicial válido a preservar.
    correr(ledger_pg.sincronizar_gasto_manual(
        user_id=MARTIN, source_ref="detected:mov-1", compartido_con_anterior=None,
        compartido_con=DANI, descripcion="Cena", categoria="Hogar", monto_total=1000,
        valor_compartido=400, fecha=date(2026, 9, 20),
    ))
    return transacciones, ledger


def _activa(ledger):
    return [f for f in ledger.filas
            if f["source_ref"] == "movimiento:mov-1" and f["deleted_at"] is None]


def _assert_invariantes(transacciones, ledger, *, seed, paso, operacion):
    tx = transacciones[TX_ID]
    activas = _activa(ledger)
    contexto = f"seed={seed}, paso={paso}, operacion={operacion}"
    debe_estar_activa = bool(tx["shared_with_user_id"] and tx["deleted_at"] is None)
    assert len(activas) == int(debe_estar_activa), contexto
    if not debe_estar_activa:
        return
    fila = activas[0]
    contraparte = tx["shared_with_user_id"]
    assert fila["group_id"] == GRUPOS[contraparte], contexto
    assert fila["amount"] == pytest.approx(tx["amount"]), contexto
    assert fila["splits"][contraparte]["amount"] == pytest.approx(tx["shared_value"]), contexto
    # En fuentes de tarjeta, occurred_on personal es mes de resumen y no mueve
    # el período económico ya persistido en el ledger.
    assert fila["period"] == "sep-26", contexto


@pytest.mark.parametrize("seed", [104729, 130363, 155921])
def test_secuencias_transactions_shared_expenses_conservan_invariantes(
        escenario, seed):
    transacciones, ledger = escenario
    rng = random.Random(seed)

    for paso in range(30):
        operacion = rng.choice(["monto", "descripcion", "mes", "contraparte", "papelera"])
        tx = transacciones[TX_ID]
        if operacion == "monto":
            nuevo = float(rng.randrange(500, 5001, 100))
            correr(gastos._actualizar_transaccion_pg(None, TX_ID, "monto", nuevo))
        elif operacion == "descripcion":
            correr(gastos._actualizar_transaccion_pg(None, TX_ID, "descripcion", f"Cena {paso}"))
        elif operacion == "mes":
            serial = rng.choice([46327, 46357, 46388])
            correr(gastos._actualizar_transaccion_pg(None, TX_ID, "mes", serial))
        elif operacion == "contraparte":
            nueva = BEA if tx["shared_with_user_id"] == DANI else DANI
            cambio = gastos.ModificarCompartido(
                compartido=True, compartido_con=nueva,
                compartido_tipo="$", compartido_valor=tx["shared_value"],
            )
            correr(gastos._actualizar_compartido_pg(None, TX_ID, cambio))
        else:
            correr(gastos._papelera_transaccion_pg(None, TX_ID))
            _assert_invariantes(transacciones, ledger, seed=seed, paso=paso,
                                operacion="papelera")
            correr(gastos._papelera_transaccion_pg(None, TX_ID, restaurar=True))
            operacion = "papelera+deshacer"
        _assert_invariantes(transacciones, ledger, seed=seed, paso=paso, operacion=operacion)


def test_compartido_sin_destinatario_falla_sin_tocar_ninguna_superficie(escenario):
    transacciones, ledger = escenario
    antes = copy.deepcopy((transacciones, ledger.filas))
    cambio = gastos.ModificarCompartido(
        compartido=True, compartido_con=None, compartido_tipo="%", compartido_valor=50)

    with pytest.raises(ValueError, match="Eleg.*con qui.n"):
        correr(gastos._actualizar_compartido_pg(None, TX_ID, cambio))

    assert (transacciones, ledger.filas) == antes


def test_fallo_intermedio_y_reintento_convergen_al_estado_sin_fallo(
        escenario, monkeypatch):
    transacciones, ledger = escenario
    inicial = copy.deepcopy((transacciones, ledger.filas))
    ledger.fallar_proxima_edicion = True

    with pytest.raises(RuntimeError, match="fallo inyectado"):
        correr(gastos._actualizar_transaccion_pg(None, TX_ID, "monto", 1800.0))
    assert (transacciones, ledger.filas) == inicial

    correr(gastos._actualizar_transaccion_pg(None, TX_ID, "monto", 1800.0))
    obtenido = copy.deepcopy((transacciones, ledger.filas))

    # Oráculo: el mismo estado inicial, pero sin el fallo transitorio.
    transacciones_ok = copy.deepcopy(inicial[0])
    ledger_ok = LedgerEnMemoria()
    ledger_ok.filas = copy.deepcopy(inicial[1])
    PersonalEnMemoria.estado = transacciones_ok
    monkeypatch.setattr(ledger_pg, "_store", ledger_ok)
    correr(gastos._actualizar_transaccion_pg(None, TX_ID, "monto", 1800.0))
    assert obtenido == (transacciones_ok, ledger_ok.filas)


@pytest.mark.parametrize("seed", [196613, 262147])
def test_cierre_y_carry_no_duplican_el_saldo_total(seed):
    rng = random.Random(seed)
    periodos = []
    esperado = 0.0
    for paso in range(25):
        saldo = float(rng.randrange(-5000, 5001, 25))
        cerrado = rng.choice([False, False, True])
        periodos.append({"periodo": f"p-{paso}", "moneda": "ARS",
                         "persona": DANI, "saldo": saldo, "cerrado": cerrado})
        if not cerrado:
            esperado = round(esperado + saldo, 2)
        obtenido = saldos_abiertos(periodos).get("ARS", {}).get(DANI, 0.0)
        assert obtenido == esperado, f"seed={seed}, paso={paso}"
