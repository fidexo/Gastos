"""
tests/test_scheduler_gmail_secundarios.py — SchedulerService.sync_gmail_secundarios_job.

Jul-31: job del scheduler que corre la detección headless de mails BNA
(services/gmail_watcher_webapp.py) para cada usuario secundario de
USUARIOS_WEBAPP que tenga una conexión de Gmail guardada -- sin Telegram,
mismo proceso/cadencia que ya corre gratis para Martin. Mismo esqueleto
que test_scheduler_mp_secundarios.py, pero acá el token se refresca en
CADA corrida (no proactivamente) porque dura ~1 hora nomás.

Correr: pytest tests/ -v
"""
import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock
import httpx
import pytest

import config
import google.oauth2.credentials as google_creds_module
import googleapiclient.discovery as googleapiclient_module
import services.gmail_oauth as gmail_oauth_module
import services.gmail_watcher_webapp as gmail_watcher_webapp_module
import services.oauth_connections as oauth_connections_module
import services.sheets as sheets_module
import services.scheduler as scheduler_module
from services.scheduler import SchedulerService


def _http_status_error(status_code: int) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", "https://oauth2.googleapis.com/token")
    response = httpx.Response(status_code, request=request)
    return httpx.HTTPStatusError("error", request=request, response=response)

_USUARIOS_REALES = SchedulerService._usuarios_para_watcher


def _svc():
    return SchedulerService(MagicMock(), claude_service=MagicMock())


@pytest.fixture(autouse=True)
def _puentear_vistos(monkeypatch):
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


def _mockear_google_client(monkeypatch, service_sentinel):
    monkeypatch.setattr(google_creds_module, "Credentials", MagicMock(side_effect=lambda token: token))
    monkeypatch.setattr(googleapiclient_module, "build", MagicMock(return_value=service_sentinel))


