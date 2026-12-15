"""
tests/test_scheduler_mp_secundarios.py — SchedulerService.sync_mp_secundarios_job.

Fase B (jul-30) del rediseño de conexiones propias de Dani: job del
scheduler que corre la detección headless de MP (services/
mp_watcher_webapp.py) para cada usuario secundario de USUARIOS_WEBAPP que
tenga una conexión de MP guardada -- sin Telegram, mismo proceso/cadencia
que ya corre gratis para Martin.

Los imports de config/SheetsService/MercadoPagoService/
detectar_movimientos_pendientes son LOCALES dentro del método (ver
services/scheduler.py) -- se monkeypatchea el atributo en el módulo donde
vive cada uno (config.USUARIOS_WEBAPP, services.sheets.SheetsService, etc.),
no en services.scheduler, porque el import fresco de cada corrida los
resuelve ahí.

Correr: pytest tests/ -v
"""
import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock
import httpx
import pytest

import config
import services.mercadopago as mercadopago_module
import services.mp_watcher_webapp as mp_watcher_webapp_module
import services.oauth_connections as oauth_connections_module
import services.sheets as sheets_module
import services.scheduler as scheduler_module
from services.scheduler import SchedulerService

_USUARIOS_REALES = SchedulerService._usuarios_para_watcher


def _http_status_error(status_code: int) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", "https://api.mercadopago.com/oauth/token")
    response = httpx.Response(status_code, request=request)
    return httpx.HTTPStatusError("error", request=request, response=response)


def _svc():
    svc = SchedulerService(MagicMock(), claude_service=MagicMock())
    return svc


@pytest.fixture(autouse=True)
def _puentear_vistos(monkeypatch):
    monkeypatch.setattr(config, "MP_ACCESS_TOKEN", None)
    monkeypatch.setattr(scheduler_module, "resolver_actor_user_id", lambda email: f"user:{email}")
    async def _directo(self, servicio, user_id, detector, *args, **kwargs):
        return await detector(*args, f"{servicio}_temporal.json", **kwargs)
    monkeypatch.setattr(SchedulerService, "_detectar_con_vistos", _directo)

    async def _desde_config(self, servicio):
        return [
            {"email": email, "user_id": cfg.get("spreadsheet_id", f"user:{email}"), **cfg}
            for email, cfg in config.USUARIOS_WEBAPP.items()
            if cfg.get("spreadsheet_id")
        ]
    monkeypatch.setattr(SchedulerService, "_usuarios_para_watcher", _desde_config)
    def _contexto_fake(self, user_id, email):
        if user_id not in self._watcher_contextos:
            self._watcher_contextos[user_id] = sheets_module.SheetsService(user_id)
        return self._watcher_contextos[user_id]
    monkeypatch.setattr(SchedulerService, "_contexto_para_secundario", _contexto_fake)


