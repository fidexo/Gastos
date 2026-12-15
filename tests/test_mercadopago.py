"""
tests/test_mercadopago.py — MercadoPagoService.clasificar_movimiento +
Mercado Pago Connect (OAuth, jul-30, Fase A del rediseño de conexiones de
Dani).

clasificar_movimiento decide si un movimiento de MP es transferencia
recibida/enviada, gasto, o se ignora (fondeo/inversión propia) — nunca tuvo
test propio pese a ser plata real. Función pura: no llama a la API, solo
interpreta un dict ya obtenido.

intercambiar_code/refrescar_token son el flujo OAuth real para que un
usuario secundario de la webapp (ej. Dani) conecte SU PROPIA cuenta de MP
sin que Martin le genere un access_token a mano.

Correr: pytest tests/ -v
"""
import asyncio
from unittest.mock import patch

import services.mercadopago as mp_module
from services.mercadopago import MercadoPagoService, MI_USER_ID

svc = MercadoPagoService()


class TestClasificarMovimiento:
    def test_transferencia_recibida(self):
        pago = {"operation_type": "money_transfer",
                 "collector_id": MI_USER_ID, "payer_id": "999999"}
        assert svc.clasificar_movimiento(pago) == "recibida"

    def test_transferencia_entre_mis_propias_cuentas_se_ignora(self):
        pago = {"operation_type": "money_transfer",
                 "collector_id": MI_USER_ID, "payer_id": MI_USER_ID}
        assert svc.clasificar_movimiento(pago) == "ignorar"

    def test_transferencia_enviada_sin_datos_de_tercero(self):
        # La API no expone el tercero (todo null) cuando sos vos el que envía.
        pago = {"operation_type": "money_transfer", "collector_id": None, "payer_id": None}
        assert svc.clasificar_movimiento(pago) == "enviada"

    def test_transferencia_enviada_con_tercero_como_collector(self):
        pago = {"operation_type": "money_transfer",
                 "collector_id": "999999", "payer_id": MI_USER_ID}
        assert svc.clasificar_movimiento(pago) == "enviada"

    def test_fondeo_banco_a_mp_se_ignora(self):
        assert svc.clasificar_movimiento({"operation_type": "account_fund"}) == "ignorar"

    def test_transferencia_por_cvu_alias_se_notifica_como_recibida(self):
        # Bug real (jul-30): un tercero transfiriéndote a tu alias/CVU y vos
        # mismo fondeando tu cuenta desde tu banco quedan indistinguibles
        # para la API (mismo operation_type=account_fund, payer=tus propios
        # datos en los dos casos) -- payment_method_id="cvu" es el caso
        # ambiguo, se prefiere notificar (Cargar/Ignorar) antes que perder
        # en silencio una transferencia real (pasó con $250.000 reales).
        pago = {"operation_type": "account_fund", "payment_method_id": "cvu"}
        assert svc.clasificar_movimiento(pago) == "recibida"

    def test_debin_transfer_sigue_siendo_fondeo_propio_real(self):
        # Débito Inmediato: vos mismo tirando de tu banco dentro de la app
        # de MP -- a diferencia de "cvu", este SÍ es inequívocamente tu
        # propia plata, sigue ignorándose.
        pago = {"operation_type": "account_fund", "payment_method_id": "debin_transfer"}
        assert svc.clasificar_movimiento(pago) == "ignorar"

    def test_inversion_se_ignora(self):
        assert svc.clasificar_movimiento({"operation_type": "investment"}) == "ignorar"

    def test_consumo_regular_es_gasto(self):
        assert svc.clasificar_movimiento({"operation_type": "regular_payment"}) == "gasto"

    def test_operation_type_desconocido_cae_a_gasto(self):
        assert svc.clasificar_movimiento({"operation_type": "algo_nuevo_de_mp"}) == "gasto"

    def test_dict_vacio_no_rompe(self):
        assert svc.clasificar_movimiento({}) == "gasto"


class TestRemitenteTransferencia:
    def test_devuelve_email_cuando_payer_es_distinto_del_collector(self):
        pago = {"collector_id": MI_USER_ID, "payer_id": "999999", "payer_email": "tercero@x.com"}
        assert MercadoPagoService.remitente_transferencia(pago) == "tercero@x.com"

    def test_devuelve_none_cuando_payer_es_igual_al_collector(self):
        # Caso "recibida" por CVU/alias: la API pone tus propios datos como
        # payer, no los del remitente real -- mostrar ese email como si
        # fuera el remitente sería directamente incorrecto.
        pago = {"collector_id": MI_USER_ID, "payer_id": MI_USER_ID, "payer_email": "yo@x.com"}
        assert MercadoPagoService.remitente_transferencia(pago) is None

    def test_devuelve_none_sin_payer_id(self):
        assert MercadoPagoService.remitente_transferencia({"payer_email": "algo@x.com"}) is None