class TestSyncGmailSecundariosJob:
    def test_incluye_solo_usuarios_con_conexion_activa(self, monkeypatch):
        esperados = [{"email": "conectado@x.com", "user_id": "uid-conectado"}]
        listar_mock = AsyncMock(return_value=esperados)
        monkeypatch.setattr(oauth_connections_module, "usuarios_con_conexion_activa", listar_mock)
        svc = SchedulerService(MagicMock(), claude_service=MagicMock())

        usuarios = asyncio.run(_USUARIOS_REALES(svc, "gmail"))

        assert usuarios == esperados
        listar_mock.assert_awaited_once_with("gmail")

    def test_acceso_delegado_no_duplica_watcher_del_titular(self, monkeypatch):
        esperados = [{"email": "dani@example.com", "user_id": "uid-mavi"}]
        monkeypatch.setattr(
            oauth_connections_module, "usuarios_con_conexion_activa",
            AsyncMock(return_value=esperados))
        svc = SchedulerService(MagicMock(), claude_service=MagicMock())

        usuarios = asyncio.run(_USUARIOS_REALES(svc, "gmail"))

        assert usuarios == esperados

    def test_usuario_fuera_de_config_puede_ser_enumerado(self, monkeypatch):
        monkeypatch.setattr(config, "USUARIOS_WEBAPP", {})
        esperados = [{"email": "nuevo@x.com", "user_id": "uid-nuevo"}]
        monkeypatch.setattr(
            oauth_connections_module, "usuarios_con_conexion_activa",
            AsyncMock(return_value=esperados))
        assert asyncio.run(_USUARIOS_REALES(_svc(), "gmail")) == esperados

    def test_ignora_usuarios_sin_conexion_de_gmail(self, monkeypatch):
        monkeypatch.setattr(config, "USUARIOS_WEBAPP", {"dani@x.com": {"spreadsheet_id": "id1"}})
        fake_sheets = MagicMock()
        fake_sheets.leer_conexion = AsyncMock(return_value=None)
        monkeypatch.setattr(sheets_module, "SheetsService", MagicMock(return_value=fake_sheets))
        detectar_mock = AsyncMock()
        monkeypatch.setattr(gmail_watcher_webapp_module, "detectar_movimientos_pendientes", detectar_mock)

        asyncio.run(_svc().sync_gmail_secundarios_job(bot=MagicMock()))

        detectar_mock.assert_not_called()

    def test_ignora_conexion_sin_refresh_token(self, monkeypatch):
        monkeypatch.setattr(config, "USUARIOS_WEBAPP", {"dani@x.com": {"spreadsheet_id": "id1"}})
        fake_sheets = MagicMock()
        fake_sheets.leer_conexion = AsyncMock(return_value={"access_token": "tok", "refresh_token": ""})
        monkeypatch.setattr(sheets_module, "SheetsService", MagicMock(return_value=fake_sheets))
        detectar_mock = AsyncMock()
        monkeypatch.setattr(gmail_watcher_webapp_module, "detectar_movimientos_pendientes", detectar_mock)

        asyncio.run(_svc().sync_gmail_secundarios_job(bot=MagicMock()))

        detectar_mock.assert_not_called()

    def test_refresca_al_vencer_persiste_token_y_corre_deteccion(self, monkeypatch):
        monkeypatch.setattr(config, "USUARIOS_WEBAPP", {"dani@x.com": {"spreadsheet_id": "id1"}})
        fake_sheets = MagicMock()
        fake_sheets.leer_conexion = AsyncMock(return_value={
            "access_token": "tok-viejo", "refresh_token": "ref1",
            "expira": (datetime.now() - timedelta(minutes=1)).isoformat(),
        })
        fake_sheets.cargar_diccionario_bot = AsyncMock(return_value={"super": "Supermercado"})
        fake_sheets.guardar_conexion = AsyncMock()
        monkeypatch.setattr(sheets_module, "SheetsService", MagicMock(return_value=fake_sheets))
        refrescar_mock = AsyncMock(return_value={"access_token": "tok-fresco", "expires_in": 3599})
        monkeypatch.setattr(gmail_oauth_module.GmailOAuthService, "refrescar_token", refrescar_mock)
        service_sentinel = object()
        _mockear_google_client(monkeypatch, service_sentinel)
        detectar_mock = AsyncMock(return_value=2)
        monkeypatch.setattr(gmail_watcher_webapp_module, "detectar_movimientos_pendientes", detectar_mock)

        asyncio.run(_svc().sync_gmail_secundarios_job(bot=MagicMock()))

        refrescar_mock.assert_called_once_with("ref1")
        fake_sheets.guardar_conexion.assert_awaited_once()
        assert fake_sheets.guardar_conexion.call_args.kwargs == {
            "actor_email": "dani@x.com"}
        detectar_mock.assert_called_once()
        args = detectar_mock.call_args[0]
        # Dos `service` (build() mockeado devuelve el mismo sentinel las
        # dos veces) -- uno por búsqueda BNA/Santander, ver revisión de
        # Codex 9-sep-26 en services/gmail_watcher_webapp.py.
        assert args[0] is service_sentinel
        assert args[1] is service_sentinel
        assert args[2] is fake_sheets
        assert args[4] == {"super": "Supermercado"}
        assert args[5] == "gmail_temporal.json"

    def test_reutiliza_access_token_vigente_sin_refrescar(self, monkeypatch):
        monkeypatch.setattr(config, "USUARIOS_WEBAPP", {
            "dani@x.com": {"spreadsheet_id": "id1"}})
        fake_sheets = MagicMock()
        fake_sheets.leer_conexion = AsyncMock(return_value={
            "access_token": "tok-vivo", "refresh_token": "ref1",
            "expira": (datetime.now() + timedelta(minutes=30)).isoformat(),
        })
        fake_sheets.cargar_diccionario_bot = AsyncMock(return_value={})
        monkeypatch.setattr(sheets_module, "SheetsService", MagicMock(return_value=fake_sheets))
        refrescar_mock = AsyncMock()
        monkeypatch.setattr(gmail_oauth_module.GmailOAuthService, "refrescar_token", refrescar_mock)
        service_sentinel = object()
        _mockear_google_client(monkeypatch, service_sentinel)
        detectar_mock = AsyncMock(return_value=0)
        monkeypatch.setattr(gmail_watcher_webapp_module, "detectar_movimientos_pendientes", detectar_mock)

        asyncio.run(_svc().sync_gmail_secundarios_job(bot=MagicMock()))

        refrescar_mock.assert_not_awaited()
        detectar_mock.assert_awaited_once()
        assert detectar_mock.await_args.args[0] is service_sentinel
        assert detectar_mock.await_args.kwargs["avisar_telegram"] is False

    def test_avisa_por_telegram_solo_para_martin(self, monkeypatch):
        monkeypatch.setattr(scheduler_module, "MARTIN_USER_ID", "uid-martin")
        monkeypatch.setattr(config, "USUARIOS_WEBAPP", {
            "martin@x.com": {"spreadsheet_id": "uid-martin"}})
        fake_sheets = MagicMock()
        fake_sheets.leer_conexion = AsyncMock(return_value={
            "access_token": "tok-vivo", "refresh_token": "ref1",
            "expira": (datetime.now() + timedelta(minutes=30)).isoformat(),
        })
        fake_sheets.cargar_diccionario_bot = AsyncMock(return_value={})
        monkeypatch.setattr(sheets_module, "SheetsService", MagicMock(return_value=fake_sheets))
        _mockear_google_client(monkeypatch, object())
        detectar_mock = AsyncMock(return_value=0)
        monkeypatch.setattr(
            gmail_watcher_webapp_module, "detectar_movimientos_pendientes", detectar_mock)

        asyncio.run(_svc().sync_gmail_secundarios_job(bot=MagicMock()))

        assert detectar_mock.await_args.kwargs["avisar_telegram"] is True

    def test_acepta_expiracion_timezone_aware_de_postgres(self, monkeypatch):
        monkeypatch.setattr(config, "USUARIOS_WEBAPP", {
            "dani@x.com": {"spreadsheet_id": "id1"}})
        fake_sheets = MagicMock()
        fake_sheets.leer_conexion = AsyncMock(return_value={
            "access_token": "tok-vivo", "refresh_token": "ref1",
            "expira": (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat(),
        })
        fake_sheets.cargar_diccionario_bot = AsyncMock(return_value={})
        monkeypatch.setattr(sheets_module, "SheetsService", MagicMock(return_value=fake_sheets))
        refrescar_mock = AsyncMock()
        monkeypatch.setattr(gmail_oauth_module.GmailOAuthService, "refrescar_token", refrescar_mock)
        _mockear_google_client(monkeypatch, object())
        detectar_mock = AsyncMock(return_value=0)
        monkeypatch.setattr(gmail_watcher_webapp_module, "detectar_movimientos_pendientes", detectar_mock)

        asyncio.run(_svc().sync_gmail_secundarios_job(bot=MagicMock()))

        refrescar_mock.assert_not_awaited()
        detectar_mock.assert_awaited_once()

    def test_refresh_token_vencido_no_rompe_y_saltea_al_usuario(self, monkeypatch):
        # Modo Testing de Google: a los ~7 días el refresh_token deja de
        # servir (invalid_grant) -- no hay forma de recuperarlo con un
        # refresh, hace falta que el usuario reconecte desde Registros.
        monkeypatch.setattr(config, "USUARIOS_WEBAPP", {"dani@x.com": {"spreadsheet_id": "id1"}})
        fake_sheets = MagicMock()
        fake_sheets.leer_conexion = AsyncMock(return_value={
            "access_token": "tok-viejo", "refresh_token": "ref-vencido",
        })
        monkeypatch.setattr(sheets_module, "SheetsService", MagicMock(return_value=fake_sheets))
        refrescar_mock = AsyncMock(side_effect=RuntimeError("invalid_grant"))
        monkeypatch.setattr(gmail_oauth_module.GmailOAuthService, "refrescar_token", refrescar_mock)
        detectar_mock = AsyncMock()
        monkeypatch.setattr(gmail_watcher_webapp_module, "detectar_movimientos_pendientes", detectar_mock)

        asyncio.run(_svc().sync_gmail_secundarios_job(bot=MagicMock()))

        detectar_mock.assert_not_called()

    def test_invalid_grant_marca_reauth_requerido(self, monkeypatch):
        # Bug real (1-sep-26, hallado por Codex): antes esto solo quedaba
        # en el log, sin marcar nada -- la conexión seguía "activa" para
        # siempre y nadie se enteraba de que había que reconectar.
        monkeypatch.setattr(config, "USUARIOS_WEBAPP", {"dani@x.com": {"spreadsheet_id": "id1"}})
        fake_sheets = MagicMock()
        fake_sheets.leer_conexion = AsyncMock(return_value={
            "access_token": "tok-viejo", "refresh_token": "ref-vencido",
        })
        monkeypatch.setattr(sheets_module, "SheetsService", MagicMock(return_value=fake_sheets))
        refrescar_mock = AsyncMock(side_effect=_http_status_error(400))
        monkeypatch.setattr(gmail_oauth_module.GmailOAuthService, "refrescar_token", refrescar_mock)
        marcar_mock = AsyncMock()
        monkeypatch.setattr(oauth_connections_module, "marcar_conexion_invalida", marcar_mock)
        monkeypatch.setattr(scheduler_module, "avisar_standalone", AsyncMock())
        detectar_mock = AsyncMock()
        monkeypatch.setattr(gmail_watcher_webapp_module, "detectar_movimientos_pendientes", detectar_mock)

        asyncio.run(_svc().sync_gmail_secundarios_job(bot=MagicMock()))

        marcar_mock.assert_awaited_once_with("gmail", "dani@x.com")
        detectar_mock.assert_not_called()

    def test_error_transitorio_no_marca_reauth_requerido(self, monkeypatch):
        # Un 5xx/timeout de Google no significa que el refresh_token murió
        # -- no hay que marcar nada, se reintenta solo en el próximo tick.
        monkeypatch.setattr(config, "USUARIOS_WEBAPP", {"dani@x.com": {"spreadsheet_id": "id1"}})
        fake_sheets = MagicMock()
        fake_sheets.leer_conexion = AsyncMock(return_value={
            "access_token": "tok-viejo", "refresh_token": "ref1",
        })
        monkeypatch.setattr(sheets_module, "SheetsService", MagicMock(return_value=fake_sheets))
        refrescar_mock = AsyncMock(side_effect=_http_status_error(503))
        monkeypatch.setattr(gmail_oauth_module.GmailOAuthService, "refrescar_token", refrescar_mock)
        marcar_mock = AsyncMock()
        monkeypatch.setattr(oauth_connections_module, "marcar_conexion_invalida", marcar_mock)
        detectar_mock = AsyncMock()
        monkeypatch.setattr(gmail_watcher_webapp_module, "detectar_movimientos_pendientes", detectar_mock)

        asyncio.run(_svc().sync_gmail_secundarios_job(bot=MagicMock()))

        marcar_mock.assert_not_awaited()
        detectar_mock.assert_not_called()

    def test_falla_al_listar_mensajes_marca_reauth_requerido(self, monkeypatch):
        # Bug real (1-sep-26, hallado por Codex): antes ConexionGmailRota
        # (listar mensajes falló -- 401/quota/red) caía en el except
        # genérico, indistinguible de un error de Sheets. Ahora se marca
        # reauth_required igual que un refresh_token inválido.
        monkeypatch.setattr(config, "USUARIOS_WEBAPP", {"dani@x.com": {"spreadsheet_id": "id1"}})
        fake_sheets = MagicMock()
        fake_sheets.leer_conexion = AsyncMock(return_value={
            "access_token": "tok-vivo", "refresh_token": "ref1",
            "expira": (datetime.now() + timedelta(minutes=30)).isoformat(),
        })
        fake_sheets.cargar_diccionario_bot = AsyncMock(return_value={})
        monkeypatch.setattr(sheets_module, "SheetsService", MagicMock(return_value=fake_sheets))
        refrescar_mock = AsyncMock()
        monkeypatch.setattr(gmail_oauth_module.GmailOAuthService, "refrescar_token", refrescar_mock)
        _mockear_google_client(monkeypatch, object())
        from services.gmail_watcher import ConexionGmailRota
        detectar_mock = AsyncMock(side_effect=ConexionGmailRota("boom"))
        monkeypatch.setattr(gmail_watcher_webapp_module, "detectar_movimientos_pendientes", detectar_mock)
        marcar_mock = AsyncMock()
        monkeypatch.setattr(oauth_connections_module, "marcar_conexion_invalida", marcar_mock)
        monkeypatch.setattr(scheduler_module, "avisar_standalone", AsyncMock())

        asyncio.run(_svc().sync_gmail_secundarios_job(bot=MagicMock()))

        marcar_mock.assert_awaited_once_with("gmail", "dani@x.com")

    def test_falla_momentanea_de_gmail_no_marca_reauth(self, monkeypatch):
        # Mismo incidente que MP (30-nov-26): una falla puntual no desconecta.
        monkeypatch.setattr(config, "USUARIOS_WEBAPP", {"dani@x.com": {"spreadsheet_id": "id1"}})
        fake_sheets = MagicMock()
        fake_sheets.leer_conexion = AsyncMock(return_value={
            "access_token": "tok-vivo", "refresh_token": "ref1",
            "expira": (datetime.now() + timedelta(minutes=30)).isoformat(),
        })
        fake_sheets.cargar_diccionario_bot = AsyncMock(return_value={})
        monkeypatch.setattr(sheets_module, "SheetsService", MagicMock(return_value=fake_sheets))
        monkeypatch.setattr(gmail_oauth_module.GmailOAuthService, "refrescar_token", AsyncMock())
        _mockear_google_client(monkeypatch, object())
        from services.gmail_watcher import ErrorTransitorioGmail
        detectar_mock = AsyncMock(side_effect=ErrorTransitorioGmail("503"))
        monkeypatch.setattr(gmail_watcher_webapp_module, "detectar_movimientos_pendientes", detectar_mock)
        marcar_mock = AsyncMock()
        monkeypatch.setattr(oauth_connections_module, "marcar_conexion_invalida", marcar_mock)
        monkeypatch.setattr(scheduler_module, "avisar_standalone", AsyncMock())

        asyncio.run(_svc().sync_gmail_secundarios_job(bot=MagicMock()))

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
            "expira": (datetime.now() + timedelta(minutes=30)).isoformat(),
        })
        fake_sheets_ok.cargar_diccionario_bot = AsyncMock(return_value={})

        def _construir(spreadsheet_id, **kwargs):
            if spreadsheet_id == "id-roto":
                raise RuntimeError("Sheet no compartido")
            return fake_sheets_ok

        monkeypatch.setattr(sheets_module, "SheetsService", _construir)
        refrescar_mock = AsyncMock(return_value={"access_token": "tok-fresco", "expires_in": 3599})
        monkeypatch.setattr(gmail_oauth_module.GmailOAuthService, "refrescar_token", refrescar_mock)
        _mockear_google_client(monkeypatch, object())
        detectar_mock = AsyncMock(return_value=0)
        monkeypatch.setattr(gmail_watcher_webapp_module, "detectar_movimientos_pendientes", detectar_mock)

        asyncio.run(_svc().sync_gmail_secundarios_job(bot=MagicMock()))

        detectar_mock.assert_called_once()  # llegó a procesar a Dani igual


