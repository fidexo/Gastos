"""
tests/test_gmail_watcher_webapp.py — services/gmail_watcher_webapp.py.

Jul-31: detección de mails BNA para un usuario secundario de la webapp
(ej. Dani), SIN Telegram -- mismo patrón que test_mp_watcher_webapp.py.
`buscar_mensajes_bna` (llama a la API real de Gmail) se monkeypatchea acá
-- ya tiene su propio contrato probado indirectamente vía
tests/test_bna_parser.py (clasificar_mail/parsear); lo que se prueba acá
es la orquestación NUEVA: clasificar -> registrar PENDIENTE, primera
corrida silenciosa, dedup por vistos.

Correr: pytest tests/ -v
"""
import json
from unittest.mock import AsyncMock, MagicMock

import services.gmail_watcher_webapp as gww
from services.gmail_watcher_webapp import detectar_movimientos_pendientes

TEXTO_MASTER = (
    "Comercio: Cabify\n"
    "Importe: 4.500,00\n"
    "Fecha: 15/07/2026\n"
    "Cantidad cuotas: 01\n"
    "Estado: APROBADA\n"
)

TEXTO_TRANSFERENCIA = (
    "Te informamos que recibiste una transferencia.\n"
    "Importe $ 250.000,00\n"
    "Nombre del Originante TOMAS FERREYRA\n"
    "fue recibida el día 20/07/2026 a las 14:32:10\n"
)

TEXTO_TRANSFERENCIA_ENVIADA = (
    "Le informamos que se cursó con éxito el débito de la Transferencia "
    "generada el día 24/07/2026 a las 10:16:19 a través de Home Banking.\n"
    "Identificador de Transferencia\n1ABC00TEST000000000001\n"
    "Importe\n$ 10000\n"
    "CBU Débito \n0110000000000000000001\n"
    "CUIT del Destinatario\n20222222223\n"
    "Nombre del Destinatario\n"
    "CBU Crédito \n0000003100000000000002"
)

TEXTO_SANTANDER_PAGO = (
    "Monto$51.230,00\n"
    "Cuotas3\n"
    "ComercioEQUUS\n"
    "Fecha01/08/2026\n"
    "Hora14:34\n"
)

TEXTO_SANTANDER_TRANSFERENCIA = (
    "Destinatario27333333334\n"
    "Cuenta de origenCuenta en Pesos XXX-XXX 0001\n"
    "Importe$ 1.405.000,00\n"
    "Número de comprobante11112222\n"
)


def _sheets_service():
    sheets = MagicMock()
    # Sin contexto Postgres: MagicMock inventa atributos truthy y hacía que
    # mes_imputado_bna intentara conectarse durante ~30 s en cada test.
    sheets._database_url = None
    sheets._detected_movements_user_id = None
    sheets.registrar_movimiento_detectado = AsyncMock()
    sheets.cancelar_movimiento_pendiente = AsyncMock(return_value=False)
    sheets.buscar_transferencia_enviada_reciente = AsyncMock(return_value=False)
    sheets.limpiar_numero = lambda s: float(str(s).replace(".", "").replace(",", "."))
    return sheets


def _claude_service(categoria="Transportes"):
    claude = MagicMock()
    claude.clasificar_gasto = AsyncMock(return_value={"categoria": categoria, "metodo": "local"})
    return claude


async def _run(service, sheets, claude, vistos_path, diccionario_bot=None, avisar_telegram=False):
    # Mismo sentinel para BNA y Santander -- los tests de acá abajo
    # monkeypatchean buscar_mensajes_bna/buscar_mensajes_santander
    # directamente, así que a ninguno le importa la identidad real del
    # `service` (ver services/gmail_watcher_webapp.py: en producción SON
    # dos objetos distintos, a propósito, revisión de Codex 9-sep-26).
    return await detectar_movimientos_pendientes(
        service, service, sheets, claude, diccionario_bot or {}, vistos_path,
        avisar_telegram=avisar_telegram)


