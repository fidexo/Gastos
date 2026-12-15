"""
tests/test_bcra.py — BCRAService, con requests.get mockeado (sin red real).

Regresión real (jul-26): BCRA_API_BASE apuntaba a la v1 de la API de
"monetarias" del BCRA, deprecada (HTTP 410 "Método...ha sido deprecado").
El job diario sync_bcra_job (services/scheduler.py, 08:00hs) venía fallando
en silencio hace quién sabe cuánto — solo un logger.warning, sin aviso a
Martin, así que "Inflación mensual" nunca se escribía en RESUMEN. Se
verificó en vivo contra la v4.0 real y se corrigió endpoint + parseo (la
v4.0 anida los datos bajo results[].detalle[], antes 'results' era la lista
de {fecha,valor} directamente).

Estos tests mockean requests.get para no depender de la red/disponibilidad
del BCRA en CI, pero fijan el schema real ya confirmado en vivo.

Correr: pytest tests/ -v
"""
from unittest.mock import patch, MagicMock

from services.bcra import BCRAService, BCRA_API_BASE, BCRA_ID_INFLACION_MENSUAL

svc = BCRAService()


def _mock_response(json_data, status_ok=True):
    resp = MagicMock()
    resp.json.return_value = json_data
    if status_ok:
        resp.raise_for_status.return_value = None
    else:
        import requests
        resp.raise_for_status.side_effect = requests.HTTPError("410 Gone")
    return resp


class TestSyncDolar:
    def test_dolar_oficial_lee_venta(self):
        with patch("services.bcra.requests.get") as mock_get:
            mock_get.return_value = _mock_response(
                {"moneda": "USD", "casa": "oficial", "compra": 1460, "venta": 1510})
            assert svc._sync_dolar("oficial") == 1510.0

    def test_url_incluye_el_tipo(self):
        with patch("services.bcra.requests.get") as mock_get:
            mock_get.return_value = _mock_response({"venta": 1550})
            svc._sync_dolar("blue")
            url_llamada = mock_get.call_args[0][0]
            assert url_llamada.endswith("/dolares/blue")

    def test_dolar_mep_usa_el_endpoint_bolsa(self):
        # DolarAPI expone el MEP bajo el nombre "bolsa" (mismo dólar).
        with patch("services.bcra.requests.get") as mock_get:
            mock_get.return_value = _mock_response({"venta": 1521.9})
            svc._sync_dolar("bolsa")
            url_llamada = mock_get.call_args[0][0]
            assert url_llamada.endswith("/dolares/bolsa")

    def test_dolar_mep_async_lee_venta(self):
        import asyncio
        with patch("services.bcra.requests.get") as mock_get:
            mock_get.return_value = _mock_response({"venta": 1521.9})
            assert asyncio.run(svc.dolar_mep()) == 1521.9


class TestSyncInflacionMensual:
    def test_endpoint_apunta_a_v4(self):
        # Regresión directa del bug: v1/v2.0/v3.0 devuelven 410 hoy.
        assert BCRA_API_BASE == "https://api.bcra.gob.ar/estadisticas/v4.0/monetarias"

    def test_parsea_respuesta_real_v4(self):
        # Forma real de la respuesta v4.0, confirmada en vivo (jul-26):
        # anidada bajo results[].detalle[], no una lista plana.
        respuesta_v4 = {
            "status": 200,
            "metadata": {"resultset": {"count": 2, "offset": 0, "limit": 1000}},
            "results": [
                {"idVariable": 27, "detalle": [
                    {"fecha": "2026-06-30", "valor": 1.9},
                    {"fecha": "2026-05-31", "valor": 2.1},
                ]},
            ],
        }
        with patch("services.bcra.requests.get") as mock_get:
            mock_get.return_value = _mock_response(respuesta_v4)
            out = svc._sync_inflacion_mensual("2026-05-01", "2026-07-23")
        assert out == [("2026-06-30", 1.9), ("2026-05-31", 2.1)]

    def test_desde_hasta_van_como_query_params_no_en_el_path(self):
        # La v1 vieja los ponía en el path (.../27/desde/hasta) — la v4.0
        # los toma como query params sobre .../monetarias/27.
        with patch("services.bcra.requests.get") as mock_get:
            mock_get.return_value = _mock_response({"results": []})
            svc._sync_inflacion_mensual("2026-05-01", "2026-07-23")
        _, kwargs = mock_get.call_args
        assert kwargs["params"] == {"desde": "2026-05-01", "hasta": "2026-07-23"}
        url_llamada = mock_get.call_args[0][0]
        assert url_llamada == f"{BCRA_API_BASE}/{BCRA_ID_INFLACION_MENSUAL}"
        assert "2026-05-01" not in url_llamada  # no debe ir en el path

    def test_resultado_vacio_no_rompe(self):
        with patch("services.bcra.requests.get") as mock_get:
            mock_get.return_value = _mock_response({"results": []})
            assert svc._sync_inflacion_mensual("2026-05-01", "2026-07-23") == []

    def test_endpoint_deprecado_propaga_el_error(self):
        # Si el BCRA deprecara la v4.0 mañana (como ya pasó con v1/v2/v3),
        # raise_for_status debe propagar — nunca devolver datos truchos.
        import requests
        with patch("services.bcra.requests.get") as mock_get:
            mock_get.return_value = _mock_response({}, status_ok=False)
            try:
                svc._sync_inflacion_mensual("2026-05-01", "2026-07-23")
                assert False, "debería haber propagado el HTTPError"
            except requests.HTTPError:
                pass