class TestAvisoInstantaneoDeConexionRota:
    """Corregido (1-sep-26): el aviso de conexión rota ya no depende de un
    job local aparte (avisar_conexion_gmail_job, cada 15 min, solo corría
    con el bot prendido) -- sale directo desde Cloud Run, al instante,
    apenas se detecta la falla (_marcar_conexion_rota_y_avisar)."""

    def test_invalid_grant_avisa_al_instante_por_telegram(self, monkeypatch):
        monkeypatch.setattr(config, "USUARIOS_WEBAPP", {"dani@x.com": {"spreadsheet_id": "id1"}})
        fake_sheets = MagicMock()
        fake_sheets.leer_conexion = AsyncMock(return_value={
            "access_token": "tok-viejo", "refresh_token": "ref-vencido",
        })
        monkeypatch.setattr(sheets_module, "SheetsService", MagicMock(return_value=fake_sheets))
        refrescar_mock = AsyncMock(side_effect=_http_status_error(400))
        monkeypatch.setattr(gmail_oauth_module.GmailOAuthService, "refrescar_token", refrescar_mock)
        monkeypatch.setattr(oauth_connections_module, "marcar_conexion_invalida", AsyncMock(return_value=True))
        avisar_mock = AsyncMock(return_value=True)
        monkeypatch.setattr(scheduler_module, "avisar_standalone", avisar_mock)
        detectar_mock = AsyncMock()
        monkeypatch.setattr(gmail_watcher_webapp_module, "detectar_movimientos_pendientes", detectar_mock)

        asyncio.run(_svc().sync_gmail_secundarios_job(bot=MagicMock()))

        avisar_mock.assert_awaited_once()
        assert "dani@x.com" in avisar_mock.await_args.args[0]
        assert "Gmail" in avisar_mock.await_args.args[0]

    def test_no_reavisa_si_la_conexion_ya_estaba_rota(self, monkeypatch):
        # marcar_conexion_invalida devuelve False cuando la fila YA estaba
        # reauth_required (otro tick, u otro proceso, ya la marcó) -- no
        # hay que volver a mandar el mismo aviso por Telegram.
        monkeypatch.setattr(config, "USUARIOS_WEBAPP", {"dani@x.com": {"spreadsheet_id": "id1"}})
        fake_sheets = MagicMock()
        fake_sheets.leer_conexion = AsyncMock(return_value={
            "access_token": "tok-viejo", "refresh_token": "ref-vencido",
        })
        monkeypatch.setattr(sheets_module, "SheetsService", MagicMock(return_value=fake_sheets))
        refrescar_mock = AsyncMock(side_effect=_http_status_error(400))
        monkeypatch.setattr(gmail_oauth_module.GmailOAuthService, "refrescar_token", refrescar_mock)
        monkeypatch.setattr(oauth_connections_module, "marcar_conexion_invalida", AsyncMock(return_value=False))
        avisar_mock = AsyncMock(return_value=True)
        monkeypatch.setattr(scheduler_module, "avisar_standalone", avisar_mock)
        detectar_mock = AsyncMock()
        monkeypatch.setattr(gmail_watcher_webapp_module, "detectar_movimientos_pendientes", detectar_mock)

        asyncio.run(_svc().sync_gmail_secundarios_job(bot=MagicMock()))

        avisar_mock.assert_not_awaited()
