"""UserContext (9-sep-26, onboarding Fase 1 lote 1) -- identidad por
Postgres, independiente de spreadsheet_id/USUARIOS_WEBAPP. Este lote solo
agrega la pieza y la engancha en user_id_postgres(); _config_de/
_servicios_de siguen igual (ver memoria
plan_onboarding_postgres_only_sin_sheets)."""
import pytest

from services import shared_ledger_db
from webapp.backend import servicios as wm
from webapp.backend.user_context import UserContext, resolve_user_context

MARTIN = "00000000-0000-0000-0000-000000000001"
DANI = "00000000-0000-0000-0000-000000000002"


class TestResolveUserContext:
    def setup_method(self):
        shared_ledger_db._identity_cache.clear()

    def test_none_cae_al_owner_configurado(self, monkeypatch):
        monkeypatch.setattr(shared_ledger_db.config, "BOT_OWNER_USER_ID", MARTIN)
        ctx = resolve_user_context(None)
        assert ctx == UserContext(user_id=MARTIN, actor_email=None)

    def test_email_vacio_equivale_a_none(self, monkeypatch):
        monkeypatch.setattr(shared_ledger_db.config, "BOT_OWNER_USER_ID", MARTIN)
        ctx = resolve_user_context("   ")
        assert ctx == UserContext(user_id=MARTIN, actor_email=None)

    def test_email_se_normaliza_a_minuscula_sin_espacios(self, monkeypatch):
        monkeypatch.setattr(
            shared_ledger_db, "_query_identidad_por_email", lambda _email: (DANI, "Daniela"))
        ctx = resolve_user_context(" DANI@example.com ")
        assert ctx == UserContext(user_id=DANI, actor_email="dani@example.com")

    def test_email_desconocido_propaga_value_error(self, monkeypatch):
        monkeypatch.setattr(shared_ledger_db, "_query_identidad_por_email", lambda _email: None)
        with pytest.raises(ValueError, match="usuario activo"):
            resolve_user_context("alguien-no-mapeado@gmail.com")

    def test_no_instancia_sheets_service(self, monkeypatch):
        """Criterio de aceptación del onboarding sin Sheets (lote 1, pieza
        aislada): resolver identidad nunca debe tocar gspread."""
        def _centinela(*_a, **_kw):
            raise AssertionError("resolve_user_context no debería instanciar SheetsService")

        monkeypatch.setattr("services.sheets.SheetsService.__init__", _centinela)
        monkeypatch.setattr(shared_ledger_db.config, "BOT_OWNER_USER_ID", MARTIN)
        assert resolve_user_context(None).user_id == MARTIN


class TestUserIdPostgresDelegaEnUserContext:
    def setup_method(self):
        shared_ledger_db._identity_cache.clear()

    def test_delega_y_devuelve_el_user_id(self, monkeypatch):
        monkeypatch.setattr(wm, "DATABASE_URL", "postgresql://test")
        monkeypatch.setattr(
            shared_ledger_db, "_query_identidad_por_email", lambda _email: (DANI, "Daniela"))
        assert wm.user_id_postgres("dani@example.com") == DANI

    def test_value_error_sigue_dando_403(self, monkeypatch):
        monkeypatch.setattr(wm, "DATABASE_URL", "postgresql://test")
        monkeypatch.setattr(shared_ledger_db, "_query_identidad_por_email", lambda _email: None)
        with pytest.raises(Exception) as exc_info:
            wm.user_id_postgres("alguien-no-mapeado@gmail.com")
        assert getattr(exc_info.value, "status_code", None) == 403

    def test_sin_database_url_sigue_dando_503(self, monkeypatch):
        monkeypatch.setattr(wm, "DATABASE_URL", None)
        with pytest.raises(Exception) as exc_info:
            wm.user_id_postgres("martin@example.com")
        assert getattr(exc_info.value, "status_code", None) == 503