class TestPrimeraCorrida:
    def test_ya_registra_los_pendientes_sin_baseline_silencioso(self, tmp_path, monkeypatch):
        # Bug real (ago-13): un usuario secundario que RECIÉN conecta
        # Gmail espera ver su historial reciente como pendiente -- a
        # diferencia del watcher de Martin (bna_vistos.json), acá no hay
        # baseline silencioso en la primera corrida (ver docstring de
        # detectar_movimientos_pendientes). registrar_movimiento_detectado
        # ya serializa esta corrida contra cualquier otra en paralelo
        # (lock por spreadsheet, services/sheets.py), así que ya no hace
        # falta el baseline como protección.
        import asyncio
        p = tmp_path / "gmail_vistos_dani.json"  # no existe -> primera corrida
        monkeypatch.setattr(gww, "buscar_mensajes_santander", lambda service, vistos: [])
        monkeypatch.setattr(gww, "buscar_mensajes_bna",
                             lambda service, vistos: [("m1", "alertas@misconsultas.com.ar", "Aviso de consumo con tarjeta", TEXTO_MASTER)])
        sheets, claude = _sheets_service(), _claude_service()

        n = asyncio.run(_run(object(), sheets, claude, str(p)))

        assert n == 1
        sheets.registrar_movimiento_detectado.assert_called_once()
        assert set(json.loads(p.read_text())) == {"m1"}


class TestMailNoParseable:
    """Bug real (1-sep-26, hallado por Codex): un mail que matchea un
    remitente conocido (BNA/Santander) pero después no se puede parsear
    (el banco cambió el formato) se marcaba visto y se perdía para
    siempre -- solo un warning en el log, sin avisarle a nadie."""

    def test_bna_no_parseable_avisa_a_martin_y_lo_marca_visto(self, tmp_path, monkeypatch):
        import asyncio
        p = tmp_path / "gmail_vistos_dani.json"
        p.write_text(json.dumps([]))
        monkeypatch.setattr(gww, "buscar_mensajes_santander", lambda service, vistos: [])
        monkeypatch.setattr(gww, "buscar_mensajes_bna", lambda service, vistos: [
            ("m1", "alertas@misconsultas.com.ar", "Aviso de consumo con tarjeta", "texto sin los campos esperados")])
        avisar_mock = AsyncMock(return_value=True)
        monkeypatch.setattr(gww, "avisar_standalone", avisar_mock)
        sheets, claude = _sheets_service(), _claude_service()

        n = asyncio.run(_run(object(), sheets, claude, str(p)))

        assert n == 0
        sheets.registrar_movimiento_detectado.assert_not_called()
        avisar_mock.assert_awaited_once()
        assert "BNA" in avisar_mock.await_args.args[0]
        assert set(json.loads(p.read_text())) == {"m1"}  # marcado visto -- no se reintenta cada tick

    def test_santander_no_parseable_avisa_a_martin_y_lo_marca_visto(self, tmp_path, monkeypatch):
        import asyncio
        p = tmp_path / "gmail_vistos_dani.json"
        p.write_text(json.dumps([]))
        monkeypatch.setattr(gww, "buscar_mensajes_bna", lambda service, vistos: [])
        monkeypatch.setattr(gww, "buscar_mensajes_santander", lambda service, vistos: [
            ("s1", "mensajesyavisos@mails.santander.com.ar", "Pagaste $1,00", "texto sin los campos esperados")])
        avisar_mock = AsyncMock(return_value=True)
        monkeypatch.setattr(gww, "avisar_standalone", avisar_mock)
        sheets, claude = _sheets_service(), _claude_service()

        n = asyncio.run(_run(object(), sheets, claude, str(p)))

        assert n == 0
        sheets.registrar_movimiento_detectado.assert_not_called()
        avisar_mock.assert_awaited_once()
        assert "Santander" in avisar_mock.await_args.args[0]
        assert set(json.loads(p.read_text())) == {"s1"}


