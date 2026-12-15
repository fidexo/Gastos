"""
tests/test_mp_watcher_webapp.py — services/mp_watcher_webapp.py.

Fase B (jul-30) del rediseño de conexiones propias de Dani: detección de
movimientos de MP para un usuario secundario de la webapp, SIN Telegram --
reusa MercadoPagoService/ClaudeService/SheetsService/vistos_store, pero
solo clasifica y deja PENDIENTE en MOVIMIENTOS DETECTADOS (la webapp
resuelve el resto en la pestaña Registros). Mismo patrón "primera corrida
silenciosa" que bna_vistos.json/mp_vistos.json de Martin.

Correr: pytest tests/ -v
"""
import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from services.mercadopago import MercadoPagoService
from services.mp_watcher_webapp import ConexionMPRota, detectar_movimientos_pendientes


def _pago(id_, monto=1000, estado="approved", operation_type="regular_payment",
          descripcion="Kiosco", collector_id=None, payer_id=None, payer_email=None):
    return {
        "id": id_, "estado": estado, "monto": monto, "fecha": "2026-07-30T10:00:00Z",
        "descripcion": descripcion, "operation_type": operation_type,
        "collector_id": collector_id, "payer_id": payer_id, "payer_email": payer_email,
    }


def _mp_service(pagos, mi_user_id="555"):
    # clasificar_movimiento es lógica pura -- se usa la implementación REAL
    # (con el mi_user_id de esta persona), solo se mockea la llamada de red.
    mp = MercadoPagoService(access_token="fake", mi_user_id=mi_user_id)
    mp.ultimos_pagos = AsyncMock(return_value=pagos)
    return mp


def _sheets_service():
    sheets = MagicMock()
    sheets.registrar_movimiento_detectado = AsyncMock()
    return sheets


def _claude_service(categoria="Supermercado"):
    claude = MagicMock()
    claude.clasificar_gasto = AsyncMock(return_value={"categoria": categoria, "metodo": "local"})
    return claude


async def _run(mp, sheets, claude, vistos_path, diccionario_bot=None, avisar_telegram=False):
    return await detectar_movimientos_pendientes(
        mp, sheets, claude, diccionario_bot or {}, vistos_path,
        avisar_telegram=avisar_telegram)


class TestPrimeraCorrida:
    def test_ya_registra_los_pendientes_sin_baseline_silencioso(self, tmp_path):
        # Bug real (ago-13): un usuario secundario que RECIÉN conecta MP
        # espera ver su historial reciente como pendiente -- a diferencia
        # del watcher de Martin (mp_vistos.json), acá no hay baseline
        # silencioso en la primera corrida (ver docstring de
        # detectar_movimientos_pendientes). registrar_movimiento_detectado
        # ya serializa esta corrida contra cualquier otra en paralelo
        # (lock por spreadsheet, services/sheets.py).
        import asyncio
        p = tmp_path / "mp_vistos_dani.json"  # no existe -> primera corrida
        pagos = [_pago("1"), _pago("2")]
        mp, sheets, claude = _mp_service(pagos), _sheets_service(), _claude_service()

        n = asyncio.run(_run(mp, sheets, claude, str(p)))

        assert n == 2
        assert sheets.registrar_movimiento_detectado.call_count == 2
        assert set(json.loads(p.read_text())) == {"1", "2"}


class TestBaselineParaCuentaYaVigilada:
    """Martin: el cron webapp nunca corrió para él y el MPWatcher local ya
    cubría sus pagos. Con `baseline_si_no_hay_vistos`, una lista de vistos
    vacía marca los pagos actuales como vistos SIN registrarlos ni avisar
    (incidente 1-oct-26: 70 pagos viejos como pendientes + 70 avisos)."""

    def test_primera_pasada_solo_marca_vistos(self, tmp_path):
        import asyncio
        p = tmp_path / "mp_vistos_martin.json"
        p.write_text("[]")  # hidratado desde Postgres: archivo existe pero sin vistos
        mp, sheets, claude = _mp_service([_pago("1"), _pago("2")]), _sheets_service(), _claude_service()

        n = asyncio.run(detectar_movimientos_pendientes(
            mp, sheets, claude, {}, str(p), avisar_telegram=True, baseline_si_no_hay_vistos=True))

        assert n == 0
        sheets.registrar_movimiento_detectado.assert_not_awaited()
        assert set(json.loads(p.read_text())) == {"1", "2"}

    def test_con_vistos_previos_registra_solo_lo_nuevo(self, tmp_path):
        import asyncio
        p = tmp_path / "mp_vistos_martin.json"
        p.write_text(json.dumps(["1"]))
        mp, sheets, claude = _mp_service([_pago("1"), _pago("2")]), _sheets_service(), _claude_service()

        n = asyncio.run(detectar_movimientos_pendientes(
            mp, sheets, claude, {}, str(p), avisar_telegram=True, baseline_si_no_hay_vistos=True))

        assert n == 1
        assert sheets.registrar_movimiento_detectado.call_count == 1


