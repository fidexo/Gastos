from unittest.mock import patch
import threading
import time

from gspread.exceptions import APIError

from services.sheets import SheetsService


def _error_429():
    class FakeResponse:
        def json(self):
            return {"error": {"code": 429, "message": "Quota exceeded"}}

    return APIError(FakeResponse())


class WorksheetFake:
    def __init__(self):
        self.values = [["cabecera"], ["dato"]]
        self.calls = 0

    def get_all_values(self, **kwargs):
        self.calls += 1
        return self.values

    def get(self, rango, **kwargs):
        self.calls += 1
        return self.values


def _service():
    svc = SheetsService("fake-id")
    ws = WorksheetFake()
    svc._get_worksheet = lambda _: ws
    return svc, ws


def test_reutiliza_lectura_y_entrega_copias_independientes():
    svc, ws = _service()

    primero = svc.leer_valores_cacheados("RESUMEN")
    primero[1][0] = "alterado"
    segundo = svc.leer_valores_cacheados("RESUMEN")

    assert ws.calls == 1
    assert segundo[1][0] == "dato"


def test_claves_de_rango_son_independientes():
    svc, ws = _service()

    svc.leer_valores_cacheados("RESUMEN", "A:B")
    svc.leer_valores_cacheados("RESUMEN", "A:C")

    assert ws.calls == 2


def test_invalidar_fuerza_una_lectura_nueva():
    svc, ws = _service()
    svc.leer_valores_cacheados("RESUMEN")

    svc.invalidar_cache_lecturas()
    svc.leer_valores_cacheados("RESUMEN")

    assert ws.calls == 2


def test_usa_stale_si_google_responde_429():
    svc, ws = _service()
    assert svc.leer_valores_cacheados("RESUMEN")[1][0] == "dato"

    ws.get_all_values = lambda **_: (_ for _ in ()).throw(_error_429())
    with patch("services.sheets.time.monotonic", return_value=61):
        svc._lecturas_cache[("values", "RESUMEN", None, None)] = (
            0, [["cabecera"], ["respaldo"]])
        assert svc.leer_valores_cacheados("RESUMEN")[1][0] == "respaldo"


def test_solicitudes_identicas_concurrentes_hacen_una_sola_lectura():
    svc, ws = _service()
    original = ws.get_all_values

    def lento(**kwargs):
        time.sleep(0.02)
        return original(**kwargs)

    ws.get_all_values = lento
    resultados = []
    hilos = [threading.Thread(
        target=lambda: resultados.append(svc.leer_valores_cacheados("RESUMEN")))
        for _ in range(4)]
    for hilo in hilos:
        hilo.start()
    for hilo in hilos:
        hilo.join()

    assert ws.calls == 1
    assert len(resultados) == 4