class TestCorridasSiguientes:
    def test_martin_deja_marca_para_notificador_local(self, tmp_path, monkeypatch):
        import asyncio
        p = tmp_path / "gmail_vistos_martin.json"
        p.write_text(json.dumps([]))
        monkeypatch.setattr(gww, "buscar_mensajes_santander", lambda service, vistos: [])
        monkeypatch.setattr(gww, "buscar_mensajes_bna", lambda service, vistos: [
            ("m1", "alertas@misconsultas.com.ar", "Aviso de consumo con tarjeta", TEXTO_MASTER)])
        sheets, claude = _sheets_service(), _claude_service()

        asyncio.run(_run(object(), sheets, claude, str(p), avisar_telegram=True))

        assert sheets.registrar_movimiento_detectado.await_args.kwargs["avisar_telegram"] is True

    def test_consumo_se_registra_como_gasto_con_categoria(self, tmp_path, monkeypatch):
        import asyncio
        p = tmp_path / "gmail_vistos_dani.json"
        p.write_text(json.dumps([]))
        monkeypatch.setattr(gww, "buscar_mensajes_santander", lambda service, vistos: [])
        monkeypatch.setattr(gww, "buscar_mensajes_bna",
                             lambda service, vistos: [("m1", "alertas@misconsultas.com.ar", "Aviso de consumo con tarjeta", TEXTO_MASTER)])
        sheets, claude = _sheets_service(), _claude_service(categoria="Transportes")

        n = asyncio.run(_run(object(), sheets, claude, str(p)))

        assert n == 1
        claude.clasificar_gasto.assert_awaited_once_with(
            "Cabify", diccionario_bot={}, sheets_service=sheets)
        sheets.registrar_movimiento_detectado.assert_called_once_with(
            "BNA", "m1", "gasto", "Cabify", 4500.0, fecha_real="15/07/2026",
            mes_sugerido="ago-26", categoria_sugerida="Transportes",
            tarjeta="MASTER", ultimos4="", cuotas=1, avisar_telegram=False, monto_total=None)
        assert "m1" in json.loads(p.read_text())

    def test_transferencia_recibida_arma_detalle_con_quien(self, tmp_path, monkeypatch):
        import asyncio
        p = tmp_path / "gmail_vistos_dani.json"
        p.write_text(json.dumps([]))
        monkeypatch.setattr(gww, "buscar_mensajes_santander", lambda service, vistos: [])
        monkeypatch.setattr(gww, "buscar_mensajes_bna",
                             lambda service, vistos: [("m1", "noreply@bnainfo.bna.com.ar", "Transferencia Acreditada", TEXTO_TRANSFERENCIA)])
        sheets, claude = _sheets_service(), _claude_service()

        n = asyncio.run(_run(object(), sheets, claude, str(p)))

        assert n == 1
        claude.clasificar_gasto.assert_awaited_once_with(
            "TOMAS FERREYRA", diccionario_bot={}, sheets_service=sheets)
        # detalle = quien a secas (no una oración) -- mismo motivo que
        # mp_watcher_webapp.py: el diccionario matchea por substring, así
        # que lo aprendido en Telegram (bare quien) sirve acá también.
        # categoria_sugerida viene de clasificar_gasto(quien, ...), igual
        # que un consumo (ago-11, antes siempre quedaba vacía acá).
        sheets.registrar_movimiento_detectado.assert_called_once_with(
            "BNA", "m1", "recibida", "TOMAS FERREYRA", 250000.0, fecha_real="20/07/2026",
            categoria_sugerida="Transportes", avisar_telegram=False)

    def test_transferencia_recibida_sin_match_en_diccionario_no_sugiere(self, tmp_path, monkeypatch):
        # Bug real (ago-11, reportado por Martin con captura de pantalla,
        # visto primero en MP): antes de este fix nunca se consultaba el
        # diccionario para transferencias -- categoria_sugerida quedaba
        # SIEMPRE vacía. Este test cubre el caso sin match.
        import asyncio
        p = tmp_path / "gmail_vistos_dani.json"
        p.write_text(json.dumps([]))
        monkeypatch.setattr(gww, "buscar_mensajes_santander", lambda service, vistos: [])
        monkeypatch.setattr(gww, "buscar_mensajes_bna",
                             lambda service, vistos: [("m1", "noreply@bnainfo.bna.com.ar", "Transferencia Acreditada", TEXTO_TRANSFERENCIA)])
        sheets = _sheets_service()
        claude = MagicMock()
        claude.clasificar_gasto = AsyncMock(return_value={"categoria": None, "metodo": "sin_match"})

        n = asyncio.run(_run(object(), sheets, claude, str(p)))

        assert n == 1
        sheets.registrar_movimiento_detectado.assert_called_once_with(
            "BNA", "m1", "recibida", "TOMAS FERREYRA", 250000.0, fecha_real="20/07/2026",
            categoria_sugerida="", avisar_telegram=False)

    def test_transferencia_enviada_usa_cbu_destino_como_detalle(self, tmp_path, monkeypatch):
        # ago-17, pedido real de Martin: BNA nunca manda el nombre del
        # destinatario en una "enviada" (confirmado contra un mail real),
        # pero sí el CBU de destino -- antes se tiraba, el detalle quedaba
        # en un "Transferencia enviada" genérico sin ningún dato de a quién.
        import asyncio
        p = tmp_path / "gmail_vistos_dani.json"
        p.write_text(json.dumps([]))
        monkeypatch.setattr(gww, "buscar_mensajes_santander", lambda service, vistos: [])
        monkeypatch.setattr(gww, "buscar_mensajes_bna", lambda service, vistos: [
            ("m1", "noreply@bnainfo.bna.com.ar", "Transferencia Debitada", TEXTO_TRANSFERENCIA_ENVIADA)])
        sheets, claude = _sheets_service(), _claude_service()

        n = asyncio.run(_run(object(), sheets, claude, str(p)))

        assert n == 1
        sheets.registrar_movimiento_detectado.assert_called_once_with(
            "BNA", "m1", "enviada", "Transferencia enviada a 0000003100000000000002", 10000.0,
            fecha_real="24/07/2026", categoria_sugerida="", avisar_telegram=False)

    def test_transferencia_enviada_duplicada_no_se_registra(self, tmp_path, monkeypatch):
        # ago-26: BNA manda dos mails (viejo + nuevo formato) para la
        # misma transferencia saliente -- si ya hay una "enviada" reciente
        # del mismo monto, esta se descarta pero igual se marca vista
        # (si no, se reintentaría en cada corrida siguiente para siempre).
        import asyncio
        p = tmp_path / "gmail_vistos_dani.json"
        p.write_text(json.dumps([]))
        monkeypatch.setattr(gww, "buscar_mensajes_santander", lambda service, vistos: [])
        monkeypatch.setattr(gww, "buscar_mensajes_bna", lambda service, vistos: [
            ("m1", "noreply@bnainfo.bna.com.ar", "Transferencia Debitada", TEXTO_TRANSFERENCIA_ENVIADA)])
        sheets, claude = _sheets_service(), _claude_service()
        sheets.buscar_transferencia_enviada_reciente = AsyncMock(return_value=True)

        n = asyncio.run(_run(object(), sheets, claude, str(p)))

        assert n == 0
        sheets.buscar_transferencia_enviada_reciente.assert_awaited_once_with("BNA", "enviada", 10000.0)
        sheets.registrar_movimiento_detectado.assert_not_called()
        assert "m1" in json.loads(p.read_text())

    def test_mail_que_no_matchea_ningun_patron_no_se_marca_visto(self, tmp_path, monkeypatch):
        import asyncio
        p = tmp_path / "gmail_vistos_dani.json"
        p.write_text(json.dumps([]))
        monkeypatch.setattr(gww, "buscar_mensajes_santander", lambda service, vistos: [])
        monkeypatch.setattr(gww, "buscar_mensajes_bna",
                             lambda service, vistos: [("m1", "otro@x.com", "publicidad", "sin nada relevante")])
        sheets, claude = _sheets_service(), _claude_service()

        n = asyncio.run(_run(object(), sheets, claude, str(p)))

        assert n == 0
        sheets.registrar_movimiento_detectado.assert_not_called()
        assert "m1" not in json.loads(p.read_text())

    def test_sin_mensajes_no_rompe(self, tmp_path, monkeypatch):
        import asyncio
        p = tmp_path / "gmail_vistos_dani.json"
        p.write_text(json.dumps([]))
        monkeypatch.setattr(gww, "buscar_mensajes_santander", lambda service, vistos: [])
        monkeypatch.setattr(gww, "buscar_mensajes_bna", lambda service, vistos: [])
        sheets, claude = _sheets_service(), _claude_service()

        n = asyncio.run(_run(object(), sheets, claude, str(p)))

        assert n == 0
        sheets.registrar_movimiento_detectado.assert_not_called()

    def test_falla_de_claude_no_rompe_y_deja_detalle_sin_categoria(self, tmp_path, monkeypatch):
        import asyncio
        p = tmp_path / "gmail_vistos_dani.json"
        p.write_text(json.dumps([]))
        monkeypatch.setattr(gww, "buscar_mensajes_santander", lambda service, vistos: [])
        monkeypatch.setattr(gww, "buscar_mensajes_bna",
                             lambda service, vistos: [("m1", "alertas@misconsultas.com.ar", "Aviso de consumo con tarjeta", TEXTO_MASTER)])
        sheets = _sheets_service()
        claude = MagicMock()
        claude.clasificar_gasto = AsyncMock(side_effect=RuntimeError("Claude caído"))

        n = asyncio.run(_run(object(), sheets, claude, str(p)))

        assert n == 1
        sheets.registrar_movimiento_detectado.assert_called_once_with(
            "BNA", "m1", "gasto", "Cabify", 4500.0, fecha_real="15/07/2026",
            mes_sugerido="ago-26", categoria_sugerida="", tarjeta="MASTER",
            ultimos4="", cuotas=1, avisar_telegram=False, monto_total=None)


