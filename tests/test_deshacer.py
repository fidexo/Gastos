"""
tests/test_deshacer.py — services/undo.py::_revertir_un_paso.

La lógica de agrupar cambios consecutivos del mismo "_grupo" como un solo
paso de /deshacer nunca tuvo test propio, pese a ser control de flujo no
trivial (loop con múltiples condiciones de corte) sobre el historial real
de cambios reversibles. _revertir_cambio se mockea (async) para aislar el
loop de agrupamiento de cualquier escritura real a Sheets.

push_cambio/pop_cambio son async (hablan contra Postgres vía
services/pending_changes_db.py, ver services/cambios.py) -- se reemplaza
PendingChangesStore por un fake en memoria (nunca toca Postgres real) y
cada test corre su coroutine a mano con asyncio.run() (sin pytest-asyncio,
no es dependencia del proyecto).

Correr: pytest tests/ -v
"""
import asyncio
from unittest.mock import AsyncMock, patch

import pytest

import services.cambios as cambios_module
from services.cambios import MAX_CAMBIOS, push_cambio
from services.undo import _revertir_un_paso
from services.undo import _revertir_cambio


class FakePendingChangesStore:
    """Une todas las instancias por user_id -- mismo motivo que en
    tests/test_cambios.py."""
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


def _bot_data():
    return {"sheets_service": FakeSheetsService()}


class _FakeContext:
    """Simula ContextTypes.DEFAULT_TYPE lo mínimo que necesita _revertir_un_paso."""
    def __init__(self, bot_data):
        self.bot_data = bot_data


class _FakeSheetsUndoActor:
    async def encontrar_fila_gasto(self, hoja, descripcion, monto):
        return 7

    async def encontrar_fila_mail_bna(self, descripcion, monto, hoja):
        return 9

    async def marcar_papelera(self, hoja, fila, columna_inicio):
        return None


class _FakeUndoStore:
    ids = []

    def __init__(self, _database_url):
        pass

    async def marcar_papelera_por_id(self, _user_id, transaction_id):
        type(self).ids.append(transaction_id)
        return True

    async def close(self):
        pass


def test_actor_email_llega_al_store_postgres_al_deshacer_gasto_y_mail():
    """Self-check del contrato productor -> historial -> undo Postgres."""
    async def escenario():
        actor = "martin@example.com"
        context = _FakeContext({"sheets_service": _FakeSheetsUndoActor()})
        gasto = {
            "tipo": "gasto_bot", "hoja": "GASTOS BOT",
            "descripcion": "Kiosco", "monto": 5000, "actor_email": actor,
            "transaction_id": "tx-gasto",
        }
        mail = {
            "tipo": "mail_bna", "hoja": "MAILS_BNA",
            "descripcion": "Cabify", "monto": 4500, "actor_email": actor,
            "transaction_id": "tx-mail",
        }
        _FakeUndoStore.ids = []
        with patch("services.personal_data_db.PersonalDataStore", _FakeUndoStore), \
                patch("services.shared_ledger_db.resolver_actor_user_id", return_value="user-id"), \
                patch("services.cambios.revertir_estado_movimiento_asociado", new_callable=AsyncMock):
            ok_gasto, _ = await _revertir_cambio(context, gasto)
            ok_mail, _ = await _revertir_cambio(context, mail)

        assert ok_gasto and ok_mail
        assert _FakeUndoStore.ids == ["tx-gasto", "tx-mail"]

    asyncio.run(escenario())


def test_pila_vacia_no_revierte_nada():
    bot_data = _bot_data()
    with patch("services.undo._revertir_cambio", new_callable=AsyncMock) as mock_rev:
        hechos, error = asyncio.run(_revertir_un_paso(_FakeContext(bot_data)))
    assert hechos == []
    assert error is None
    mock_rev.assert_not_called()


def test_cambio_sin_grupo_revierte_solo_uno():
    bot_data = _bot_data()
    asyncio.run(push_cambio(bot_data, {"tipo": "gasto_bot"}))
    asyncio.run(push_cambio(bot_data, {"tipo": "pago"}))
    with patch("services.undo._revertir_cambio", new_callable=AsyncMock) as mock_rev:
        mock_rev.return_value = (True, "listo")
        hechos, error = asyncio.run(_revertir_un_paso(_FakeContext(bot_data)))
    assert hechos == ["listo"]
    assert error is None
    assert mock_rev.call_count == 1
    # Solo el de arriba (pago) se sacó de la pila; gasto_bot queda.
    assert len(bot_data["cambios"]) == 1
    assert bot_data["cambios"][0]["tipo"] == "gasto_bot"


def test_cache_viejo_aborta_antes_de_revertir_y_se_refresca():
    bot_data = _bot_data()
    viejo = {"tipo": "gasto_bot", "descripcion": "Viejo"}
    nuevo = {"tipo": "pago", "descripcion": "Desde webapp"}
    asyncio.run(push_cambio(bot_data, viejo))
    # Simula que otro proceso (la webapp) pusheó un cambio más, directo
    # contra el "store" -- sin pasar por este bot_data.
    FakePendingChangesStore._datos["user-test"].append(nuevo)

    with patch("services.undo._revertir_cambio", new_callable=AsyncMock) as mock_rev:
        hechos, error = asyncio.run(_revertir_un_paso(_FakeContext(bot_data)))

    assert hechos == []
    assert "historial cambió" in error
    assert bot_data["cambios"] == [viejo, nuevo]
    mock_rev.assert_not_called()


