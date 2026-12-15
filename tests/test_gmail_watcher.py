"""
tests/test_gmail_watcher.py — services/gmail_watcher.py::_paginar_y_extraer.

Bug real (1-sep-26, hallado por Codex): si listar mensajes fallaba (401,
quota, red), _paginar_y_extraer atrapaba la excepción y devolvía [] --
indistinguible de "no hay mails nuevos". Se dejaba de detectar TODO (BNA y
Santander) para ese usuario, sin ningún aviso, silenciado en un log.
Corregido: ahora propaga ConexionGmailRota en vez de tragarse el error.

Correr: pytest tests/ -v
"""
from unittest.mock import MagicMock

import pytest

from datetime import date

from services.gmail_watcher import ConexionGmailRota, _paginar_y_extraer, corregir_anio_mail


def _http_error(status: int, razon: str = ""):
    from googleapiclient.errors import HttpError
    resp = MagicMock(status=status, reason=razon)
    return HttpError(resp, f'{{"error": {{"errors": [{{"reason": "{razon}"}}]}}}}'.encode())


def _service_que_falla_al_listar(error=None):
    service = MagicMock()
    service.users.return_value.messages.return_value.list.return_value.execute.side_effect = (
        error or _http_error(401, "authError"))
    return service


def _service_con_mensajes(ids: list[str]):
    service = MagicMock()
    lista = service.users.return_value.messages.return_value.list.return_value
    lista.execute.return_value = {"messages": [{"id": i} for i in ids]}
    obtener = service.users.return_value.messages.return_value.get.return_value
    obtener.execute.return_value = {
        "payload": {"headers": [{"name": "From", "value": "x@x.com"}, {"name": "Subject", "value": "asunto"}]},
    }
    return service


class TestPaginarYExtraer:
    def test_falla_al_listar_propaga_conexion_rota_en_vez_de_devolver_vacio(self):
        service = _service_que_falla_al_listar()

        with pytest.raises(ConexionGmailRota):
            _paginar_y_extraer(service, vistos=set(), query="from:banco")

    def test_permiso_revocado_o_refresh_muerto_es_conexion_rota(self):
        from google.auth.exceptions import RefreshError
        for error in (_http_error(403, "insufficientPermissions"), RefreshError("invalid_grant")):
            with pytest.raises(ConexionGmailRota):
                _paginar_y_extraer(_service_que_falla_al_listar(error), vistos=set(), query="q")

    def test_falla_momentanea_no_marca_conexion_rota(self):
        # Incidente 30-nov-26 (MP): una falla puntual desconectaba la cuenta.
        from services.gmail_watcher import ErrorTransitorioGmail
        for error in (_http_error(503, "backendError"), _http_error(403, "userRateLimitExceeded"),
                      _http_error(429, "rateLimitExceeded"), TimeoutError("red")):
            with pytest.raises(ErrorTransitorioGmail):
                _paginar_y_extraer(_service_que_falla_al_listar(error), vistos=set(), query="q")

    def test_lista_ok_devuelve_los_mensajes_no_vistos(self):
        service = _service_con_mensajes(["m1", "m2"])

        resultados = _paginar_y_extraer(service, vistos={"m1"}, query="from:banco")

        assert len(resultados) == 1
        assert resultados[0][0] == "m2"

    def test_fallo_al_leer_UN_mensaje_no_frena_a_los_demas(self):
        # A diferencia del listado (falla sistémica), un mensaje puntual
        # que no se puede leer es aislado -- se saltea ese, los demás siguen.
        service = _service_con_mensajes(["m1", "m2"])
        obtener = service.users.return_value.messages.return_value.get
        obtener.return_value.execute.side_effect = [
            RuntimeError("boom"),
            {"payload": {"headers": [{"name": "From", "value": "x@x.com"}, {"name": "Subject", "value": "asunto"}]}},
        ]

        resultados = _paginar_y_extraer(service, vistos=set(), query="from:banco")

        assert len(resultados) == 1
        assert resultados[0][0] == "m2"


class TestCorregirAnioMail:
    """Bug real (4-sep-26): BNA a veces manda el año de la transacción mal
    (año - 1) en el cuerpo del mail, aunque el mail llegó dentro de la
    ventana de búsqueda de 30 días -- confirmado en Postgres, 7 movimientos
    con occurred_on de 2025 recién detectados en ago/sep-26."""

    HOY = date(2026, 9, 4)

    def test_fecha_con_anio_mal_se_corrige_sumando_un_anio(self):
        assert corregir_anio_mail("03/09/2025", self.HOY) == "03/09/2026"

    def test_fecha_reciente_correcta_no_se_toca(self):
        assert corregir_anio_mail("03/09/2026", self.HOY) == "03/09/2026"
        assert corregir_anio_mail("20/08/2026", self.HOY) == "20/08/2026"

    def test_vacio_o_formato_invalido_no_rompe(self):
        assert corregir_anio_mail("", self.HOY) == ""
        assert corregir_anio_mail("no-fecha", self.HOY) == "no-fecha"

    def test_fecha_realmente_vieja_no_se_corrige_al_no_caer_en_rango(self):
        # +1 año tampoco la deja dentro de la ventana razonable -- no es
        # el bug conocido, se deja como vino.
        assert corregir_anio_mail("01/01/2024", self.HOY) == "01/01/2024"