class TestCompraReversada:
    """ago-17: compra + reversa del mismo consumo (dos mails de BNA) se
    anulan entre sí -- pedido real de Martin tras encontrar el par en
    Registros. Ninguna de las dos queda como gasto."""

    TEXTO_COMPRA = (
        "Comercio: Cabify\nImporte: 4.500,00\nFecha: 15/07/2026\n"
        "Cantidad cuotas: 01\nEstado: APROBADA\nTipo de Movimiento: COMPRA\n"
    )
    TEXTO_REVERSA = (
        "Comercio: Cabify\nImporte: 4.500,00\nFecha: 15/07/2026\n"
        "Cantidad cuotas: 01\nEstado: APROBADA\n"
        "Tipo de Movimiento: COMPRA REVERSADA\n"
    )

    def test_compra_y_reversa_en_el_mismo_lote_no_registran_nada(self, tmp_path, monkeypatch):
        import asyncio
        p = tmp_path / "gmail_vistos_dani.json"
        p.write_text(json.dumps([]))
        monkeypatch.setattr(gww, "buscar_mensajes_santander", lambda service, vistos: [])
        monkeypatch.setattr(gww, "buscar_mensajes_bna", lambda service, vistos: [
            ("m_reversa", "alertas@misconsultas.com.ar", "Aviso de consumo con tarjeta", self.TEXTO_REVERSA),
            ("m_compra", "alertas@misconsultas.com.ar", "Aviso de consumo con tarjeta", self.TEXTO_COMPRA),
        ])
        sheets, claude = _sheets_service(), _claude_service()

        n = asyncio.run(_run(object(), sheets, claude, str(p)))

        assert n == 0
        sheets.registrar_movimiento_detectado.assert_not_called()
        sheets.cancelar_movimiento_pendiente.assert_not_called()
        assert {"m_reversa", "m_compra"} <= set(json.loads(p.read_text()))

    def test_reversa_sin_compra_en_el_lote_cancela_la_pendiente_en_la_hoja(self, tmp_path, monkeypatch):
        import asyncio
        p = tmp_path / "gmail_vistos_dani.json"
        p.write_text(json.dumps([]))
        monkeypatch.setattr(gww, "buscar_mensajes_santander", lambda service, vistos: [])
        monkeypatch.setattr(gww, "buscar_mensajes_bna", lambda service, vistos: [
            ("m_reversa", "alertas@misconsultas.com.ar", "Aviso de consumo con tarjeta", self.TEXTO_REVERSA),
        ])
        sheets, claude = _sheets_service(), _claude_service()
        sheets.cancelar_movimiento_pendiente = AsyncMock(return_value=True)

        n = asyncio.run(_run(object(), sheets, claude, str(p)))

        assert n == 0
        sheets.registrar_movimiento_detectado.assert_not_called()
        sheets.cancelar_movimiento_pendiente.assert_called_once_with(
            "BNA", "Cabify", 4500.0, tarjeta="MASTER", ultimos4="")
        assert "m_reversa" in json.loads(p.read_text())

    def test_reversa_no_se_marca_vista_si_cancelar_falla_por_error_operativo(self, tmp_path, monkeypatch):
        """Hallazgo real (auditoría cruzada 19-sep-26, revisión de Codex): si
        cancelar_movimiento_pendiente tira una excepción operativa (Postgres
        caído/timeout, no "no había compra que cancelar"), el mail NO debe
        marcarse visto -- antes se marcaba igual, y la reversa se perdía para
        siempre: la compra revertida por el banco quedaba disponible para
        cargarse como gasto real, sin ninguna corrida futura que reintentara
        la cancelación."""
        import asyncio
        p = tmp_path / "gmail_vistos_dani.json"
        p.write_text(json.dumps([]))
        monkeypatch.setattr(gww, "buscar_mensajes_santander", lambda service, vistos: [])
        monkeypatch.setattr(gww, "buscar_mensajes_bna", lambda service, vistos: [
            ("m_reversa", "alertas@misconsultas.com.ar", "Aviso de consumo con tarjeta", self.TEXTO_REVERSA),
        ])
        sheets, claude = _sheets_service(), _claude_service()
        sheets.cancelar_movimiento_pendiente = AsyncMock(side_effect=RuntimeError("timeout"))

        n = asyncio.run(_run(object(), sheets, claude, str(p)))

        assert n == 0
        sheets.cancelar_movimiento_pendiente.assert_called_once()
        assert "m_reversa" not in json.loads(p.read_text())

    def test_reversa_no_se_marca_vista_si_llega_antes_que_la_compra(self, tmp_path, monkeypatch):
        """Hallazgo real (auditoría cruzada 20/21-sep-26): cancelar_movimiento_
        pendiente devolviendo False (no una excepción) puede significar "ya
        se cargó" O "la reversa llegó antes que la compra" -- antes se
        marcaba vista en ambos casos por igual, así que si la compra llegaba
        en una corrida posterior quedaba PENDIENTE sin nada que la cancele y
        podía aceptarse como gasto real. Ahora, igual que el error operativo,
        no se marca vista para poder reintentar cuando la compra llegue."""
        import asyncio
        p = tmp_path / "gmail_vistos_dani.json"
        p.write_text(json.dumps([]))
        monkeypatch.setattr(gww, "buscar_mensajes_santander", lambda service, vistos: [])
        monkeypatch.setattr(gww, "buscar_mensajes_bna", lambda service, vistos: [
            ("m_reversa", "alertas@misconsultas.com.ar", "Aviso de consumo con tarjeta", self.TEXTO_REVERSA),
        ])
        sheets, claude = _sheets_service(), _claude_service()
        sheets.cancelar_movimiento_pendiente = AsyncMock(return_value=False)

        n = asyncio.run(_run(object(), sheets, claude, str(p)))

        assert n == 0
        sheets.cancelar_movimiento_pendiente.assert_called_once()
        assert "m_reversa" not in json.loads(p.read_text())

    TEXTO_COMPRA_VISA = (
        "Queremos informarte que registramos una autorización de consumo "
        "de $ 4.500,00 en el establecimiento Cabify , "
        "el día 15/07/2026 a las 11:56hs con la tarjeta de "
        "VALENZUELA FERREYRA finalizada en 7101"
    )

    def test_reversa_de_una_tarjeta_no_cancela_la_compra_de_otra(self, tmp_path, monkeypatch):
        """Hallazgo real de Codex (18-sep-26): reversas_pendientes se
        indexaba solo por (comercio, monto) -- una reversa Mastercard podía
        anular en el mismo lote la compra VISA equivocada de igual
        comercio/importe, con Mastercard quedando registrada por error (nunca
        cancelada de verdad). La clave ahora incluye la tarjeta."""
        import asyncio
        p = tmp_path / "gmail_vistos_dani.json"
        p.write_text(json.dumps([]))
        monkeypatch.setattr(gww, "buscar_mensajes_santander", lambda service, vistos: [])
        monkeypatch.setattr(gww, "buscar_mensajes_bna", lambda service, vistos: [
            ("m_reversa_master", "alertas@misconsultas.com.ar", "Aviso de consumo con tarjeta", self.TEXTO_REVERSA),
            # Visa antes que Mastercard a propósito: con el bug viejo, la
            # primera compra en iterar "ganaba" la cancelación sin importar
            # la tarjeta.
            ("m_compra_visa", "alertas@infomistarjetas.com", "Novedades de tus transacciones", self.TEXTO_COMPRA_VISA),
            ("m_compra_master", "alertas@misconsultas.com.ar", "Aviso de consumo con tarjeta", self.TEXTO_COMPRA),
        ])
        sheets, claude = _sheets_service(), _claude_service()

        n = asyncio.run(_run(object(), sheets, claude, str(p)))

        assert n == 1
        sheets.registrar_movimiento_detectado.assert_called_once()
        assert sheets.registrar_movimiento_detectado.call_args.kwargs["tarjeta"] == "VISA"
        sheets.cancelar_movimiento_pendiente.assert_not_called()


