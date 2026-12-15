from starlette.requests import Request

from webapp.backend.client_ip import ip_cliente


def _request(*, xff=None, client=("127.0.0.1", 1234)):
    headers = [] if xff is None else [(b"x-forwarded-for", xff.encode())]
    return Request({"type": "http", "headers": headers, "client": client})


def test_fuera_de_cloud_run_usa_el_peer_directo(monkeypatch):
    monkeypatch.delenv("K_SERVICE", raising=False)

    assert ip_cliente(_request(xff="1.2.3.4", client=("10.0.0.8", 9))) == "10.0.0.8"


def test_cloud_run_ignora_prefijos_xff_controlados_por_cliente(monkeypatch):
    monkeypatch.setenv("K_SERVICE", "fincheck")

    assert ip_cliente(_request(xff="1.2.3.4, 203.0.113.8, 35.191.0.1")) == "203.0.113.8"


def test_cloud_run_falla_cerrado_si_la_cadena_no_es_valida(monkeypatch):
    monkeypatch.setenv("K_SERVICE", "fincheck")

    assert ip_cliente(_request(xff="valor-inventado")) == "proxy-desconocido"