class TestMiUserIdPorInstancia:
    """Un usuario secundario conectado por OAuth (Dani) tiene SU PROPIO
    user_id de MP -- si clasificar_movimiento comparara siempre contra
    MI_USER_ID (el de Martin), todos sus movimientos quedarían mal
    clasificados (nunca matchean su propio collector/payer id)."""

    def test_usa_el_mi_user_id_pasado_al_constructor(self):
        svc_dani = MercadoPagoService(access_token="tok-dani", mi_user_id="555555")
        pago = {"operation_type": "money_transfer", "collector_id": "555555", "payer_id": "999999"}
        assert svc_dani.clasificar_movimiento(pago) == "recibida"

    def test_sin_mi_user_id_usa_el_default_de_martin(self):
        svc_default = MercadoPagoService(access_token="tok-martin")
        assert svc_default.mi_user_id == MI_USER_ID

    def test_sin_access_token_usa_el_de_config(self):
        svc_default = MercadoPagoService()
        assert svc_default.token == mp_module.MP_ACCESS_TOKEN


class _FakeResponse:
    def __init__(self, json_data, status_code=200):
        self._json = json_data
        self.status_code = status_code

    def json(self):
        return self._json

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _FakeAsyncClient:
    """Reemplaza httpx.AsyncClient() en los tests -- no hay librería de
    mocking de httpx en este proyecto, se fakea el context manager async
    a mano (mismo espíritu que los MagicMock de sesión de requests en
    tests/test_splitwise_crear_pago.py)."""
    ultima_instancia = None

    def __init__(self, response):
        self._response = response
        self.post_calls = []
        _FakeAsyncClient.ultima_instancia = self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, data=None):
        self.post_calls.append((url, data))
        return self._response


class TestIntercambiarCode:
    def test_arma_el_payload_correcto_y_devuelve_los_tokens(self):
        respuesta = _FakeResponse({"access_token": "tok-nuevo", "refresh_token": "ref-nuevo",
                                    "expires_in": 15552000, "user_id": 12345678})
        fake_client = _FakeAsyncClient(respuesta)
        with patch.object(mp_module.httpx, "AsyncClient", lambda **kwargs: fake_client):
            resultado = asyncio.run(MercadoPagoService.intercambiar_code("el-code", "https://x/callback"))

        assert resultado["access_token"] == "tok-nuevo"
        assert resultado["user_id"] == 12345678
        url, data = fake_client.post_calls[0]
        assert url == mp_module.API_OAUTH_TOKEN
        assert data["grant_type"] == "authorization_code"
        assert data["code"] == "el-code"
        assert data["redirect_uri"] == "https://x/callback"

    def test_error_de_mp_tira_excepcion(self):
        respuesta = _FakeResponse({"error": "invalid_grant"}, status_code=400)
        fake_client = _FakeAsyncClient(respuesta)
        with patch.object(mp_module.httpx, "AsyncClient", lambda **kwargs: fake_client):
            try:
                asyncio.run(MercadoPagoService.intercambiar_code("code-vencido", "https://x/callback"))
                assert False, "debería haber tirado"
            except RuntimeError:
                pass


class TestRefrescarToken:
    def test_arma_el_payload_correcto_y_devuelve_los_tokens(self):
        respuesta = _FakeResponse({"access_token": "tok-refrescado", "refresh_token": "ref-refrescado"})
        fake_client = _FakeAsyncClient(respuesta)
        with patch.object(mp_module.httpx, "AsyncClient", lambda **kwargs: fake_client):
            resultado = asyncio.run(MercadoPagoService.refrescar_token("ref-viejo"))

        assert resultado["access_token"] == "tok-refrescado"
        url, data = fake_client.post_calls[0]
        assert data["grant_type"] == "refresh_token"
        assert data["refresh_token"] == "ref-viejo"


class TestUltimosPagosErrores:
    """Incidente 30-nov-26: un 504 de MP marcó rota la conexión de Dani.
    Sólo 401/403 significan token inválido; lo demás es momentáneo."""

    def _correr(self, handler):
        import httpx
        cliente_real = httpx.AsyncClient
        fabrica = lambda **kw: cliente_real(transport=httpx.MockTransport(handler), **kw)
        with patch.object(mp_module.httpx, "AsyncClient", fabrica):
            return asyncio.run(MercadoPagoService(access_token="tok").ultimos_pagos(5))

    def test_401_y_403_devuelven_none_token_invalido(self):
        import httpx
        for status in (401, 403):
            assert self._correr(lambda req, s=status: httpx.Response(s)) is None

    def test_504_429_y_red_son_momentaneos(self):
        import httpx
        import pytest
        from services.mercadopago import ErrorTransitorioMP

        def red_caida(req):
            raise httpx.ConnectError("sin red")

        for handler in (lambda req: httpx.Response(504), lambda req: httpx.Response(429), red_caida):
            with pytest.raises(ErrorTransitorioMP):
                self._correr(handler)

    def test_200_sin_resultados_es_lista_vacia(self):
        import httpx
        assert self._correr(lambda req: httpx.Response(200, json={"results": []})) == []
