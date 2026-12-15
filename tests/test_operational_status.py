import asyncio
import time
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import services.operational_status as status


class _Store:
    resumen = {"pendientes": 2, "pendientes_antiguos": 1, "sin_ledger": 0}

    def __init__(self, _url):
        pass

    async def resumen_operativo(self, _user_id):
        return dict(self.resumen)

    async def close(self):
        pass


def _construir(monkeypatch, *, jobs=None, conexiones=None, tarjetas=None):
    monkeypatch.setattr(status, "DetectedMovementsStore", _Store)
    return asyncio.run(status.construir_estado_operativo(
        database_url="postgresql://oculta", user_id="u1",
        leer_conexiones=AsyncMock(return_value=conexiones or {"gmail": True, "mp": True}),
        listar_tarjetas_pendientes=AsyncMock(return_value=tarjetas or []),
        pdf_jobs=jobs,
    ))


def test_estado_operativo_agrega_solo_contadores(monkeypatch):
    jobs = AsyncMock()
    jobs.listar.return_value = []
    resultado = _construir(monkeypatch, jobs=jobs)

    assert resultado["status"] == "attention"
    assert resultado["components"][0] == {
        "key": "database", "label": "Base de datos", "status": "ok", "detail": "Disponible"}
    movimientos = next(r for r in resultado["reconciliations"] if r["key"] == "movements")
    assert movimientos["count"] == 2
    assert "postgresql" not in str(resultado)


def test_estado_operativo_detecta_pdf_demorado_y_fallido(monkeypatch):
    jobs = AsyncMock()
    viejo = (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()
    jobs.listar.return_value = [
        {"status": "processing", "updated_at": viejo},
        {"status": "failed", "updated_at": viejo},
    ]
    resultado = _construir(monkeypatch, jobs=jobs)
    pdf = next(r for r in resultado["reconciliations"] if r["key"] == "pdf_jobs")
    assert pdf["status"] == "attention"
    assert pdf["count"] == 2
    assert pdf["detail"] == "1 fallidas, 1 demoradas"


def test_un_control_caido_no_oculta_los_demas(monkeypatch):
    monkeypatch.setattr(status, "DetectedMovementsStore", lambda _url: (_ for _ in ()).throw(RuntimeError("secreto")))
    jobs = AsyncMock()
    jobs.listar.return_value = []
    resultado = asyncio.run(status.construir_estado_operativo(
        database_url="postgresql://secreto", user_id="u1",
        leer_conexiones=AsyncMock(return_value={"gmail": True, "mp": True}),
        listar_tarjetas_pendientes=AsyncMock(return_value=[]), pdf_jobs=jobs,
    ))
    assert resultado["status"] == "degraded"
    assert any(c["key"] == "pdf_queue" and c["status"] == "ok" for c in resultado["components"])
    assert "secreto" not in str(resultado)


def test_movimientos_lento_no_cuelga_y_no_oculta_los_demas(monkeypatch):
    monkeypatch.setattr(status, "MOVIMIENTOS_TIMEOUT_SECONDS", 0.05)

    class _StoreLento:
        cerrado = False

        def __init__(self, _url):
            pass

        async def resumen_operativo(self, _user_id):
            await asyncio.sleep(10)
            return dict(_Store.resumen)

        async def close(self):
            _StoreLento.cerrado = True

    monkeypatch.setattr(status, "DetectedMovementsStore", _StoreLento)
    jobs = AsyncMock()
    jobs.listar.return_value = []

    inicio = time.monotonic()
    resultado = asyncio.run(status.construir_estado_operativo(
        database_url="postgresql://oculta", user_id="u1",
        leer_conexiones=AsyncMock(return_value={"gmail": True, "mp": True}),
        listar_tarjetas_pendientes=AsyncMock(return_value=[]), pdf_jobs=jobs,
    ))
    duracion = time.monotonic() - inicio

    assert duracion < 2, "el endpoint debe terminar dentro de una cota acotada, no esperar los 10s"
    database = next(c for c in resultado["components"] if c["key"] == "database")
    assert database["status"] == "error"
    conexion_gmail = next(c for c in resultado["components"] if c["key"] == "connection_gmail")
    assert conexion_gmail["status"] == "ok"  # los demás componentes conservan su resultado real
    pdf_queue = next(c for c in resultado["components"] if c["key"] == "pdf_queue")
    assert pdf_queue["status"] == "ok"
    assert _StoreLento.cerrado is True, "no debe quedar el store abierto por la cancelación del timeout"


def test_cierre_db_lento_tambien_esta_acotado(monkeypatch):
    monkeypatch.setattr(status, "MOVIMIENTOS_CLOSE_TIMEOUT_SECONDS", 0.05)

    class _StoreCierreLento(_Store):
        async def close(self):
            await asyncio.sleep(10)

    monkeypatch.setattr(status, "DetectedMovementsStore", _StoreCierreLento)
    jobs = AsyncMock()
    jobs.listar.return_value = []

    inicio = time.monotonic()
    resultado = asyncio.run(status.construir_estado_operativo(
        database_url="postgresql://oculta", user_id="u1",
        leer_conexiones=AsyncMock(return_value={"gmail": True, "mp": True}),
        listar_tarjetas_pendientes=AsyncMock(return_value=[]), pdf_jobs=jobs,
    ))

    assert time.monotonic() - inicio < 2
    database = next(c for c in resultado["components"] if c["key"] == "database")
    assert database["status"] == "error"
    assert next(c for c in resultado["components"] if c["key"] == "pdf_queue")["status"] == "ok"


def test_importaciones_lento_reporta_error_sin_afectar_al_resto(monkeypatch):
    monkeypatch.setattr(status, "IMPORTACIONES_TIMEOUT_SECONDS", 0.05)
    jobs = AsyncMock()

    async def _lento(**_kwargs):
        await asyncio.sleep(10)
        return []

    jobs.listar.side_effect = _lento

    resultado = _construir(monkeypatch, jobs=jobs)

    pdf_queue = next(c for c in resultado["components"] if c["key"] == "pdf_queue")
    assert pdf_queue["status"] == "error"
    pdf_jobs = next(r for r in resultado["reconciliations"] if r["key"] == "pdf_jobs")
    assert pdf_jobs["status"] == "unknown"
    database = next(c for c in resultado["components"] if c["key"] == "database")
    assert database["status"] == "ok"  # el timeout de GCS no afecta al chequeo de DB