class TestSyncMpSecundariosJob:
    def test_martin_usa_token_fijo_sin_oauth_y_avisa_por_telegram(self, monkeypatch):
        monkeypatch.setattr(config, "MP_ACCESS_TOKEN", "tok-martin")
        monkeypatch.setattr(config, "USUARIOS_WEBAPP", {})
        sheets = MagicMock()
        sheets.cargar_diccionario_bot = AsyncMock(return_value={"cabify": "Transportes"})
        detectar_mock = AsyncMock(return_value=1)
        monkeypatch.setattr(mp_watcher_webapp_module, "detectar_movimientos_pendientes", detectar_mock)
        svc = SchedulerService(sheets, claude_service=MagicMock())

        asyncio.run(svc.sync_mp_secundarios_job(bot=None))

        detectar_mock.assert_awaited_once()
        args = detectar_mock.await_args.args
        assert args[0].token == "tok-martin"
        assert args[0].mi_user_id == mercadopago_module.MI_USER_ID
        assert args[1] is sheets
        assert args[3] == {"cabify": "Transportes"}
        assert detectar_mock.await_args.kwargs == {"avisar_telegram": True, "baseline_si_no_hay_vistos": True}

    def test_incluye_solo_usuarios_con_conexion_activa(self, monkeypatch):
        esperados = [{"email": "conectado@x.com", "user_id": "uid-conectado"}]
        listar_mock = AsyncMock(return_value=esperados)
        monkeypatch.setattr(oauth_connections_module, "usuarios_con_conexion_activa", listar_mock)
        svc = SchedulerService(MagicMock(), claude_service=MagicMock())

        usuarios = asyncio.run(_USUARIOS_REALES(svc, "mp"))

        assert usuarios == esperados
        listar_mock.assert_awaited_once_with("mp")

    def test_usuario_fuera_de_config_puede_ser_enumerado(self, monkeypatch):
        monkeypatch.setattr(config, "USUARIOS_WEBAPP", {})
        esperados = [{"email": "nuevo@x.com", "user_id": "uid-nuevo"}]
        monkeypatch.setattr(
            oauth_connections_module, "usuarios_con_conexion_activa",
            AsyncMock(return_value=esperados))
        assert asyncio.run(_USUARIOS_REALES(_svc(), "mp")) == esperados

    def test_ignora_usuarios_sin_conexion_de_mp(self, monkeypatch):
        monkeypatch.setattr(config, "USUARIOS_WEBAPP", {"dani@x.com": {"spreadsheet_id": "id1"}})
        fake_sheets = MagicMock()
        fake_sheets.leer_conexion = AsyncMock(return_value=None)
        monkeypatch.setattr(sheets_module, "SheetsService", MagicMock(return_value=fake_sheets))
        detectar_mock = AsyncMock()
        monkeypatch.setattr(mp_watcher_webapp_module, "detectar_movimientos_pendientes", detectar_mock)

        asyncio.run(_svc().sync_mp_secundarios_job(bot=MagicMock()))

        detectar_mock.assert_not_called()

    def test_corre_la_deteccion_cuando_hay_conexion(self, monkeypatch):
        monkeypatch.setattr(config, "USUARIOS_WEBAPP", {"dani@x.com": {"spreadsheet_id": "id1"}})
        fake_sheets = MagicMock()
        fake_sheets.leer_conexion = AsyncMock(return_value={
            "access_token": "tok-vivo", "refresh_token": "ref1",
            "expira": (datetime.now() + timedelta(days=100)).isoformat(),
            "user_id": "999",
        })
        fake_sheets.cargar_diccionario_bot = AsyncMock(return_value={"super": "Supermercado"})
        monkeypatch.setattr(sheets_module, "SheetsService", MagicMock(return_value=fake_sheets))
        refrescar_mock = AsyncMock()
        monkeypatch.setattr(mercadopago_module.MercadoPagoService, "refrescar_token", refrescar_mock)
        detectar_mock = AsyncMock(return_value=3)
        monkeypatch.setattr(mp_watcher_webapp_module, "detectar_movimientos_pendientes", detectar_mock)

        asyncio.run(_svc().sync_mp_secundarios_job(bot=MagicMock()))

        detectar_mock.assert_called_once()
        args = detectar_mock.call_args[0]
        assert args[0].token == "tok-vivo"
        assert args[0].mi_user_id == "999"
        assert args[1] is fake_sheets
        assert args[3] == {"super": "Supermercado"}
        assert args[4] == "mp_temporal.json"
        refrescar_mock.assert_not_called()  # token todavía vigente, no hace falta refrescar

    def test_refresca_el_token_si_esta_por_vencer(self, monkeypatch):
        monkeypatch.setattr(config, "USUARIOS_WEBAPP", {"dani@x.com": {"spreadsheet_id": "id1"}})
        fake_sheets = MagicMock()
        fake_sheets.leer_conexion = AsyncMock(return_value={
            "access_token": "tok-viejo", "refresh_token": "ref-viejo",
            "expira": (datetime.now() + timedelta(days=2)).isoformat(),  # < 7 días
            "user_id": "999",
        })
        fake_sheets.cargar_diccionario_bot = AsyncMock(return_value={})
        fake_sheets.guardar_conexion = AsyncMock()
        monkeypatch.setattr(sheets_module, "SheetsService", MagicMock(return_value=fake_sheets))
        refrescar_mock = AsyncMock(return_value={
            "access_token": "tok-refrescado", "refresh_token": "ref-refrescado", "expires_in": 15552000,
        })
        monkeypatch.setattr(mercadopago_module.MercadoPagoService, "refrescar_token", refrescar_mock)
        detectar_mock = AsyncMock(return_value=0)
        monkeypatch.setattr(mp_watcher_webapp_module, "detectar_movimientos_pendientes", detectar_mock)

        asyncio.run(_svc().sync_mp_secundarios_job(bot=MagicMock()))

        refrescar_mock.assert_called_once_with("ref-viejo")
        fake_sheets.guardar_conexion.assert_called_once()
        guardado = fake_sheets.guardar_conexion.call_args[0]
        assert guardado[0] == "mp"
        assert guardado[1] == "tok-refrescado"
        assert guardado[2] == "ref-refrescado"
        assert fake_sheets.guardar_conexion.call_args.kwargs == {
            "actor_email": "dani@x.com"}
        # el mp_service usado para detectar ya tiene que llevar el token NUEVO
        args = detectar_mock.call_args[0]
        assert args[0].token == "tok-refrescado"

    def test_acepta_expiracion_timezone_aware_de_postgres(self, monkeypatch):
        monkeypatch.setattr(config, "USUARIOS_WEBAPP", {
            "dani@x.com": {"spreadsheet_id": "id1"}})
        fake_sheets = MagicMock()
        fake_sheets.leer_conexion = AsyncMock(return_value={
            "access_token": "tok-vivo", "refresh_token": "ref1",
            "expira": (datetime.now(timezone.utc) + timedelta(days=100)).isoformat(),
            "user_id": "999",
        })
        fake_sheets.cargar_diccionario_bot = AsyncMock(return_value={})
        monkeypatch.setattr(sheets_module, "SheetsService", MagicMock(return_value=fake_sheets))
        refrescar_mock = AsyncMock()
        monkeypatch.setattr(mercadopago_module.MercadoPagoService, "refrescar_token", refrescar_mock)
        detectar_mock = AsyncMock(return_value=0)
        monkeypatch.setattr(mp_watcher_webapp_module, "detectar_movimientos_pendientes", detectar_mock)

        asyncio.run(_svc().sync_mp_secundarios_job(bot=MagicMock()))

        refrescar_mock.assert_not_awaited()
        detectar_mock.assert_awaited_once()

    def test_invalid_grant_marca_reauth_requerido(self, monkeypatch):
        # Mismo mecanismo que Gmail (1-sep-26, pedido de Martin: la alerta
        # de conexión rota tiene que valer para MP también, no solo Gmail).
        monkeypatch.setattr(config, "USUARIOS_WEBAPP", {"dani@x.com": {"spreadsheet_id": "id1"}})
        fake_sheets = MagicMock()
        fake_sheets.leer_conexion = AsyncMock(return_value={
            "access_token": "tok-viejo", "refresh_token": "ref-vencido",
            "expira": (datetime.now() + timedelta(days=2)).isoformat(), "user_id": "999",
        })
        monkeypatch.setattr(sheets_module, "SheetsService", MagicMock(return_value=fake_sheets))
        refrescar_mock = AsyncMock(side_effect=_http_status_error(400))
        monkeypatch.setattr(mercadopago_module.MercadoPagoService, "refrescar_token", refrescar_mock)
        marcar_mock = AsyncMock()
        monkeypatch.setattr(oauth_connections_module, "marcar_conexion_invalida", marcar_mock)
        monkeypatch.setattr(scheduler_module, "avisar_standalone", AsyncMock())
        detectar_mock = AsyncMock()
        monkeypatch.setattr(mp_watcher_webapp_module, "detectar_movimientos_pendientes", detectar_mock)

        asyncio.run(_svc().sync_mp_secundarios_job(bot=MagicMock()))

        marcar_mock.assert_awaited_once_with("mp", "dani@x.com")
        detectar_mock.assert_not_called()

    def test_error_transitorio_no_marca_reauth_requerido(self, monkeypatch):
        monkeypatch.setattr(config, "USUARIOS_WEBAPP", {"dani@x.com": {"spreadsheet_id": "id1"}})
        fake_sheets = MagicMock()
        fake_sheets.leer_conexion = AsyncMock(return_value={
            "access_token": "tok-viejo", "refresh_token": "ref1",
            "expira": (datetime.now() + timedelta(days=2)).isoformat(), "user_id": "999",
        })
        monkeypatch.setattr(sheets_module, "SheetsService", MagicMock(return_value=fake_sheets))
        refrescar_mock = AsyncMock(side_effect=_http_status_error(503))
        monkeypatch.setattr(mercadopago_module.MercadoPagoService, "refrescar_token", refrescar_mock)
        marcar_mock = AsyncMock()
        monkeypatch.setattr(oauth_connections_module, "marcar_conexion_invalida", marcar_mock)
        detectar_mock = AsyncMock()
        monkeypatch.setattr(mp_watcher_webapp_module, "detectar_movimientos_pendientes", detectar_mock)

        asyncio.run(_svc().sync_mp_secundarios_job(bot=MagicMock()))

        marcar_mock.assert_not_awaited()
        detectar_mock.assert_not_called()

    def test_falla_real_de_la_api_de_mp_marca_reauth_requerido(self, monkeypatch):
        # Bug real (1-sep-26, hallado por Codex): a diferencia de un error
        # de OAuth/Sheets (que cae en el except genérico, solo log), una
        # falla real de la API de MP al listar pagos (ConexionMPRota)
        # quedaba indistinguible de esa misma categoría -- ahora se marca
        # reauth_required igual que un refresh_token inválido.
        monkeypatch.setattr(config, "USUARIOS_WEBAPP", {"dani@x.com": {"spreadsheet_id": "id1"}})
        fake_sheets = MagicMock()
        fake_sheets.leer_conexion = AsyncMock(return_value={
            "access_token": "tok-vivo", "refresh_token": "ref1",
            "expira": (datetime.now() + timedelta(days=100)).isoformat(), "user_id": "999",
        })
        fake_sheets.cargar_diccionario_bot = AsyncMock(return_value={})
        monkeypatch.setattr(sheets_module, "SheetsService", MagicMock(return_value=fake_sheets))
        refrescar_mock = AsyncMock()
        monkeypatch.setattr(mercadopago_module.MercadoPagoService, "refrescar_token", refrescar_mock)
        from services.mp_watcher_webapp import ConexionMPRota
        detectar_mock = AsyncMock(side_effect=ConexionMPRota("boom"))
        monkeypatch.setattr(mp_watcher_webapp_module, "detectar_movimientos_pendientes", detectar_mock)
        marcar_mock = AsyncMock()
        monkeypatch.setattr(oauth_connections_module, "marcar_conexion_invalida", marcar_mock)
        monkeypatch.setattr(scheduler_module, "avisar_standalone", AsyncMock())

        asyncio.run(_svc().sync_mp_secundarios_job(bot=MagicMock()))

        marcar_mock.assert_awaited_once_with("mp", "dani@x.com")

    def test_falla_momentanea_de_mp_no_marca_reauth(self, monkeypatch):
        # Incidente 30-nov-26: un 504 de MP dejó desconectada a Dani.
        monkeypatch.setattr(config, "USUARIOS_WEBAPP", {"dani@x.com": {"spreadsheet_id": "id1"}})
        fake_sheets = MagicMock()
        fake_sheets.leer_conexion = AsyncMock(return_value={
            "access_token": "tok-vivo", "refresh_token": "ref1",
            "expira": (datetime.now() + timedelta(days=100)).isoformat(), "user_id": "999",
        })
        fake_sheets.cargar_diccionario_bot = AsyncMock(return_value={})
        monkeypatch.setattr(sheets_module, "SheetsService", MagicMock(return_value=fake_sheets))
        monkeypatch.setattr(mercadopago_module.MercadoPagoService, "refrescar_token", AsyncMock())
        detectar_mock = AsyncMock(side_effect=mercadopago_module.ErrorTransitorioMP("504"))
        monkeypatch.setattr(mp_watcher_webapp_module, "detectar_movimientos_pendientes", detectar_mock)
        marcar_mock = AsyncMock()
        monkeypatch.setattr(oauth_connections_module, "marcar_conexion_invalida", marcar_mock)
        monkeypatch.setattr(scheduler_module, "avisar_standalone", AsyncMock())

        asyncio.run(_svc().sync_mp_secundarios_job(bot=MagicMock()))

        detectar_mock.assert_awaited()
        marcar_mock.assert_not_awaited()

    def test_un_usuario_roto_no_frena_a_los_demas(self, monkeypatch):
        monkeypatch.setattr(config, "USUARIOS_WEBAPP", {
            "roto@x.com": {"spreadsheet_id": "id-roto"},
            "dani@x.com": {"spreadsheet_id": "id-ok"},
        })
        fake_sheets_ok = MagicMock()
        fake_sheets_ok.leer_conexion = AsyncMock(return_value={
            "access_token": "tok", "refresh_token": "ref",
            "expira": (datetime.now() + timedelta(days=100)).isoformat(), "user_id": "1",
        })
        fake_sheets_ok.cargar_diccionario_bot = AsyncMock(return_value={})

        def _construir(spreadsheet_id, **kwargs):
            if spreadsheet_id == "id-roto":
                raise RuntimeError("Sheet no compartido")
            return fake_sheets_ok

        monkeypatch.setattr(sheets_module, "SheetsService", _construir)
        detectar_mock = AsyncMock(return_value=0)
        monkeypatch.setattr(mp_watcher_webapp_module, "detectar_movimientos_pendientes", detectar_mock)

        asyncio.run(_svc().sync_mp_secundarios_job(bot=MagicMock()))

        detectar_mock.assert_called_once()  # llegó a procesar a Dani igual

    def test_reutiliza_sheets_service_entre_ticks(self, monkeypatch):
        monkeypatch.setattr(config, "USUARIOS_WEBAPP", {
            "dani@x.com": {"spreadsheet_id": "id1"}})
        fake_sheets = MagicMock()
        fake_sheets.leer_conexion = AsyncMock(return_value=None)
        constructor = MagicMock(return_value=fake_sheets)
        monkeypatch.setattr(sheets_module, "SheetsService", constructor)
        svc = _svc()

        asyncio.run(svc.sync_mp_secundarios_job(bot=MagicMock()))
        asyncio.run(svc.sync_mp_secundarios_job(bot=MagicMock()))

        constructor.assert_called_once()