class TestCorridasSiguientes:
    def test_puede_marcar_para_aviso_telegram_sin_cambiar_el_flujo_default(self, tmp_path):
        import asyncio
        p = tmp_path / "mp_vistos_martin.json"
        p.write_text(json.dumps([]))
        mp, sheets, claude = _mp_service([_pago("1")]), _sheets_service(), _claude_service()

        asyncio.run(_run(mp, sheets, claude, str(p), avisar_telegram=True))

        assert sheets.registrar_movimiento_detectado.await_args.kwargs["avisar_telegram"] is True

    def test_detecta_solo_lo_nuevo(self, tmp_path):
        import asyncio
        p = tmp_path / "mp_vistos_dani.json"
        p.write_text(json.dumps(["1"]))
        pagos = [_pago("1"), _pago("2", descripcion="Farmacia")]
        mp, sheets, claude = _mp_service(pagos), _sheets_service(), _claude_service(categoria="Farmacia")

        n = asyncio.run(_run(mp, sheets, claude, str(p)))

        assert n == 1
        claude.clasificar_gasto.assert_awaited_once_with(
            "Farmacia", diccionario_bot={}, sheets_service=sheets)
        sheets.registrar_movimiento_detectado.assert_called_once_with(
            "MP", "2", "gasto", "Farmacia (Farmacia)", 1000, fecha_real="2026-07-30",
            categoria_sugerida="Farmacia")
        assert set(json.loads(p.read_text())) == {"1", "2"}

    def test_ignora_movimientos_de_fondeo_propio(self, tmp_path):
        import asyncio
        p = tmp_path / "mp_vistos_dani.json"
        p.write_text(json.dumps([]))
        pagos = [_pago("1", operation_type="account_fund")]
        mp, sheets, claude = _mp_service(pagos), _sheets_service(), _claude_service()

        n = asyncio.run(_run(mp, sheets, claude, str(p)))

        assert n == 0
        sheets.registrar_movimiento_detectado.assert_not_called()
        assert "1" in json.loads(p.read_text())  # visto igual, no vuelve a evaluarlo

    def test_transferencia_recibida_arma_detalle_con_quien(self, tmp_path):
        # detalle = quien a secas (no una oración) -- mismo formato que ya
        # usa mp_watcher.py (ago-11), necesario para que el diccionario
        # aprendido por un canal sirva en el otro. Descarta el
        # "description" crudo de MP (casi siempre "Varios", sin sentido).
        import asyncio
        p = tmp_path / "mp_vistos_dani.json"
        p.write_text(json.dumps([]))
        pagos = [_pago("1", operation_type="money_transfer", monto=5000,
                        collector_id="555", payer_id="999", payer_email="tercero@x.com",
                        descripcion="Varios")]
        mp, sheets, claude = _mp_service(pagos, mi_user_id="555"), _sheets_service(), _claude_service()

        n = asyncio.run(_run(mp, sheets, claude, str(p)))

        assert n == 1
        claude.clasificar_gasto.assert_awaited_once_with(
            "tercero@x.com", diccionario_bot={}, sheets_service=sheets)
        sheets.registrar_movimiento_detectado.assert_called_once_with(
            "MP", "1", "recibida", "tercero@x.com", 5000, fecha_real="2026-07-30",
            categoria_sugerida="Supermercado")

    def test_transferencia_recibida_sin_match_en_diccionario_no_sugiere(self, tmp_path):
        # Bug real (ago-11, reportado por Martin con captura): antes de
        # este fix nunca se consultaba el diccionario para transferencias
        # -- categoria_sugerida quedaba SIEMPRE vacía, sin importar cuántas
        # veces se hubiera categorizado a la misma persona antes. Este test
        # cubre el caso sin match (Claude sin_match); el de con match ya
        # queda cubierto arriba con _claude_service() devolviendo categoría.
        import asyncio
        p = tmp_path / "mp_vistos_dani.json"
        p.write_text(json.dumps([]))
        pagos = [_pago("1", operation_type="money_transfer", monto=5000,
                        collector_id="555", payer_id="999", payer_email="desconocido@x.com",
                        descripcion="Varios")]
        mp, sheets = _mp_service(pagos, mi_user_id="555"), _sheets_service()
        claude = MagicMock()
        claude.clasificar_gasto = AsyncMock(return_value={"categoria": None, "metodo": "sin_match"})

        n = asyncio.run(_run(mp, sheets, claude, str(p)))

        assert n == 1
        sheets.registrar_movimiento_detectado.assert_called_once_with(
            "MP", "1", "recibida", "desconocido@x.com", 5000, fecha_real="2026-07-30",
            categoria_sugerida="")

    def test_transferencia_enviada_no_tiene_destinatario_disponible(self, tmp_path):
        # MP no expone el destinatario cuando SOS VOS quien envía (confirmado
        # contra la API real, jul-30) -- payer_email nunca viene poblado acá,
        # a diferencia de "recibida". El detalle queda genérico a propósito,
        # no un "Varios" sin sentido.
        import asyncio
        p = tmp_path / "mp_vistos_dani.json"
        p.write_text(json.dumps([]))
        pagos = [_pago("1", operation_type="money_transfer", monto=7000,
                        collector_id=None, payer_id=None, payer_email=None,
                        descripcion="Varios")]
        mp, sheets, claude = _mp_service(pagos, mi_user_id="555"), _sheets_service(), _claude_service()

        n = asyncio.run(_run(mp, sheets, claude, str(p)))

        assert n == 1
        sheets.registrar_movimiento_detectado.assert_called_once_with(
            "MP", "1", "enviada", "Transferencia enviada", 7000, fecha_real="2026-07-30",
            categoria_sugerida="")

    def test_sin_pagos_no_rompe(self, tmp_path):
        import asyncio
        p = tmp_path / "mp_vistos_dani.json"
        p.write_text(json.dumps([]))
        mp, sheets, claude = _mp_service([]), _sheets_service(), _claude_service()

        n = asyncio.run(_run(mp, sheets, claude, str(p)))

        assert n == 0
        sheets.registrar_movimiento_detectado.assert_not_called()

    def test_falla_real_de_la_api_propaga_conexion_rota_no_cero_silencioso(self, tmp_path):
        # Bug real (1-sep-26, hallado por Codex): ultimos_pagos devuelve
        # None cuando la API falla de verdad (token inválido, MP caído) --
        # distinto de [] (sin pagos). El caller hacía "if not pagos: return
        # 0", tratando ambos casos igual: una falla real de la API quedaba
        # indistinguible de "no hay pagos nuevos", sin ningún aviso.
        import asyncio
        p = tmp_path / "mp_vistos_dani.json"
        p.write_text(json.dumps([]))
        mp, sheets, claude = _mp_service(None), _sheets_service(), _claude_service()

        with pytest.raises(ConexionMPRota):
            asyncio.run(_run(mp, sheets, claude, str(p)))

        sheets.registrar_movimiento_detectado.assert_not_called()

    def test_falla_de_claude_no_rompe_y_deja_detalle_sin_categoria(self, tmp_path):
        import asyncio
        p = tmp_path / "mp_vistos_dani.json"
        p.write_text(json.dumps([]))
        pagos = [_pago("1", descripcion="Comercio raro")]
        mp, sheets = _mp_service(pagos), _sheets_service()
        claude = MagicMock()
        claude.clasificar_gasto = AsyncMock(side_effect=RuntimeError("Claude caído"))

        n = asyncio.run(_run(mp, sheets, claude, str(p)))

        assert n == 1
        sheets.registrar_movimiento_detectado.assert_called_once_with(
            "MP", "1", "gasto", "Comercio raro", 1000, fecha_real="2026-07-30",
            categoria_sugerida="")
