"""
tests/test_cambios.py — services/cambios.py, la pila de /deshacer.

Desde la migración a Postgres (3-sep-26), cargar_cambios/push_cambio/
replace_top_cambio/pop_cambio hablan contra fincheck.pending_changes vía
services.pending_changes_db.PendingChangesStore -- acá se reemplaza esa
clase por un fake en memoria (nunca toca Postgres real), keyed por
user_id igual que la tabla real. peek_cambio sigue siendo sync (solo lee
bot_data["cambios"] en memoria).

Correr: pytest tests/ -v
"""
import asyncio

import pytest

import services.cambios as cambios_module
from services.cambios import (
    MAX_CAMBIOS, HistorialCambioError, cargar_cambios, peek_cambio,
    pop_cambio, push_cambio, replace_top_cambio,
)


class FakePendingChangesStore:
    """Une todas las instancias por user_id -- cambios.py crea un store
    nuevo en cada llamada (mismo patrón que el resto de los *_db.py del
    proyecto), así que el fake necesita persistir entre instancias."""
    _datos: dict[str, list] = {}
    _claves: dict[str, set] = {}

    def __init__(self, database_url=None):
        pass

    async def close(self):
        pass

    async def cargar(self, user_id):
        return list(self._datos.get(user_id, []))

    async def push(self, user_id, cambio, idempotency_key=None):
        lista = self._datos.setdefault(user_id, [])
        claves = self._claves.setdefault(user_id, set())
        # Migración 0060: mismo criterio que el UNIQUE INDEX parcial real --
        # una clave ya vista no inserta de nuevo, None siempre suma.
        if idempotency_key is not None and idempotency_key in claves:
            return list(lista)
        lista.append(cambio)
        if idempotency_key is not None:
            claves.add(idempotency_key)
        del lista[:-MAX_CAMBIOS]
        return list(lista)

    async def replace_top(self, user_id, esperado, cambio):
        lista = self._datos.setdefault(user_id, [])
        actual = lista[-1] if lista else None
        if actual != esperado:
            return list(lista), False
        if lista:
            lista[-1] = cambio
        else:
            lista.append(cambio)
        return list(lista), True

    async def pop(self, user_id, esperado):
        lista = self._datos.setdefault(user_id, [])
        actual = lista[-1] if lista else None
        if actual != esperado:
            return list(lista), False
        if lista:
            lista.pop()
        return list(lista), True


@pytest.fixture(autouse=True)
def _fake_store(monkeypatch):
    FakePendingChangesStore._datos = {}
    FakePendingChangesStore._claves = {}
    monkeypatch.setattr(cambios_module, "PendingChangesStore", FakePendingChangesStore)


class FakeSheetsService:
    _detected_movements_user_id = "user-test"


@pytest.fixture
def fake_sheets():
    return FakeSheetsService()


@pytest.fixture
def bot_data(fake_sheets):
    return {"sheets_service": fake_sheets}


class TestCargarCambios:
    def test_sin_historial_devuelve_lista_vacia(self, fake_sheets):
        assert asyncio.run(cargar_cambios(fake_sheets)) == []

    def test_lee_lo_ya_guardado(self, bot_data, fake_sheets):
        asyncio.run(push_cambio(bot_data, {"tipo": "gasto", "monto": 100}))
        assert asyncio.run(cargar_cambios(fake_sheets)) == [{"tipo": "gasto", "monto": 100}]