class TestAvisoInstantaneoDeConexionRota:
    """Mismo mecanismo que Gmail (ver test_scheduler_gmail_secundarios.py):
    el aviso sale directo desde Cloud Run al instante, no de un job local
    aparte cada 15 minutos."""

    def test_invalid_grant_avisa_al_instante_por_telegram(self, monkeypatch):
        monkeypatch.setattr(config, "USUARIOS_WEBAPP", {"dani@x.com": {"spreadsheet_id": "id1"}})
        fake_sheets = MagicMock()
        fake_sheets.leer_conexion = AsyncMock(return_value={
            "access_token": "tok-viejo", "refresh_token": "ref-vencido",
            "expira": (datetime.now() + timedelta(days=2)).isoformat(), "user_id": "999",
        })
        monkeypatch.setattr(sheets_module, "SheetsService", MagicMock(return_value=fake_sheets))
        refrescar_mock = AsyncMock(side_effect=_http_status_error(400))
        monkeypatch.setattr(mercadopago_module.MercadoPagoService, "refrescar_token", refrescar_mock)
        monkeypatch.setattr(oauth_connections_module, "marcar_conexion_invalida", AsyncMock(return_value=True))
        avisar_mock = AsyncMock(return_value=True)
        monkeypatch.setattr(scheduler_module, "avisar_standalone", avisar_mock)
        detectar_mock = AsyncMock()
        monkeypatch.setattr(mp_watcher_webapp_module, "detectar_movimientos_pendientes", detectar_mock)

        asyncio.run(_svc().sync_mp_secundarios_job(bot=MagicMock()))

        avisar_mock.assert_awaited_once()
        assert "dani@x.com" in avisar_mock.await_args.args[0]
        assert "Mercado Pago" in avisar_mock.await_args.args[0]

    def test_no_reavisa_si_la_conexion_ya_estaba_rota(self, monkeypatch):
        monkeypatch.setattr(config, "USUARIOS_WEBAPP", {"dani@x.com": {"spreadsheet_id": "id1"}})
        fake_sheets = MagicMock()
        fake_sheets.leer_conexion = AsyncMock(return_value={
            "access_token": "tok-viejo", "refresh_token": "ref-vencido",
            "expira": (datetime.now() + timedelta(days=2)).isoformat(), "user_id": "999",
        })
        monkeypatch.setattr(sheets_module, "SheetsService", MagicMock(return_value=fake_sheets))
        refrescar_mock = AsyncMock(side_effect=_http_status_error(400))
        monkeypatch.setattr(mercadopago_module.MercadoPagoService, "refrescar_token", refrescar_mock)
        monkeypatch.setattr(oauth_connections_module, "marcar_conexion_invalida", AsyncMock(return_value=False))
        avisar_mock = AsyncMock(return_value=True)
        monkeypatch.setattr(scheduler_module, "avisar_standalone", avisar_mock)
        detectar_mock = AsyncMock()
        monkeypatch.setattr(mp_watcher_webapp_module, "detectar_movimientos_pendientes", detectar_mock)

        asyncio.run(_svc().sync_mp_secundarios_job(bot=MagicMock()))

        avisar_mock.assert_not_awaited()
