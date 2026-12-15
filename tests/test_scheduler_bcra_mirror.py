"""
tests/test_scheduler_bcra_mirror.py — services/scheduler.py::_reflejar_indicador_bcra
y su wireo en sync_bcra_job.

Bloque 2 de la migración a Postgres (21-ago-26): los indicadores BCRA
(dólar oficial/blue/MEP, inflación mensual) se guardan en
fincheck.economic_indicators. El espejo best-effort a Sheets que existía acá
(habilitado solo cuando Postgres insertaba un valor nuevo) se retiró el
8-sep-26 (desligar Sheets) -- 100% Postgres desde entonces.

Correr: pytest tests/ -v
"""
import asyncio
from datetime import date
from unittest.mock import AsyncMock, MagicMock

import pytest

import services.scheduler as scheduler_module
from services.scheduler import SchedulerService, _reflejar_indicador_bcra


class _FakeCursor:
    def __init__(self, ejecuciones, fila=("dolar_blue",)):
        self._ejecuciones = ejecuciones
        self._fila = fila

    async def execute(self, sql, params=None):
        self._ejecuciones.append((sql, params))

    async def fetchone(self):
        return self._fila

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class _FakeConn:
    def __init__(self, ejecuciones, fila=("dolar_blue",)):
        self._ejecuciones = ejecuciones
        self._fila = fila

    def cursor(self):
        return _FakeCursor(self._ejecuciones, self._fila)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


def _mockear_conexion(monkeypatch, ejecuciones, fila=("dolar_blue",)):
    async def _connect(url):
        return _FakeConn(ejecuciones, fila)
    monkeypatch.setattr("psycopg.AsyncConnection.connect", _connect)


class TestReflejarIndicadorBcra:
    def test_hace_upsert_con_el_periodo_correcto(self, monkeypatch):
        monkeypatch.setattr(scheduler_module, "DATABASE_URL", "postgresql://fake")
        ejecuciones = []
        _mockear_conexion(monkeypatch, ejecuciones)

        nuevo = asyncio.run(_reflejar_indicador_bcra("dolar_blue", "ago-26", 1520.0))

        sql_insert, params_insert = ejecuciones[-1]
        assert "on conflict (indicator, period) do nothing" in sql_insert.lower()
        assert "returning indicator" in sql_insert.lower()
        assert params_insert == ("dolar_blue", date(2026, 8, 1), 1520.0)
        assert nuevo is True

    def test_sin_database_url_falla_antes_de_conectar(self, monkeypatch):
        monkeypatch.setattr(scheduler_module, "DATABASE_URL", None)
        conectado = MagicMock()
        monkeypatch.setattr("psycopg.AsyncConnection.connect", conectado)

        with pytest.raises(RuntimeError, match="DATABASE_URL"):
            asyncio.run(_reflejar_indicador_bcra("dolar_blue", "ago-26", 1520.0))

        conectado.assert_not_called()

    def test_error_de_postgres_se_propaga_para_impedir_el_mirror(self, monkeypatch):
        monkeypatch.setattr(scheduler_module, "DATABASE_URL", "postgresql://fake")

        async def _connect_falla(url):
            raise RuntimeError("Postgres caído")
        monkeypatch.setattr("psycopg.AsyncConnection.connect", _connect_falla)

        with pytest.raises(RuntimeError, match="Postgres caído"):
            asyncio.run(_reflejar_indicador_bcra("dolar_blue", "ago-26", 1520.0))


class TestSyncBcraJobWireaCadaIndicador:
    def _svc(self):
        sheets = MagicMock()
        bcra = MagicMock()
        bcra.dolar_oficial = AsyncMock(return_value=1400.0)
        bcra.dolar_blue = AsyncMock(return_value=1500.0)
        bcra.dolar_mep = AsyncMock(return_value=1450.0)
        bcra.inflacion_mensual = AsyncMock(return_value=[])
        svc = SchedulerService(sheets, bcra_service=bcra)
        return svc, sheets

    def test_cada_dolar_se_refleja_con_su_indicador_y_valor(self, monkeypatch):
        from finance.utils import mes_actual
        svc, sheets = self._svc()
        reflejados = []

        async def _reflejar(indicator, mes_anio, valor):
            reflejados.append((indicator, mes_anio, valor))
            return indicator == "dolar_blue"
        monkeypatch.setattr(scheduler_module, "_reflejar_indicador_bcra", _reflejar)
        monkeypatch.setattr(scheduler_module, "avisar_estado_conexion", AsyncMock())

        bot = MagicMock()
        bot.send_message = AsyncMock()
        asyncio.run(svc.sync_bcra_job(bot))

        assert reflejados == [
            ("dolar_oficial", mes_actual(), 1400.0),
            ("dolar_blue", mes_actual(), 1500.0),
            ("dolar_mep", mes_actual(), 1450.0),
        ]
        # Reducción del bot a único avisador de consumos (20-oct-26): el
        # resumen "BCRA actualizado" ya no se manda por Telegram.
        bot.send_message.assert_not_awaited()

    def test_falla_postgres_de_un_indicador_no_frena_los_demas(self, monkeypatch):
        svc, sheets = self._svc()
        monkeypatch.setattr(
            scheduler_module, "_reflejar_indicador_bcra",
            AsyncMock(side_effect=RuntimeError("Postgres caído")),
        )
        monkeypatch.setattr(scheduler_module, "avisar_estado_conexion", AsyncMock())
        bot = MagicMock(send_message=AsyncMock())

        asyncio.run(svc.sync_bcra_job(bot))

        assert svc.bcra.dolar_oficial.await_count == 1
        assert svc.bcra.dolar_blue.await_count == 1
        assert svc.bcra.dolar_mep.await_count == 1