class TestPushCambio:
    def test_agrega_a_bot_data(self, bot_data):
        asyncio.run(push_cambio(bot_data, {"tipo": "gasto"}))
        assert bot_data["cambios"] == [{"tipo": "gasto"}]

    def test_respeta_max_cambios(self, bot_data):
        for i in range(MAX_CAMBIOS + 3):
            asyncio.run(push_cambio(bot_data, {"n": i}))
        assert len(bot_data["cambios"]) == MAX_CAMBIOS
        # Se quedan los últimos MAX_CAMBIOS, no los primeros.
        assert bot_data["cambios"][-1]["n"] == MAX_CAMBIOS + 2

    def test_grupo_se_taggea_en_el_cambio(self, bot_data):
        asyncio.run(push_cambio(bot_data, {"tipo": "diccionario"}, grupo="g1"))
        asyncio.run(push_cambio(bot_data, {"tipo": "gasto"}, grupo="g1"))
        assert bot_data["cambios"][0]["_grupo"] == "g1"
        assert bot_data["cambios"][1]["_grupo"] == "g1"

    def test_sin_grupo_no_agrega_la_clave(self, bot_data):
        asyncio.run(push_cambio(bot_data, {"tipo": "gasto"}))
        assert "_grupo" not in bot_data["cambios"][0]

    def test_persiste_en_la_base(self, bot_data, fake_sheets):
        asyncio.run(push_cambio(bot_data, {"tipo": "gasto"}))
        assert asyncio.run(cargar_cambios(fake_sheets)) == [{"tipo": "gasto"}]

    # Migración 0060 (auditoría 16-sep-26): idempotency_key permite
    # reintentar push_cambio sin duplicar la entrada -- lo usa
    # aceptar_movimiento para no depender de un flag local (insertado) que
    # no distingue "reintento tras falla parcial" de "ya se procesó todo".
    def test_idempotency_key_repetida_no_duplica(self, bot_data, fake_sheets):
        asyncio.run(push_cambio(bot_data, {"tipo": "gasto"}, idempotency_key="k1"))
        asyncio.run(push_cambio(bot_data, {"tipo": "gasto"}, idempotency_key="k1"))
        assert asyncio.run(cargar_cambios(fake_sheets)) == [{"tipo": "gasto"}]
        assert bot_data["cambios"] == [{"tipo": "gasto"}]

    def test_sin_idempotency_key_conserva_semantica_historica(self, bot_data, fake_sheets):
        asyncio.run(push_cambio(bot_data, {"tipo": "gasto"}))
        asyncio.run(push_cambio(bot_data, {"tipo": "gasto"}))
        assert asyncio.run(cargar_cambios(fake_sheets)) == [{"tipo": "gasto"}, {"tipo": "gasto"}]

    def test_cache_no_avanza_si_el_push_a_postgres_falla(self, bot_data, fake_sheets, monkeypatch):
        # Auditoría 16-sep-26: antes bot_data["cambios"] se sumaba en
        # memoria ANTES de escribir a Postgres -- un push fallido dejaba el
        # cache creyendo que existía una entrada nunca persistida.
        async def push_roto(self, user_id, cambio, idempotency_key=None):
            raise RuntimeError("Postgres caído (simulado)")
        monkeypatch.setattr(FakePendingChangesStore, "push", push_roto)

        with pytest.raises(RuntimeError):
            asyncio.run(push_cambio(bot_data, {"tipo": "gasto"}))

        assert bot_data.get("cambios", []) == []


class TestReplaceTopCambio:
    def test_reemplaza_el_ultimo(self, bot_data):
        asyncio.run(push_cambio(bot_data, {"n": 1}))
        asyncio.run(push_cambio(bot_data, {"n": 2}))
        asyncio.run(replace_top_cambio(bot_data, {"n": "nuevo"}))
        assert bot_data["cambios"] == [{"n": 1}, {"n": "nuevo"}]

    def test_agrega_si_no_habia_nada(self, bot_data):
        asyncio.run(replace_top_cambio(bot_data, {"n": 1}))
        assert bot_data["cambios"] == [{"n": 1}]

    def test_aborta_y_refresca_cache_si_el_tope_real_cambio(self, bot_data, fake_sheets):
        viejo = {"n": "viejo"}
        nuevo = {"n": "webapp"}
        asyncio.run(push_cambio(bot_data, viejo))
        # Simula que otro proceso (la webapp) pusheó un cambio más,
        # directo contra el "store" -- sin pasar por este bot_data.
        FakePendingChangesStore._datos["user-test"].append(nuevo)

        with pytest.raises(HistorialCambioError):
            asyncio.run(replace_top_cambio(bot_data, {"n": "editado"}, esperado=viejo))

        assert bot_data["cambios"] == [viejo, nuevo]
        assert asyncio.run(cargar_cambios(fake_sheets)) == [viejo, nuevo]


class TestPeekCambio:
    def test_devuelve_el_ultimo_sin_sacarlo(self):
        bot_data = {"cambios": [{"n": 1}, {"n": 2}]}
        assert peek_cambio(bot_data) == {"n": 2}
        assert len(bot_data["cambios"]) == 2

    def test_lista_vacia_devuelve_none(self):
        assert peek_cambio({}) is None


class TestPopCambio:
    def test_saca_y_devuelve_el_ultimo(self, bot_data):
        asyncio.run(push_cambio(bot_data, {"n": 1}))
        asyncio.run(push_cambio(bot_data, {"n": 2}))
        assert asyncio.run(pop_cambio(bot_data)) == {"n": 2}
        assert bot_data["cambios"] == [{"n": 1}]

    def test_lista_vacia_devuelve_none(self, bot_data):
        assert asyncio.run(pop_cambio(bot_data)) is None

    def test_persiste_el_pop_en_la_base(self, bot_data, fake_sheets):
        asyncio.run(push_cambio(bot_data, {"n": 1}))
        asyncio.run(push_cambio(bot_data, {"n": 2}))
        asyncio.run(pop_cambio(bot_data))
        assert asyncio.run(cargar_cambios(fake_sheets)) == [{"n": 1}]

    def test_aborta_y_refresca_cache_si_el_tope_real_cambio(self, bot_data, fake_sheets):
        viejo = {"n": "viejo"}
        nuevo = {"n": "webapp"}
        asyncio.run(push_cambio(bot_data, viejo))
        FakePendingChangesStore._datos["user-test"].append(nuevo)

        with pytest.raises(HistorialCambioError):
            asyncio.run(pop_cambio(bot_data, esperado=viejo))

        assert bot_data["cambios"] == [viejo, nuevo]
        assert asyncio.run(cargar_cambios(fake_sheets)) == [viejo, nuevo]
