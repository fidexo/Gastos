"""
tests/test_sheets_con_retry.py — services/sheets.py::_con_retry.

_con_retry existía desde antes pero nunca se conectó a ninguna llamada real
a gspread (código muerto) pese a que su propio docstring documenta un
problema real (429 de cuota de Google). Se conectó (jul-26) a decenas de
funciones de Sheets, incluido el Diccionario Bot en su momento -- ese caso
puntual se retiró el 8-sep-26 junto con el resto del espejo de escritura
del Diccionario Bot (ver services/personal_data_mirror.py).

Correr: pytest tests/ -v
"""
from unittest.mock import patch

from gspread.exceptions import APIError

from services.sheets import _con_retry


def _error_429():
    class _FakeResponse:
        def json(self):
            return {"error": {"code": 429, "message": "Quota exceeded"}}
    return APIError(_FakeResponse())


class TestConRetry:
    def test_devuelve_el_resultado_si_no_hay_error(self):
        assert _con_retry(lambda: 42) == 42

    def test_reintenta_ante_429_y_despues_funciona(self):
        llamadas = {"n": 0}

        def fn():
            llamadas["n"] += 1
            if llamadas["n"] < 3:
                raise _error_429()
            return "ok"

        with patch("time.sleep"):
            assert _con_retry(fn) == "ok"
        assert llamadas["n"] == 3

    def test_agota_intentos_y_relanza(self):
        def fn():
            raise _error_429()

        with patch("time.sleep"):
            try:
                _con_retry(fn, intentos=2)
                assert False, "debería haber relanzado"
            except APIError:
                pass

    def test_error_no_429_no_reintenta(self):
        llamadas = {"n": 0}

        class _FakeResponseOtro:
            def json(self):
                return {"error": {"code": 500, "message": "Server error"}}

        def fn():
            llamadas["n"] += 1
            raise APIError(_FakeResponseOtro())

        try:
            _con_retry(fn)
            assert False, "debería haber relanzado"
        except APIError:
            pass
        assert llamadas["n"] == 1  # sin reintentos: no es 429