def test_grupo_revierte_todos_los_consecutivos_como_un_paso():
    bot_data = _bot_data()
    asyncio.run(push_cambio(bot_data, {"tipo": "pago"}))  # paso anterior, sin grupo, queda intacto
    asyncio.run(push_cambio(bot_data, {"tipo": "diccionario"}, grupo="g1"))
    asyncio.run(push_cambio(bot_data, {"tipo": "gasto_bot"}, grupo="g1"))  # tope de la pila

    with patch("services.undo._revertir_cambio", new_callable=AsyncMock) as mock_rev:
        mock_rev.return_value = (True, "ok")
        hechos, error = asyncio.run(_revertir_un_paso(_FakeContext(bot_data)))

    assert len(hechos) == 2
    assert error is None
    assert mock_rev.call_count == 2
    # Los dos del grupo "g1" se sacaron; el "pago" sin grupo queda.
    assert len(bot_data["cambios"]) == 1
    assert bot_data["cambios"][0]["tipo"] == "pago"


def test_grupo_no_cruza_a_otro_grupo_distinto():
    bot_data = _bot_data()
    asyncio.run(push_cambio(bot_data, {"tipo": "a"}, grupo="g_viejo"))
    asyncio.run(push_cambio(bot_data, {"tipo": "b"}, grupo="g_nuevo"))
    asyncio.run(push_cambio(bot_data, {"tipo": "c"}, grupo="g_nuevo"))

    with patch("services.undo._revertir_cambio", new_callable=AsyncMock) as mock_rev:
        mock_rev.return_value = (True, "ok")
        hechos, error = asyncio.run(_revertir_un_paso(_FakeContext(bot_data)))

    # Solo revierte el grupo de arriba ("g_nuevo": b y c), no toca "g_viejo".
    assert len(hechos) == 2
    assert len(bot_data["cambios"]) == 1
    assert bot_data["cambios"][0]["tipo"] == "a"


def test_falla_a_mitad_de_grupo_frena_y_no_saca_el_que_fallo():
    bot_data = _bot_data()
    asyncio.run(push_cambio(bot_data, {"tipo": "a"}, grupo="g1"))
    asyncio.run(push_cambio(bot_data, {"tipo": "b"}, grupo="g1"))

    async def _rev(context, cambio):
        if cambio["tipo"] == "b":
            return True, "b revertido"
        return False, "no encontré la fila"

    with patch("services.undo._revertir_cambio", side_effect=_rev):
        hechos, error = asyncio.run(_revertir_un_paso(_FakeContext(bot_data)))

    assert hechos == ["b revertido"]
    assert error == "no encontré la fila"
    # "a" (el que falló) sigue en la pila, no se pierde el registro.
    assert len(bot_data["cambios"]) == 1
    assert bot_data["cambios"][0]["tipo"] == "a"


def test_dos_deshacer_concurrentes_no_revierten_el_mismo_tope():
    async def escenario():
        bot_data = _bot_data()
        bot_data["_lock_deshacer"] = asyncio.Lock()
        await push_cambio(bot_data, {"tipo": "primero"})
        await push_cambio(bot_data, {"tipo": "segundo"})
        vistos = []
        primer_revertido = asyncio.Event()

        async def _rev(context, cambio):
            vistos.append(cambio["tipo"])
            if cambio["tipo"] == "segundo":
                primer_revertido.set()
                await asyncio.sleep(0)
            return True, cambio["tipo"]

        with patch("services.undo._revertir_cambio", side_effect=_rev):
            primera = asyncio.create_task(_revertir_un_paso(_FakeContext(bot_data)))
            await primer_revertido.wait()
            segunda = asyncio.create_task(_revertir_un_paso(_FakeContext(bot_data)))
            resultados = await asyncio.gather(primera, segunda)

        assert resultados == [(["segundo"], None), (["primero"], None)]
        assert vistos == ["segundo", "primero"]
        assert bot_data["cambios"] == []

    asyncio.run(escenario())


def test_pop_falla_tras_reversion_exitosa_no_invita_a_reintentar():
    """B2 (auditoría de arquitectura, 8-sep-26): _revertir_cambio y
    pop_cambio son dos operaciones separadas -- si algo pushea encima del
    tope justo en el medio (ej. otro endpoint aceptando un movimiento a la
    vez), la reversión YA se aplicó pero pop_cambio falla su CAS. El
    mensaje de error NO debe invitar a reintentar (ver deshacer.py): para
    "carga" (Sheets, sin identidad estable) un reintento repetiría la
    reversión y podría pisar una edición ajena más nueva."""
    async def escenario():
        bot_data = _bot_data()
        await push_cambio(bot_data, {"tipo": "gasto_bot", "descripcion": "Kiosco"})

        async def _rev(context, cambio):
            # Simula un push_cambio concurrente de otro request (ej.
            # aceptar_movimiento) colándose ANTES del pop de este paso.
            FakePendingChangesStore._datos["user-test"].append({"tipo": "intruso"})
            return True, "Kiosco eliminado"

        with patch("services.undo._revertir_cambio", side_effect=_rev):
            hechos, error = await _revertir_un_paso(_FakeContext(bot_data))

        assert hechos == ["Kiosco eliminado"]  # la reversión sí se cuenta como hecha
        assert "no repitas" in error.lower()
        assert "volvé a intentarlo" not in error

    asyncio.run(escenario())

    asyncio.run(escenario())