class TestSantander:
    """ago-3: Dani banca con Santander, no BNA -- mismo dispatcher,
    remitente/formato distinto (finance/santander_parser.py)."""

    def test_pago_se_registra_como_gasto_con_categoria(self, tmp_path, monkeypatch):
        import asyncio
        p = tmp_path / "gmail_vistos_dani.json"
        p.write_text(json.dumps([]))
        monkeypatch.setattr(gww, "buscar_mensajes_bna", lambda service, vistos: [])
        monkeypatch.setattr(
            gww, "buscar_mensajes_santander",
            lambda service, vistos: [("m1", "mensajesyavisos@mails.santander.com.ar",
                                       "Pagaste $51.230,00", TEXTO_SANTANDER_PAGO)])
        sheets, claude = _sheets_service(), _claude_service(categoria="Compras")

        n = asyncio.run(_run(object(), sheets, claude, str(p)))

        assert n == 1
        # Sin "Tarjeta ... terminada en NNNN" en el mail (fixture real sin
        # ese dato) -- tarjeta/ultimos4/mes_sugerido quedan vacíos, pero
        # cuotas SÍ viene siempre (default 1 del parser). Ver el test de
        # abajo para el caso CON tarjeta, donde antes se perdía en silencio.
        sheets.registrar_movimiento_detectado.assert_called_once_with(
            "SANTANDER", "m1", "gasto", "EQUUS (Compras)", round(51230 / 3), fecha_real="01/08/2026",
            mes_sugerido="", categoria_sugerida="Compras", tarjeta="", ultimos4="", cuotas=3,
            monto_total=51230.0)
        assert "m1" in json.loads(p.read_text())

    def test_pago_con_tarjeta_conserva_cuotas_ultimos4_y_tarjeta(self, tmp_path, monkeypatch):
        """Bug real (ago-18): el mail de Santander trae tarjeta/últimos4/
        cuotas igual que el de BNA (finance/santander_parser.py), pero se
        descartaban en silencio acá antes de llegar a MOVIMIENTOS DETECTADOS
        -- un consumo Santander en cuotas quedaba sin ese dato en ningún
        lado. Ver Skills/webapp-frontend."""
        import asyncio
        texto = (
            "Monto$30.000,00\nCuotas3\nComercioMEGATONE\nFecha01/08/2026\nHora10:00\n"
            "Realizaste un consumo con la Tarjeta Visa terminada en 4321\n"
        )
        p = tmp_path / "gmail_vistos_dani.json"
        p.write_text(json.dumps([]))
        monkeypatch.setattr(gww, "buscar_mensajes_bna", lambda service, vistos: [])
        monkeypatch.setattr(
            gww, "buscar_mensajes_santander",
            lambda service, vistos: [("m2", "mensajesyavisos@mails.santander.com.ar",
                                       "Pagaste $30.000,00", texto)])
        sheets, claude = _sheets_service(), _claude_service(categoria="Hogar")
        # mes_imputado_bna lee VENCIMIENTOS -- sin esto, get_all_records()
        # devuelve un MagicMock no iterable y la excepción tumba todo el
        # registro (n quedaría en 0, escondiendo el bug real en vez de
        # probarlo). Vacía = mismo fallback que "tarjeta sin VENCIMIENTOS".
        sheets._get_spreadsheet.return_value.worksheet.return_value.get_all_records.return_value = []

        n = asyncio.run(_run(object(), sheets, claude, str(p)))

        assert n == 1
        kwargs = sheets.registrar_movimiento_detectado.call_args.kwargs
        assert kwargs["tarjeta"] == "Visa"
        assert kwargs["ultimos4"] == "4321"
        assert kwargs["cuotas"] == 3
        assert kwargs["mes_sugerido"]  # fallback calendario, no vacío

    def test_transferencia_enviada_arma_detalle_con_destinatario(self, tmp_path, monkeypatch):
        import asyncio
        p = tmp_path / "gmail_vistos_dani.json"
        p.write_text(json.dumps([]))
        monkeypatch.setattr(gww, "buscar_mensajes_bna", lambda service, vistos: [])
        monkeypatch.setattr(
            gww, "buscar_mensajes_santander",
            lambda service, vistos: [("m1", "mensajesyavisos@mails.santander.com.ar",
                                       "Aviso de transferencia", TEXTO_SANTANDER_TRANSFERENCIA)])
        sheets, claude = _sheets_service(), _claude_service()

        n = asyncio.run(_run(object(), sheets, claude, str(p)))

        assert n == 1
        # Santander SÍ expone destinatario en una "enviada" (a diferencia
        # de BNA/MP) -- clasifica igual, detalle = destinatario a secas.
        sheets.registrar_movimiento_detectado.assert_called_once_with(
            "SANTANDER", "m1", "enviada", "27333333334", 1405000.0, fecha_real="",
            categoria_sugerida="Transportes")

    def test_primera_corrida_ya_registra_bna_y_santander(self, tmp_path, monkeypatch):
        import asyncio
        p = tmp_path / "gmail_vistos_dani.json"  # no existe -> primera corrida
        monkeypatch.setattr(
            gww, "buscar_mensajes_bna",
            lambda service, vistos: [("m1", "alertas@misconsultas.com.ar",
                                       "Aviso de consumo con tarjeta", TEXTO_MASTER)])
        monkeypatch.setattr(
            gww, "buscar_mensajes_santander",
            lambda service, vistos: [("m2", "mensajesyavisos@mails.santander.com.ar",
                                       "Pagaste $51.230,00", TEXTO_SANTANDER_PAGO)])
        sheets, claude = _sheets_service(), _claude_service()

        n = asyncio.run(_run(object(), sheets, claude, str(p)))

        assert n == 2
        assert sheets.registrar_movimiento_detectado.call_count == 2
        assert set(json.loads(p.read_text())) == {"m1", "m2"}

    def test_mail_de_santander_no_reconocido_no_se_marca_visto(self, tmp_path, monkeypatch):
        import asyncio
        p = tmp_path / "gmail_vistos_dani.json"
        p.write_text(json.dumps([]))
        monkeypatch.setattr(gww, "buscar_mensajes_bna", lambda service, vistos: [])
        monkeypatch.setattr(
            gww, "buscar_mensajes_santander",
            lambda service, vistos: [("m1", "mensajesyavisos@mails.santander.com.ar",
                                       "Novedades de tu cuenta", "sin nada relevante")])
        sheets, claude = _sheets_service(), _claude_service()

        n = asyncio.run(_run(object(), sheets, claude, str(p)))

        assert n == 0
        sheets.registrar_movimiento_detectado.assert_not_called()
        assert "m1" not in json.loads(p.read_text())
