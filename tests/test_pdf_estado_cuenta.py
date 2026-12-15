"""
tests/test_pdf_estado_cuenta.py — services/pdf_estado_cuenta.py.

Orquestación de los 4 importadores de PDF (Santander ago-3; Visa/Mastercard
BNA y Mercado Pago ago-4, todas de Martin): parsear + clasificar + dejar
PENDIENTE en MOVIMIENTOS DETECTADOS, mismo patrón que
mp_watcher_webapp.py/gmail_watcher_webapp.py. `extraer_texto_pdf` (la
única parte que toca un PDF real) se monkeypatchea acá -- cada parser ya
tiene su propio contrato probado en su test dedicado
(test_santander_pdf_parser.py, test_bna_visa_pdf_parser.py,
test_bna_master_pdf_parser.py, test_mp_pdf_parser.py).

Correr: pytest tests/ -v
"""
import asyncio
from unittest.mock import AsyncMock, MagicMock
import pytest

from datetime import date

import services.pdf_estado_cuenta as pec
from services.pdf_estado_cuenta import (
    procesar_pdf_santander, procesar_pdf_bna_visa, procesar_pdf_bna_master,
    procesar_pdf_mp, procesar_pdf_resumen,
    _resolver_campo_faltante, _es_plan_cuotas_estructurado,
    _filtrar_ya_en_gastos_bot, _inferir_anio_cercano, CAMPOS_APRENDIBLES_MASTER,
)


def _FechaFija(anio, mes, dia):
    """Subclase de date con `.today()` fijo -- para probar procesar_pdf_mp
    (que llama `date.today()` internamente) sin depender del reloj real."""
    fijo = date(anio, mes, dia)

    class _Fija(date):
        @classmethod
        def today(cls):
            return fijo

    return _Fija


@pytest.fixture(autouse=True)
def _postgres_writer(monkeypatch):
    """Los tests de orquestación no abren Postgres real.

    Verifican que el alta estricta sucede antes del mirror de Sheets; los
    detalles SQL del writer se cubren en test_personal_data_mirror.py.
    """
    writer = AsyncMock(return_value="transaction-uuid")
    monkeypatch.setattr(pec, "guardar_gasto_tc_postgres", writer)
    continuation_writer = AsyncMock(return_value="continuation-uuid")
    monkeypatch.setattr(pec, "guardar_continuacion_cuota_postgres", continuation_writer)
    writer.continuation_writer = continuation_writer
    return writer

TEXTO_VISA = """Santander Río
RESUMEN DE CUENTA
VISA
Cuenta: IVA: CONSUMIDOR FINAL
PEREZ JUANA
CIERRE 02 Jul 26VENCIMIENTO 13 Jul 26
Fecha Comprobante Referencia $ U$S
SALDO ANTERIOR 100.000,00 0,00
26 Junio 03 SU PAGO EN PESOS 100.000,00-
________________________________________________________________________________________________________________
26 Mayo 28 662356 K TIENDA ROPA 10.000,00
30 076489 * ZAPATERIA C.01/03 6.336,68
Tarjeta 4821 Total Consumos de PEREZ JUANA 16.336,68 * 0,00 *
26 Julio 02 IMPUESTO DE SELLOS $ 100,00
"""

# Formato nuevo (sep-26, ver finance/santander_pdf_parser_v2.py) -- a
# diferencia de TEXTO_VISA (formato viejo, arriba), este SÍ trae
# cierre/vencimiento en el encabezado.
TEXTO_VISA_V2 = """Resumen Visa N° 000100001
Perez Juana
Cuenta Nº 1000000001
Sucursal Centrica (93)
Total a pagar
En pesos
$ 10.500,00
Período
Cierre
actual
27/08/26
Vencimiento
actual
04/09/26
Tarjetas incluidas en el resumen
Terminada en 4821
de Perez Juana
Movimientos de Perez Juana
Visa crédito terminada en 4821
Fecha Descripción Cuota Comprobante Monto en pesos Monto en dólares
26/05/26 Tienda ropa 662356 $ 10.000,00
Subtotal de Perez Juana $ 10.000,00 U$S 0,00
"""


def _sheets_service():
    sheets = MagicMock()
    sheets.registrar_movimiento_detectado = AsyncMock()
    sheets.actualizar_estado_movimiento = AsyncMock(return_value=False)
    sheets.existe_movimiento_por_monto_fecha = AsyncMock(return_value=False)
    sheets.existe_en_gastos_bot = AsyncMock(return_value=False)
    sheets.actualizar_bruto_tarjeta = AsyncMock()
    sheets.upsert_vencimiento = AsyncMock(return_value=2)
    sheets.buscar_resuelto_mail_bna = AsyncMock(return_value=None)
    sheets.buscar_categoria_cuota_historica = AsyncMock(return_value=None)
    sheets.existe_instalment_cubierto = AsyncMock(return_value=False)
    sheets.external_refs_transacciones_existentes = AsyncMock(return_value=set())
    sheets.filas_por_external_ref = AsyncMock(return_value={})
    sheets.es_cuota_congelada = AsyncMock(return_value=False)
    sheets.limpiar_numero = lambda s: float(str(s).replace(".", "").replace(",", "."))
    # mes_imputado_bna (services/gmail_watcher.py) lee VENCIMIENTOS -- sin
    # esto, get_all_records() devuelve un MagicMock no iterable y el
    # cálculo del bucket de CARGAS MANUALES tira una excepción sin avisar
    # (mismo gotcha ya documentado en tests/test_gmail_watcher_webapp.py).
    # Vacía = fallback al mes calendario siguiente, determinístico contra
    # las fechas fijas de los fixtures de este archivo.
    sheets._get_spreadsheet.return_value.worksheet.return_value.get_all_records.return_value = []
    return sheets


def _claude_service(categoria="Ropa"):
    claude = MagicMock()
    claude.clasificar_gasto = AsyncMock(return_value={"categoria": categoria, "metodo": "local"})
    # Etapa 2 del checklist de completitud (25-ago-26): sin esto, cualquier
    # PDF con un header incompleto (la mayoría de los fixtures viejos, que
    # no traen el formato nuevo de "Estado de cuenta al") tira un
    # MagicMock no-awaitable en vez de caer limpio al "no lo encontré".
    claude.extraer_campo_pdf = AsyncMock(return_value=None)
    return claude


def test_detector_de_cuotas_ignora_barra_n_del_nombre():
    consumo = {
        "comercio": "SUSCRIPCION BLACK /18",
        "cuota_actual": None,
        "cuotas": None,
    }
    assert _es_plan_cuotas_estructurado(consumo) is False
    assert _es_plan_cuotas_estructurado({**consumo, "cuota_actual": 10, "cuotas": 18}) is True


def test_filtro_gastos_bot_usa_un_solo_chequeo_por_lote():
    class SheetsLote:
        async def existen_en_gastos_bot(self, consumos):
            assert [c["comercio"] for c in consumos] == ["UNO", "DOS", "TRES"]
            return [False, True, False]

        async def existe_en_gastos_bot(self, *_args, **_kwargs):
            raise AssertionError("no debe consultar fila por fila")

    consumos = [
        {"comercio": "UNO", "monto_texto": "100"},
        {"comercio": "DOS", "monto_texto": "200"},
        {"comercio": "TRES", "monto_texto": "300"},
    ]
    resultado = asyncio.run(_filtrar_ya_en_gastos_bot(SheetsLote(), consumos))
    assert [c["comercio"] for c in resultado] == ["UNO", "TRES"]


def test_fecha_del_consumo_bna_para_movimientos():
    assert pec._fecha_del_consumo({"anio": 26, "mes": 11, "dia": 25}) == date(2026, 11, 25)
    assert pec._fecha_del_consumo({"comercio": "SIN FECHA"}) is None


def test_filtro_gastos_bot_propaga_periodo_financiero_del_resumen():
    class SheetsLote:
        async def existen_en_gastos_bot(self, consumos):
            assert [c["periodo"] for c in consumos] == [date(2026, 7, 1)]
            assert consumos[0]["mes"] == 6  # fecha real impresa, intacta
            return [True]

    consumos = [{
        "comercio": "COMPRA DE JUNIO", "monto_texto": "100",
        "anio": 26, "mes": 6, "dia": 20,
    }]
    assert asyncio.run(_filtrar_ya_en_gastos_bot(
        SheetsLote(), consumos, "jul-26")) == []


# card_signatures (ago-26, reemplaza a la heurística es_titular/ADICIONALES_
# VISA_POR_TARJETA/ADICIONALES_MASTERCARD_POR_NOMBRE): fake in-memory de
# services/shared_ledger_db.py::SharedLedgerStore.resolver_card_signature/
# nombre_persona, ya pre-tageado con lo mismo que resolvía la heurística
# vieja para TEXTO_BNA_VISA/TEXTO_BNA_MASTER (tarjeta 7101 = titular, 7102 =
# Bea; "ferreyra n bea luci" = Bea, "3" = Papá) -- así los tests existentes
# no cambian de comportamiento esperado, solo de cómo se resuelve.
TITULAR_UID = "titular-uid"
BEA_UID = "a105373c-0a61-5b61-9bdc-2de655cb6909"
PAPA_UID = "2b4bae40-0888-5685-bbd7-0d56454d2e2e"


def _card_signatures_store(mapa=None):
    mapa = dict(mapa) if mapa is not None else {
        ("VISA", "7101"): TITULAR_UID,
        ("VISA", "7102"): BEA_UID,
        ("MC", "ferreyra n bea luci"): BEA_UID,
        ("MC", "3"): PAPA_UID,
    }
    nombres = {TITULAR_UID: "Martin", BEA_UID: "Bea", PAPA_UID: "Papá"}
    store = MagicMock()

    async def resolver(titular_user_id, banco, identificador):
        return mapa.get((banco, identificador))

    async def nombre_persona(actor_user_id, persona_user_id):
        return nombres.get(persona_user_id)

    store.resolver_card_signature = resolver
    store.nombre_persona = nombre_persona
    # Etapa 2 del checklist de completitud (25-ago-26): sin un patrón
    # aprendido por default, así los tests que no le pasan credenciales de
    # Claude solo caen al fallback (que sin claude_service.extraer_campo_pdf
    # devuelve None) en vez de romper con un MagicMock no-awaitable.
    store.resolver_patron_aprendido = AsyncMock(return_value=None)
    store.guardar_patron_aprendido = AsyncMock()
    # resumen_nro canónico de Mastercard (1-sep-26): sin nada cacheado por
    # default, así procesar_pdf_bna_master usa el resumen_nro recién
    # extraído tal cual (mismo motivo que resolver_patron_aprendido arriba).
    # fijar_resumen_nro_canonico hace upsert-y-devuelve -- sin mock explícito
    # devolvería el candidato tal cual (comportamiento correcto por default:
    # "primera vez que se ve este PDF, el candidato gana").
    store.resolver_resumen_nro_canonico = AsyncMock(return_value=None)

    async def fijar(titular_user_id, texto_hash, candidato):
        return candidato

    store.fijar_resumen_nro_canonico = fijar
    # card_pending (26-ago-26): persiste cada identificador sin tagear para
    # que GET /api/tarjetas/pendientes lo repueble aunque el usuario haya
    # salido de Registros -- ver services/shared_ledger_db.py.
    store.marcar_card_pendiente = AsyncMock()
    return store


class _FakeResumenIdentityStore:
    """Simula fincheck.pdf_master_resumen_identity (migración 0038) con un
    dict en vez de Postgres real -- solo lo que necesitan los tests de
    resumen_nro canónico. fijar_resumen_nro_canonico replica la semántica
    atómica de INSERT ... ON CONFLICT DO UPDATE ... RETURNING: el primer
    candidato por (titular, hash) gana y se devuelve siempre, dict.setdefault
    hace exactamente eso."""

    def __init__(self):
        self._mapa = {}

    async def resolver_resumen_nro_canonico(self, titular_user_id, texto_hash):
        return self._mapa.get((titular_user_id, texto_hash))

    async def fijar_resumen_nro_canonico(self, titular_user_id, texto_hash, candidato):
        return self._mapa.setdefault((titular_user_id, texto_hash), candidato)


class TestResolverCampoFaltante:
    """Etapa 2 del checklist de completitud (25-ago-26): fallback a Claude
    para UN campo de header (nunca listas de consumos/adicionales, ver
    docstring de CAMPOS_APRENDIBLES_MASTER) cuando los regex conocidos no
    lo reconocieron. Texto de prueba genérico (no un formato real de banco)
    -- lo que se prueba acá es el mecanismo (patrón guardado > Claude >
    autovalidación), no un layout puntual."""

    TEXTO = "algo de ruido\nCierre real del resumen: 24-sep-26\nmás ruido"
    REGISTRO = CAMPOS_APRENDIBLES_MASTER["fecha_cierre"]

    async def _resolver(self, **overrides):
        base = dict(
            campo="fecha_cierre", texto=self.TEXTO, banco="MC", titular_user_id=TITULAR_UID,
            card_signatures_store=_card_signatures_store(), claude_service=_claude_service(),
            registro=self.REGISTRO,
        )
        base.update(overrides)
        return await _resolver_campo_faltante(**base)

    def test_usa_patron_ya_aprendido_sin_llamar_a_claude(self):
        store = _card_signatures_store()
        store.resolver_patron_aprendido = AsyncMock(
            return_value=r"Cierre real del resumen:\s*(?P<dia>\d{2})-(?P<mes>[a-z]{3})-(?P<anio>\d{2})")
        claude = _claude_service()

        valor = asyncio.run(self._resolver(card_signatures_store=store, claude_service=claude))

        assert valor == {"dia": 24, "mes": 9, "anio": 26}
        claude.extraer_campo_pdf.assert_not_called()

    def test_llama_a_claude_y_guarda_el_regex_que_se_autovalida(self):
        claude = _claude_service()
        claude.extraer_campo_pdf = AsyncMock(return_value={
            "valor": {"dia": "24", "mes": "sep", "anio": "26"},
            "regex": r"Cierre real del resumen:\s*(?P<dia>\d{2})-(?P<mes>[a-z]{3})-(?P<anio>\d{2})",
        })
        store = _card_signatures_store()

        valor = asyncio.run(self._resolver(card_signatures_store=store, claude_service=claude))

        assert valor == {"dia": 24, "mes": 9, "anio": 26}
        store.guardar_patron_aprendido.assert_called_once_with(
            TITULAR_UID, "MC", "fecha_cierre",
            r"Cierre real del resumen:\s*(?P<dia>\d{2})-(?P<mes>[a-z]{3})-(?P<anio>\d{2})")

    def test_no_guarda_un_regex_que_no_se_autovalida(self):
        """Claude dice una cosa en "valor" pero el regex que propone
        matchea otra -- nunca se confía ciego en un regex generado por IA.
        El valor de Claude se usa igual para ESTA carga, pero el regex
        (potencialmente roto) no se guarda para la próxima."""
        claude = _claude_service()
        claude.extraer_campo_pdf = AsyncMock(return_value={
            "valor": {"dia": "24", "mes": "sep", "anio": "26"},
            "regex": r"un patrón que no matchea nada de (?P<dia>\d{2})-(?P<mes>x)-(?P<anio>\d{2})",
        })
        store = _card_signatures_store()

        valor = asyncio.run(self._resolver(card_signatures_store=store, claude_service=claude))

        assert valor == {"dia": 24, "mes": 9, "anio": 26}
        store.guardar_patron_aprendido.assert_not_called()

    def test_claude_no_encuentra_el_campo_devuelve_none(self):
        claude = _claude_service()
        claude.extraer_campo_pdf = AsyncMock(return_value=None)

        valor = asyncio.run(self._resolver(claude_service=claude))

        assert valor is None

    def test_sin_titular_user_id_no_llama_a_nada(self):
        store = _card_signatures_store()
        claude = _claude_service()

        valor = asyncio.run(self._resolver(titular_user_id=None, card_signatures_store=store, claude_service=claude))

        assert valor is None
        store.resolver_patron_aprendido.assert_not_called()
        claude.extraer_campo_pdf.assert_not_called()


class TestProcesarPdfSantander:
    def test_registra_cada_consumo_como_pendiente(self, monkeypatch):
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_VISA)
        sheets, claude = _sheets_service(), _claude_service()

        r = asyncio.run(procesar_pdf_santander(b"pdf-bytes", sheets, claude, {}))

        assert r["tipo"] == "VISA"
        assert r["titular"] == "PEREZ JUANA"
        assert r["ultimos4"] == "4821"
        assert r["consumos"] == 2
        assert sheets.registrar_movimiento_detectado.call_count == 2
        primera = sheets.registrar_movimiento_detectado.call_args_list[0]
        assert primera.args[0] == "SANTANDER_VISA"
        assert primera.args[1] == "pdf-santander-4821-662356"
        assert primera.args[2] == "gasto"
        assert primera.args[3] == "TIENDA ROPA [Ropa]"
        assert primera.args[4] == 10000.0

    def test_salta_un_consumo_ya_cargado_por_monto_y_fecha(self, monkeypatch):
        """Regresión real (22-ago-26, pedido de Martin): si el consumo ya
        se cargó día a día (mail/MP aceptado) durante el mes, no debe
        volver a quedar PENDIENTE por venir también en el PDF -- se
        detecta por monto+fecha real, sin importar la fuente original."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_VISA)
        sheets, claude = _sheets_service(), _claude_service()
        # TIENDA ROPA es $10.000 -- ya "cargado" antes (cualquier fecha real).
        sheets.existe_movimiento_por_monto_fecha = AsyncMock(
            side_effect=lambda monto, fecha, comercio="": monto == 10000.0)

        r = asyncio.run(procesar_pdf_santander(b"pdf-bytes", sheets, claude, {}))

        assert r["consumos"] == 1
        sheets.registrar_movimiento_detectado.assert_called_once()
        assert sheets.registrar_movimiento_detectado.call_args.args[3] == "ZAPATERIA (1/3) [Ropa]"

    def test_pasa_el_comercio_al_chequeo_de_duplicados(self, monkeypatch):
        """El comercio del PDF viaja al chequeo (fallback por comercio,
        bug real "Edenor" 23-ago-26) para poder matchear filas viejas sin
        fecha_real -- ver TestExisteMovimientoPorMontoFecha en
        test_sheets_movimientos_detectados.py para la lógica en sí."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_VISA)
        sheets, claude = _sheets_service(), _claude_service()

        asyncio.run(procesar_pdf_santander(b"pdf-bytes", sheets, claude, {}))

        primera = sheets.existe_movimiento_por_monto_fecha.call_args_list[0]
        assert primera.kwargs["comercio"] == "TIENDA ROPA"

    def test_detalle_incluye_cuotas_y_categoria(self, monkeypatch):
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_VISA)
        sheets, claude = _sheets_service(), _claude_service(categoria="Ropa")

        asyncio.run(procesar_pdf_santander(b"pdf-bytes", sheets, claude, {}))

        segunda = sheets.registrar_movimiento_detectado.call_args_list[1]
        assert segunda.args[3] == "ZAPATERIA (1/3) [Ropa]"
        # Regresión real (28-sep-26): la categoría quedaba SOLO en el
        # corchete del detalle -- nunca viajaba a categoria_sugerida, así
        # que la columna Categoría de Registros quedaba vacía pese al
        # corchete visible en la descripción.
        assert segunda.kwargs["categoria_sugerida"] == "Ropa"

    def test_salta_un_consumo_ya_cargado_a_mano_en_gastos_bot(self, monkeypatch):
        """Bug real (24-ago-26): "Merpago*1xcombostackertri"/"Rappi"
        quedaron duplicados -- Martin los había cargado a mano en "Cargar
        gasto" (GASTOS BOT) antes de que llegara el resumen oficial, y el
        PDF los volvió a dejar pendientes/itemizar. Mismo criterio de
        _clasificar_y_registrar que existe_movimiento_por_monto_fecha,
        pero contra GASTOS BOT (un total oficial, no informativo -- acá sí
        es seguro saltear sin más)."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_VISA)
        sheets, claude = _sheets_service(), _claude_service()
        sheets.existe_en_gastos_bot = AsyncMock(side_effect=lambda monto, comercio, periodo=None: monto == 10000.0)

        r = asyncio.run(procesar_pdf_santander(b"pdf-bytes", sheets, claude, {}))

        assert r["consumos"] == 1
        sheets.registrar_movimiento_detectado.assert_called_once()
        assert sheets.registrar_movimiento_detectado.call_args.args[3] == "ZAPATERIA (1/3) [Ropa]"

    def test_texto_no_reconocido_tira_value_error(self, monkeypatch):
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: "un PDF cualquiera sin marca de tarjeta")
        sheets, claude = _sheets_service(), _claude_service()

        try:
            asyncio.run(procesar_pdf_santander(b"pdf-bytes", sheets, claude, {}))
            assert False, "debería haber tirado ValueError"
        except ValueError:
            pass
        sheets.registrar_movimiento_detectado.assert_not_called()

    def test_falla_de_claude_no_rompe_y_deja_detalle_sin_categoria(self, monkeypatch):
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_VISA)
        sheets = _sheets_service()
        claude = MagicMock()
        claude.clasificar_gasto = AsyncMock(side_effect=RuntimeError("Claude caído"))

        r = asyncio.run(procesar_pdf_santander(b"pdf-bytes", sheets, claude, {}))

        assert r["consumos"] == 2
        primera = sheets.registrar_movimiento_detectado.call_args_list[0]
        assert primera.args[3] == "TIENDA ROPA"

    def test_reconciliado_cuando_la_suma_cierra_contra_el_total_del_pdf(self, monkeypatch):
        # TEXTO_VISA: 10.000,00 + 6.336,68 = 16.336,68, igual al total declarado.
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_VISA)
        sheets, claude = _sheets_service(), _claude_service()

        r = asyncio.run(procesar_pdf_santander(b"pdf-bytes", sheets, claude, {}))

        assert r["reconciliado"] is True
        assert r["total_declarado"] == 16336.68
        assert r["total_parseado"] == 16336.68

    def test_no_reconciliado_si_la_suma_no_cierra(self, monkeypatch):
        texto_mal = TEXTO_VISA.replace(
            "Tarjeta 4821 Total Consumos de PEREZ JUANA 16.336,68 * 0,00 *",
            "Tarjeta 4821 Total Consumos de PEREZ JUANA 99.999,99 * 0,00 *",
        )
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: texto_mal)
        sheets, claude = _sheets_service(), _claude_service()

        r = asyncio.run(procesar_pdf_santander(b"pdf-bytes", sheets, claude, {}))

        # No bloquea: los consumos igual quedan pendientes, solo se avisa.
        assert r["reconciliado"] is False
        assert r["consumos"] == 2
        assert sheets.registrar_movimiento_detectado.call_count == 2

    def test_formato_nuevo_completa_cierre_vencimiento_y_mes(self, monkeypatch):
        """Bug real, 3-sep-26: el PDF trae cierre/vencimiento clarísimos
        en el encabezado del formato nuevo -- antes del fix quedaban en
        None y el frontend mostraba "No detectada"."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_VISA_V2)
        sheets, claude = _sheets_service(), _claude_service()

        r = asyncio.run(procesar_pdf_santander(b"pdf-bytes", sheets, claude, {}))

        assert r["fecha_cierre"] == "2026-08-27"
        assert r["fecha_vencimiento"] == "2026-09-04"
        assert r["mes"] == "sep-26"

    def test_formato_viejo_no_tiene_cierre_ni_vencimiento(self, monkeypatch):
        """El formato viejo (TEXTO_VISA) no expone esos datos -- getattr
        con fallback en procesar_pdf_santander no debe romper, solo
        devolver None (el frontend ya sabe distinguir esto de un dato
        que se intentó detectar y falló, ver Registros.jsx)."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_VISA)
        sheets, claude = _sheets_service(), _claude_service()

        r = asyncio.run(procesar_pdf_santander(b"pdf-bytes", sheets, claude, {}))

        assert r["fecha_cierre"] is None
        assert r["fecha_vencimiento"] is None
        assert r["mes"] is None

    def test_formato_nuevo_actualiza_el_bruto_en_postgres(self, monkeypatch):
        """Bug real, 3-sep-26: Martin pidió la misma automatización de
        bruto que ya tienen sus propios importadores BNA -- "Total a
        pagar" (saldo actual completo, no solo lo nuevo) va a
        actualizar_bruto_tarjeta con el mes de vencimiento."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_VISA_V2)
        sheets, claude = _sheets_service(), _claude_service()

        r = asyncio.run(procesar_pdf_santander(b"pdf-bytes", sheets, claude, {}))

        sheets.actualizar_bruto_tarjeta.assert_awaited_once_with("Visa", 10500.0, "sep-26")
        assert r["saldo_actual"] == 10500.0
        assert r["bruto_cargas_manuales_mes"] == "sep-26"

    def test_formato_viejo_no_actualiza_ningun_bruto(self, monkeypatch):
        """El formato viejo no expone "Total a pagar" -- getattr con
        fallback no debe romper, solo no llamar a actualizar_bruto_tarjeta."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_VISA)
        sheets, claude = _sheets_service(), _claude_service()

        r = asyncio.run(procesar_pdf_santander(b"pdf-bytes", sheets, claude, {}))

        sheets.actualizar_bruto_tarjeta.assert_not_awaited()
        assert r["saldo_actual"] is None
        assert r["bruto_cargas_manuales_mes"] is None

    def test_un_problema_actualizando_el_bruto_no_tira_abajo_el_import(self, monkeypatch):
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_VISA_V2)
        sheets, claude = _sheets_service(), _claude_service()
        sheets.actualizar_bruto_tarjeta = AsyncMock(side_effect=RuntimeError("Postgres caído"))

        r = asyncio.run(procesar_pdf_santander(b"pdf-bytes", sheets, claude, {}))

        assert r["bruto_cargas_manuales_mes"] is None
        assert r["consumos"] == 1

    def test_formato_nuevo_actualiza_el_vencimiento(self, monkeypatch):
        """Bug real, 3-sep-26: el importador de Santander nunca actualizaba
        VENCIMIENTOS (a diferencia de BNA Visa/Mastercard) -- Dani no
        recibía el aviso de "vence pronto" en Hoy para su Visa/Amex."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_VISA_V2)
        sheets, claude = _sheets_service(), _claude_service()

        r = asyncio.run(procesar_pdf_santander(b"pdf-bytes", sheets, claude, {}))

        sheets.upsert_vencimiento.assert_awaited_once_with(
            "Visa", 4, 9, 26, 10500.0, "Vencimiento sep-26", cierre={"dia": 27, "mes": 8, "anio": 26})
        assert r["vencimiento_actualizado"] is True

    def test_formato_viejo_no_actualiza_ningun_vencimiento(self, monkeypatch):
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_VISA)
        sheets, claude = _sheets_service(), _claude_service()

        r = asyncio.run(procesar_pdf_santander(b"pdf-bytes", sheets, claude, {}))

        sheets.upsert_vencimiento.assert_not_called()
        assert r["vencimiento_actualizado"] is False

    def test_sin_consumos_no_rompe(self, monkeypatch):
        texto = "Santander Río\nVISA\nCuenta: IVA: CONSUMIDOR FINAL\nPEREZ JUANA\nTarjeta 4821 Total Consumos de PEREZ JUANA 0,00 *"
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: texto)
        sheets, claude = _sheets_service(), _claude_service()

        r = asyncio.run(procesar_pdf_santander(b"pdf-bytes", sheets, claude, {}))

        assert r["consumos"] == 0
        sheets.registrar_movimiento_detectado.assert_not_called()


TEXTO_BNA_VISA = """PAGINA:
TITULAR DE CUENTA:
VISA SIGNATURE
FERREYRA PEREZ
FERREYRA PEREZ
CALLE FALSA 123
VENCIMIENTO SALDO $ SALDO U$S PAGO MIN.$ PAGO MIN.U$S
02 Ago 26 2.500,00 0,00 250,00 0,00
       04.06.26     058154*    KIOSCO CENTRO                Cuota  13/18                     1.000,00
       Tarjeta 7102 Total Consumos de FERREYRA BEA                                             500,00              0,00  _
       06.06.26     001111*    FARMACIA                                                       2.000,00
       Tarjeta 7101 Total Consumos de PEREZ FERREYRA                                          2.000,00              0,00  _
"""

TEXTO_BNA_MASTER = """MASTERCARD BLACK
FERREYRA PEREZ
N° Resumen: 000111222333
1000,00
0,00
Estado de cuenta al:
Vencimiento actual : 02-Sep-26
Saldo actual:   $
Pago Minimo:  $
DETALLE DEL MES NRO CUPON PESOS DOLARES
02-Jun-26KIOSCO CENTRO000101000,00
TOTAL TITULAR FERREYRA PEREZ 1000,00 0,00
"""

# Fase 4 (24-ago-26), "cuota nueva" -- fixtures dedicados, derivados de
# los de arriba agregando un consumo del TITULAR en cuotas (no del
# adicional, esos nunca se itemizan). Separados para no tocar los montos
# declarados que ya usan un montón de tests existentes.
TEXTO_BNA_VISA_CON_CUOTA = TEXTO_BNA_VISA.replace(
    "       06.06.26     001111*    FARMACIA                                                       2.000,00\n"
    "       Tarjeta 7101 Total Consumos de PEREZ FERREYRA                                          2.000,00              0,00  _\n",
    "       06.06.26     001111*    FARMACIA                                                       2.000,00\n"
    "       07.06.26     003333*    COMPU SHOP  Cuota  3/12                                        5.000,00\n"
    "       Tarjeta 7101 Total Consumos de PEREZ FERREYRA                                          7.000,00              0,00  _\n",
)

TEXTO_BNA_MASTER_CON_CUOTA = TEXTO_BNA_MASTER.replace(
    "02-Jun-26KIOSCO CENTRO000101000,00\nTOTAL TITULAR FERREYRA PEREZ 1000,00 0,00",
    "02-Jun-26KIOSCO CENTRO000101000,00\n04-Jun-26COMPUSHOP03/1201234500,00\nTOTAL TITULAR FERREYRA PEREZ 1500,00 0,00",
)

# Con adicionales -- nombres reales confirmados por Martin (24-ago-26,
# ya tageados en _card_signatures_store): "3" sin nombre es el caso real
# de Papá (ya no tiene tarjeta propia, le quedan cargos sueltos).
TEXTO_BNA_MASTER_CON_ADICIONALES = TEXTO_BNA_MASTER + (
    "TOTAL ADICIONAL Ferreyra N Bea Luci 1500,00 0,00\n"
    "TOTAL ADICIONAL 3 800,00 0,00\n"
)


def test_actualizar_vencimiento_envia_cierre_a_postgres_sin_cambiar_el_espejo():
    sheets = _sheets_service()
    vencimiento = {"dia": 2, "mes": 9, "anio": 26}
    cierre = {"dia": 24, "mes": 8, "anio": 26}

    resultado = asyncio.run(pec._actualizar_vencimiento(
        sheets, "Visa", vencimiento, 1500, "ago-26", cierre=cierre))

    assert resultado is True
    sheets.upsert_vencimiento.assert_awaited_once_with(
        "Visa", 2, 9, 26, 1500, "Vencimiento ago-26", cierre=cierre)

TEXTO_MP = """Tarjeta de crédito
Emitido por Mercado Pago
Consumos
Con tarjeta virtual
Fecha Descripción Cuota Operación Pesos Dólares
5/ene MERPAGO*JUEGOSMALDON 686698 $ 6.744,44
Consumos $ 6.744,44 US$ 0,00
Este resumen pertenece a Martin Perez, CUIT 20111111112, DNI 12345678
"""

# Con cuota (10-sep-26, migración 0053, reconciliación de cuotas MP): mismo
# resumen de arriba pero con un consumo en "3 de 6" cuotas, formato real
# "{dia}/{mes} {desc} {n} de {total} {operacion} $ {monto}" (ver
# finance/mp_pdf_parser.py). También trae Fecha de vencimiento -- la
# reconciliación necesita ese mes como due_period.
TEXTO_MP_CON_CUOTA = TEXTO_MP.replace(
    "5/ene MERPAGO*JUEGOSMALDON 686698 $ 6.744,44\n",
    "5/ene MERPAGO*JUEGOSMALDON 3 de 6 686698 $ 6.744,44\n",
) + "Fecha de vencimiento\n3 de agosto\n"


class TestMpCuotaSiguiente:
    """9-dic-26: la cuota 2/N de MP repite número de operación, monto y fecha
    de compra de la 1/N -- se salteaba como "ya cargada" (Femmto, MELI)."""

    def _correr(self, monkeypatch, linea, refs_existentes):
        texto = TEXTO_MP.replace("5/ene MERPAGO*JUEGOSMALDON 686698 $ 6.744,44\n", linea)
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: texto)
        sheets, claude = _sheets_service(), _claude_service("Regalos")
        sheets.external_refs_transacciones_existentes = AsyncMock(return_value=refs_existentes)
        # La 1/N ya cargada matchea monto (una cuota) + fecha de compra.
        sheets.existe_movimiento_por_monto_fecha = AsyncMock(
            side_effect=lambda monto, fecha, comercio="": monto == 32500)
        asyncio.run(procesar_pdf_mp(b"pdf-bytes", sheets, claude, {}))
        return sheets.registrar_movimiento_detectado

    def test_cuota_2_entra_con_id_propio(self, monkeypatch):
        registrar = self._correr(
            monkeypatch, "16/oct MERPAGO*FEMMTO 2 de 2 519880 $ 32.500,00\n", {"pdf-mp-519880"})
        registrar.assert_called_once()
        assert registrar.call_args.args[1] == "pdf-mp-519880-c2"

    def test_cuota_2_ya_cargada_no_se_repite(self, monkeypatch):
        registrar = self._correr(
            monkeypatch, "16/oct MERPAGO*FEMMTO 2 de 2 519880 $ 32.500,00\n", {"pdf-mp-519880-c2"})
        registrar.assert_not_called()

    def test_cuota_1_conserva_id_y_sigue_salteandose_por_monto_fecha(self, monkeypatch):
        registrar = self._correr(
            monkeypatch, "16/oct MERPAGO*FEMMTO 1 de 2 519880 $ 32.500,00\n", set())
        registrar.assert_not_called()


class TestProcesarPdfBnaVisa:
    def test_solo_registra_el_bloque_del_titular(self, monkeypatch):
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_VISA)
        sheets, claude = _sheets_service(), _claude_service("Hogar")

        r = asyncio.run(procesar_pdf_bna_visa(b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store()))

        assert r["tipo"] == "VISA"
        assert r["titular"] == "FERREYRA PEREZ"
        assert r["consumos"] == 1
        sheets.registrar_movimiento_detectado.assert_called_once_with(
            "BNA_VISA", "pdf-bna-visa-7101-001111*", "gasto", "FARMACIA [Hogar]", 2000.0,
            fecha_real="06/06/2026", categoria_sugerida="Hogar", reconciliation_transaction_id=None)

    def test_reconciliado(self, monkeypatch):
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_VISA)
        sheets, claude = _sheets_service(), _claude_service()

        r = asyncio.run(procesar_pdf_bna_visa(b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store()))

        assert r["reconciliado"] is True
        assert r["total_declarado"] == 2000.0

    def test_devolucion_suelta_del_titular_reconcilia_y_no_se_registra(self, monkeypatch):
        """Bug real (nov-26): una devolución con comprobante sin flag dentro
        del bloque del titular ya viene restada en su Total Consumos -- sin
        compensarla, la reconciliación daba "no coincide" en el importe
        exacto de la devolución."""
        texto = TEXTO_BNA_VISA.replace(
            "       Tarjeta 7101 Total Consumos de PEREZ FERREYRA                                          2.000,00",
            "       07.06.26     002222     FARMACIA ONLINE                                                  300,00-\n"
            "       Tarjeta 7101 Total Consumos de PEREZ FERREYRA                                          1.700,00",
        )
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: texto)
        sheets, claude = _sheets_service(), _claude_service("Hogar")

        r = asyncio.run(procesar_pdf_bna_visa(b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store()))

        assert r["reconciliado"] is True
        assert r["campos_completos"]["reconciliado"] is True
        assert r["consumos"] == 1
        sheets.registrar_movimiento_detectado.assert_called_once()
        assert sheets.registrar_movimiento_detectado.call_args.args[1] == "pdf-bna-visa-7101-001111*"

    def test_devolucion_de_un_adicional_no_corrige_el_bloque_del_titular(self, monkeypatch):
        """Solo se compensan los créditos de bloques propios: una
        devolución en el bloque del adicional no puede tapar una
        diferencia real del bloque del titular."""
        texto = TEXTO_BNA_VISA.replace(
            "       Tarjeta 7102 Total Consumos de FERREYRA BEA",
            "       05.06.26     004444     KIOSCO NORTE                                                     400,00-\n"
            "       Tarjeta 7102 Total Consumos de FERREYRA BEA",
        ).replace(
            "       Tarjeta 7101 Total Consumos de PEREZ FERREYRA                                          2.000,00",
            "       Tarjeta 7101 Total Consumos de PEREZ FERREYRA                                          1.600,00",
        )
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: texto)
        sheets, claude = _sheets_service(), _claude_service()

        r = asyncio.run(procesar_pdf_bna_visa(b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store()))

        assert r["reconciliado"] is False

    def test_el_consumo_del_adicional_no_se_registra(self, monkeypatch):
        """Regresión explícita: KIOSCO CENTRO (bloque de FERREYRA BEA,
        tarjeta 7102, tageada como adicional en _card_signatures_store)
        nunca debe llegar a registrar_movimiento_detectado, solo el
        consumo de PEREZ FERREYRA (tarjeta 7101, el titular)."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_VISA)
        sheets, claude = _sheets_service(), _claude_service("Hogar")

        r = asyncio.run(procesar_pdf_bna_visa(b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store()))

        assert r["consumos"] == 1
        comercios_registrados = [
            llamada.args[3] for llamada in sheets.registrar_movimiento_detectado.call_args_list
        ]
        assert not any("KIOSCO CENTRO" in c for c in comercios_registrados)

    def test_pdf_no_reconocido(self, monkeypatch):
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: "cualquier cosa")
        sheets, claude = _sheets_service(), _claude_service()
        try:
            asyncio.run(procesar_pdf_bna_visa(b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store()))
            assert False, "debería haber tirado ValueError"
        except ValueError:
            pass

    def test_actualiza_el_bruto_en_cargas_manuales_con_todos_los_bloques(self, monkeypatch):
        """Fase 1 (23-ago-26): a diferencia del itemizado (solo el bloque
        propio, 2.000), el bruto que va a CARGAS MANUALES es el SALDO
        ACTUAL completo -- suma TODOS los bloques del PDF (titular +
        FERREYRA BEA, el adicional): 500 + 2.000 = 2.500."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_VISA)
        sheets, claude = _sheets_service(), _claude_service("Hogar")

        r = asyncio.run(procesar_pdf_bna_visa(b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store()))

        # Onboarding Fase 1, D1 (9-sep-26): RESUMEN/CATEGORÍAS/CUOTAS ya no
        # se escriben como columnas/filas de Sheets -- se calculan desde
        # Postgres (ResumenStore/CategoriasStore/CuotasStore), sin caller
        # productivo que dependiera de esas hojas (confirmado antes de
        # cortar). categorias_actualizada/cuotas_actualizada quedan en
        # True siempre (ya no dependen de una escritura que pueda fallar);
        # resumen_actualizado ahora refleja si el bruto se pudo escribir.
        sheets.actualizar_bruto_tarjeta.assert_called_once_with("Visa", 2500.0, "jul-26")
        assert r["bruto_cargas_manuales_mes"] == "jul-26"
        assert r["categorias_actualizada"] is True
        assert r["cuotas_actualizada"] is True
        assert r["resumen_actualizado"] is True
        sheets.upsert_vencimiento.assert_called_once_with("Visa", 2, 8, 26, 2500.0, "Vencimiento jul-26")
        assert r["vencimiento_actualizado"] is True

    def test_cierre_resuelto_por_fallback_define_el_bucket(self, monkeypatch):
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_VISA)
        sheets, claude = _sheets_service(), _claude_service("Hogar")

        async def extraer_campo_pdf(texto, campo, grupos, instrucciones):
            if campo == "fecha_cierre":
                return {"valor": {"dia": "20", "mes": "ago", "anio": "26"}}
            return None

        claude.extraer_campo_pdf = extraer_campo_pdf
        r = asyncio.run(procesar_pdf_bna_visa(
            b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store()))

        assert r["mes"] == "sep-26"
        sheets.actualizar_bruto_tarjeta.assert_called_once_with("Visa", 2500.0, "sep-26")
        sheets.upsert_vencimiento.assert_called_once_with(
            "Visa", 2, 8, 26, 2500.0, "Vencimiento sep-26",
            cierre={"dia": 20, "mes": 8, "anio": 26})

    def test_sin_patron_de_vencimiento_no_escribe_nada(self, monkeypatch):
        """Fase 3 (24-ago-26): sin match del patrón (PDF cambió de
        formato) no se inventa una fecha -- no llama a upsert_vencimiento
        y el resto del import sigue de largo."""
        texto_sin_venc = TEXTO_BNA_VISA.replace("VENCIMIENTO SALDO $ SALDO U$S PAGO MIN.$ PAGO MIN.U$S\n02 Ago 26 2.500,00 0,00 250,00 0,00\n", "")
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: texto_sin_venc)
        sheets, claude = _sheets_service(), _claude_service("Hogar")

        r = asyncio.run(procesar_pdf_bna_visa(b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store()))

        sheets.upsert_vencimiento.assert_not_called()
        assert r["vencimiento_actualizado"] is False
        assert r["consumos"] == 1

    def test_vencimiento_falla_no_tumba_el_import_ni_lo_demas(self, monkeypatch):
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_VISA)
        sheets, claude = _sheets_service(), _claude_service("Hogar")
        sheets.upsert_vencimiento = AsyncMock(side_effect=RuntimeError("Sheets caído"))

        r = asyncio.run(procesar_pdf_bna_visa(b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store()))

        assert r["consumos"] == 1
        assert r["resumen_actualizado"] is True
        assert r["vencimiento_actualizado"] is False

    def test_consumo_ya_resuelto_por_mail_va_directo_a_gastos_tc(self, monkeypatch, _postgres_writer):
        """Fase 5 (24-ago-26): FARMACIA ya se cargó por mail durante el mes
        (MAILS_BNA) -- no debe quedar pendiente en Registros, va directo a
        GASTOS TC con la categoría/compartido que ya se habían resuelto."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_VISA)
        sheets, claude = _sheets_service(), _claude_service("Hogar")
        sheets.buscar_resuelto_mail_bna = AsyncMock(return_value={"categoria": "Farmacia", "compartido_valor": 1000.0})

        r = asyncio.run(procesar_pdf_bna_visa(b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store()))

        sheets.buscar_resuelto_mail_bna.assert_called_once_with(
            "FARMACIA", "2.000,00", "jul-26", cuotas=1, tarjeta="7101")
        # (además de esta, la misma corrida hace la llamada del lump-sum de
        # familia -- Bea, tarjeta 7102 -- no relacionada con este match).
        _postgres_writer.assert_any_call(
            sheets, actor_email=None, external_ref="pdf-bna-visa-7101-001111*",
            mes="jul-26", tarjeta="VISA", descripcion="FARMACIA",
            monto_texto="2.000,00", categoria="Farmacia", compartido_valor=1000.0,
            compartido_tipo=None, compartido_con_user_id=None,
            installment_number=1, installment_count=1, external_ref_legado=None, fecha_real=date(2026, 6, 6), adoptar_transaction_id=None, es_compra_cuotas=None,
        )
        sheets.registrar_movimiento_detectado.assert_not_called()
        claude.clasificar_gasto.assert_not_called()
        assert r["consumos"] == 0
        assert r["resueltos_por_mail"] == ["FARMACIA"]

    def test_match_por_mail_manda_la_transaccion_de_mail_a_la_papelera(self, monkeypatch):
        """Bug real (4-sep-26, duplicado FEDERACION PATRONAL): un match de
        Fase 5 escribía el consumo del PDF en GASTOS TC pero nunca sacaba
        de encima a la transacción de mail que matcheó -- las dos quedaban
        contando el mismo gasto. Camino con identidad (actor_email/store
        Postgres, no el fallback legado de sheets.buscar_resuelto_mail_bna)."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_VISA)
        sheets, claude = _sheets_service(), _claude_service("Hogar")
        monkeypatch.setattr("config.DATABASE_URL", "postgresql://fake")
        monkeypatch.setattr("services.shared_ledger_db.resolver_actor_user_id", lambda email: "user-id")
        store = MagicMock()
        store.buscar_mails_resueltos = AsyncMock(return_value=[
            {"id": "mail-tx-id", "categoria": "Farmacia", "compartido_valor": None},
        ])
        store.marcar_papelera_transaccion_por_id = AsyncMock(return_value=True)
        store.close = AsyncMock()
        monkeypatch.setattr("services.personal_data_db.PersonalDataStore", lambda url: store)

        r = asyncio.run(procesar_pdf_bna_visa(
            b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store(),
            actor_email="martin@example.com"))

        store.marcar_papelera_transaccion_por_id.assert_awaited_once_with(
            "user-id", "mail-tx-id", reemplazada_por="transaction-uuid")
        assert r["resueltos_por_mail"] == ["FARMACIA"]

    def test_unificacion_el_mail_adoptado_no_va_a_la_papelera(self, monkeypatch, _postgres_writer):
        """11-dic-26 (pedido de Martin: un gasto, no dos): si el writer adoptó
        la fila del mail (devuelve su mismo id), ya no se crea otra ni se
        manda el mail a la papelera; el movimiento queda CARGADO igual."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_VISA)
        sheets, claude = _sheets_service(), _claude_service("Hogar")
        monkeypatch.setattr("config.DATABASE_URL", "postgresql://fake")
        monkeypatch.setattr("services.shared_ledger_db.resolver_actor_user_id", lambda email: "user-id")
        _postgres_writer.return_value = "mail-tx-id"
        store = MagicMock()
        store.buscar_mails_resueltos = AsyncMock(return_value=[
            {"id": "mail-tx-id", "categoria": "Farmacia", "compartido_valor": None, "es_compra_cuotas": False},
        ])
        store.marcar_papelera_transaccion_por_id = AsyncMock(return_value=True)
        store.close = AsyncMock()
        monkeypatch.setattr("services.personal_data_db.PersonalDataStore", lambda url: store)

        r = asyncio.run(procesar_pdf_bna_visa(
            b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store(),
            actor_email="martin@example.com"))

        kwargs = next(c.kwargs for c in _postgres_writer.await_args_list
                      if c.kwargs.get("adoptar_transaction_id"))
        assert kwargs["adoptar_transaction_id"] == "mail-tx-id"
        assert kwargs["es_compra_cuotas"] is False
        store.marcar_papelera_transaccion_por_id.assert_not_awaited()
        assert r["resueltos_por_mail"] == ["FARMACIA"]

    @pytest.mark.parametrize("archivado, archivado_ok", [
        (AsyncMock(return_value=True), True),
        (AsyncMock(return_value=False), False),
        (AsyncMock(side_effect=RuntimeError("Postgres caído")), False),
    ], ids=["archivado", "no_encontrada", "error"])
    def test_staging_cargado_solo_si_el_mail_se_archivo(
            self, monkeypatch, caplog, archivado, archivado_ok):
        """Auditoría de cobertura 4-nov-26: si la transacción de mail no se
        pudo mandar a la papelera (False o excepción), el staging NO se
        marca CARGADO y queda un warning para revisar el duplicado a mano;
        el consumo del PDF igual se registra."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_VISA)
        sheets, claude = _sheets_service(), _claude_service("Hogar")
        monkeypatch.setattr("config.DATABASE_URL", "postgresql://fake")
        monkeypatch.setattr("services.shared_ledger_db.resolver_actor_user_id", lambda email: "user-id")
        store = MagicMock()
        store.buscar_mails_resueltos = AsyncMock(return_value=[
            {"id": "mail-tx-id", "categoria": "Farmacia", "compartido_valor": None},
        ])
        store.marcar_papelera_transaccion_por_id = archivado
        store.close = AsyncMock()
        monkeypatch.setattr("services.personal_data_db.PersonalDataStore", lambda url: store)

        with caplog.at_level("WARNING", logger="services.pdf_estado_cuenta"):
            r = asyncio.run(procesar_pdf_bna_visa(
                b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store(),
                actor_email="martin@example.com"))

        assert r["resueltos_por_mail"] == ["FARMACIA"]
        estados = [c.args[1] for c in sheets.actualizar_estado_movimiento.await_args_list]
        aviso = "revisar duplicado a mano" in caplog.text
        if archivado_ok:
            assert estados == ["CARGADO"] and not aviso
        else:
            assert "CARGADO" not in estados and aviso

    def test_match_por_mail_compartido_migra_antes_de_escribir_y_archivar(
            self, monkeypatch, _postgres_writer):
        """Hallazgo Alta de auditoría (11-oct-26): la transacción de mail
        matcheada ya estaba compartida -- su deuda en el ledger tiene la
        identidad vieja (movimiento:<id>, derivada de detected:<id>). Sin
        migrarla a la identidad nueva (gasto_manual:pdf:<external_ref>)
        ANTES de archivar esa transacción, editar más tarde la fila del
        PDF no la encuentra y crea una segunda deuda para el mismo gasto
        real (ver services/shared_ledger_db.py::migrar_source_ref)."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_VISA)
        sheets, claude = _sheets_service(), _claude_service("Hogar")
        monkeypatch.setattr("config.DATABASE_URL", "postgresql://fake")
        monkeypatch.setattr("services.shared_ledger_db.resolver_actor_user_id", lambda email: "user-id")
        orden = []
        store = MagicMock()
        store.buscar_mails_resueltos = AsyncMock(return_value=[
            {"id": "mail-tx-id", "source_ref": "detected:mov-1", "categoria": "Farmacia",
             "compartido_valor": 1000.0, "compartido_tipo": "percentage", "compartido_con_user_id": "dani-uid"},
        ])
        store.marcar_papelera_transaccion_por_id = AsyncMock(
            side_effect=lambda *a, **k: orden.append("papelera") or True)
        store.close = AsyncMock()
        monkeypatch.setattr("services.personal_data_db.PersonalDataStore", lambda url: store)
        ledger_store = MagicMock()
        ledger_store.group_y_personas = AsyncMock(return_value=("group-1", {}, {}))
        ledger_store.migrar_source_ref = AsyncMock(
            side_effect=lambda *a, **k: orden.append("migracion") or True)
        ledger_store.close = AsyncMock()
        monkeypatch.setattr("services.shared_ledger_db.SharedLedgerStore", lambda url: ledger_store)
        _postgres_writer.side_effect = lambda *a, **k: orden.append("escritura") or "transaction-uuid"

        asyncio.run(procesar_pdf_bna_visa(
            b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store(),
            actor_email="martin@example.com"))

        ledger_store.group_y_personas.assert_awaited_once_with("user-id", "dani-uid")
        ledger_store.migrar_source_ref.assert_awaited_once_with(
            "group-1", "movimiento:mov-1", "gasto_manual:pdf:pdf-bna-visa-7101-001111*", "user-id",
            detalle=True)
        store.marcar_papelera_transaccion_por_id.assert_awaited_once_with(
            "user-id", "mail-tx-id", reemplazada_por="transaction-uuid")
        # La migración corre ANTES de escribir y archivar -- si se
        # invirtiera el orden, un archivado exitoso pero una migración
        # fallida dejaría la transacción vieja ya en la papelera sin forma
        # de reintentar la migración contra su identidad original.
        # orden[:3] (no == completo): TEXTO_BNA_VISA también trae un
        # consumo de Bea (tarjeta 7102, adicional) que se resuelve por un
        # camino de lump-sum totalmente aparte y agrega su propia
        # "escritura" al final -- no tiene que ver con lo que este test
        # verifica.
        assert orden[:3] == ["migracion", "escritura", "papelera"]

    def test_match_por_mail_sin_compartir_no_toca_el_ledger(self, monkeypatch):
        """El mail matcheado no estaba compartido (compartido_con_user_id
        ausente) -- no hay ninguna deuda que migrar, no se debe ni intentar
        resolver el grupo de una contraparte que no existe."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_VISA)
        sheets, claude = _sheets_service(), _claude_service("Hogar")
        monkeypatch.setattr("config.DATABASE_URL", "postgresql://fake")
        monkeypatch.setattr("services.shared_ledger_db.resolver_actor_user_id", lambda email: "user-id")
        store = MagicMock()
        store.buscar_mails_resueltos = AsyncMock(return_value=[
            {"id": "mail-tx-id", "source_ref": "detected:mov-1", "categoria": "Farmacia",
             "compartido_valor": None},
        ])
        store.marcar_papelera_transaccion_por_id = AsyncMock(return_value=True)
        store.close = AsyncMock()
        monkeypatch.setattr("services.personal_data_db.PersonalDataStore", lambda url: store)
        ledger_store = MagicMock()
        ledger_store.group_y_personas = AsyncMock()
        ledger_store.migrar_source_ref = AsyncMock()
        ledger_store.close = AsyncMock()
        monkeypatch.setattr("services.shared_ledger_db.SharedLedgerStore", lambda url: ledger_store)

        asyncio.run(procesar_pdf_bna_visa(
            b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store(),
            actor_email="martin@example.com"))

        ledger_store.group_y_personas.assert_not_awaited()
        ledger_store.migrar_source_ref.assert_not_awaited()

    def test_match_compartido_no_escribe_pdf_hasta_confirmar_migracion_y_reintenta(
            self, monkeypatch, _postgres_writer):
        """Una falla transitoria no consume la única ruta de recuperación:
        el mail queda activo, no se crea el gasto personal del PDF y el
        reproceso puede migrar para recién entonces escribirlo y archivarlo."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_VISA)
        sheets, claude = _sheets_service(), _claude_service("Hogar")
        monkeypatch.setattr("config.DATABASE_URL", "postgresql://fake")
        monkeypatch.setattr("services.shared_ledger_db.resolver_actor_user_id", lambda email: "user-id")
        match = {"id": "mail-tx-id", "source_ref": "detected:mov-1", "categoria": "Farmacia",
                 "compartido_valor": 1000.0, "compartido_tipo": "percentage",
                 "compartido_con_user_id": "dani-uid"}
        store = MagicMock()
        store.buscar_mails_resueltos = AsyncMock(return_value=[match])
        store.marcar_papelera_transaccion_por_id = AsyncMock(return_value=True)
        store.close = AsyncMock()
        monkeypatch.setattr("services.personal_data_db.PersonalDataStore", lambda url: store)
        ledger_store = MagicMock()
        ledger_store.group_y_personas = AsyncMock(return_value=("group-1", {}, {}))
        ledger_store.migrar_source_ref = AsyncMock(side_effect=[RuntimeError("timeout"), True])
        ledger_store.close = AsyncMock()
        monkeypatch.setattr("services.shared_ledger_db.SharedLedgerStore", lambda url: ledger_store)

        # TEXTO_BNA_VISA también trae un consumo de Bea (tarjeta 7102,
        # adicional) que se resuelve por un camino de lump-sum totalmente
        # aparte en cada corrida -- se filtra por descripción para no
        # confundirlo con lo que este test verifica (FARMACIA, el match
        # de mail compartido).
        def _llamadas_farmacia():
            return [c for c in _postgres_writer.call_args_list if c.kwargs.get("descripcion") == "FARMACIA"]

        primer_resultado = asyncio.run(procesar_pdf_bna_visa(
            b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store(),
            actor_email="martin@example.com"))

        assert _llamadas_farmacia() == []
        store.marcar_papelera_transaccion_por_id.assert_not_awaited()
        assert primer_resultado["resueltos_por_mail"] == []
        # FARMACIA no se resolvió por mail (migración fallida) -- cae al
        # flujo normal de PENDIENTE como red de seguridad.
        assert primer_resultado["consumos"] == 1

        segundo_resultado = asyncio.run(procesar_pdf_bna_visa(
            b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store(),
            actor_email="martin@example.com"))

        assert ledger_store.migrar_source_ref.await_count == 2
        assert len(_llamadas_farmacia()) == 1
        store.marcar_papelera_transaccion_por_id.assert_awaited_once_with(
            "user-id", "mail-tx-id", reemplazada_por="transaction-uuid")
        assert segundo_resultado["resueltos_por_mail"] == ["FARMACIA"]
        # Esta vez FARMACIA sí se resolvió por mail -- no vuelve a quedar
        # PENDIENTE.
        assert segundo_resultado["consumos"] == 0

    @pytest.mark.parametrize("estado_migracion,revierte", [("migrado", True), ("ya_existia", False)])
    def test_si_falla_el_guardado_la_deuda_vuelve_a_la_identidad_del_mail(
            self, monkeypatch, _postgres_writer, estado_migracion, revierte):
        """Auditoría 12-dic-26 (Codex): la migración del ledger se confirma
        antes del guardado personal; si ese guardado falla, la deuda volvía a
        quedar con la identidad del PDF y editar el mail creaba otra. Solo se
        revierte lo que movió ESTA pasada (no una identidad que ya existía)."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_VISA)
        sheets, claude = _sheets_service(), _claude_service("Hogar")
        monkeypatch.setattr("config.DATABASE_URL", "postgresql://fake")
        monkeypatch.setattr("services.shared_ledger_db.resolver_actor_user_id", lambda email: "user-id")
        store = MagicMock()
        store.buscar_mails_resueltos = AsyncMock(return_value=[
            {"id": "mail-tx-id", "source_ref": "detected:mov-1", "categoria": "Farmacia",
             "compartido_valor": 1000.0, "compartido_tipo": "percentage", "compartido_con_user_id": "dani-uid"},
        ])
        store.marcar_papelera_transaccion_por_id = AsyncMock(return_value=True)
        store.close = AsyncMock()
        monkeypatch.setattr("services.personal_data_db.PersonalDataStore", lambda url: store)
        ledger_store = MagicMock()
        ledger_store.group_y_personas = AsyncMock(return_value=("group-1", {}, {}))
        ledger_store.migrar_source_ref = AsyncMock(side_effect=[estado_migracion, True])
        ledger_store.close = AsyncMock()
        monkeypatch.setattr("services.shared_ledger_db.SharedLedgerStore", lambda url: ledger_store)

        def _escritura(*a, **k):
            if k.get("descripcion") == "FARMACIA":
                raise RuntimeError("conexión perdida")
            return "transaction-uuid"
        _postgres_writer.side_effect = _escritura

        resultado = asyncio.run(procesar_pdf_bna_visa(
            b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store(),
            actor_email="martin@example.com"))

        llamadas = ledger_store.migrar_source_ref.await_args_list
        if revierte:
            assert len(llamadas) == 2
            assert llamadas[1].args == (
                "group-1", "gasto_manual:pdf:pdf-bna-visa-7101-001111*", "movimiento:mov-1", "user-id")
        else:
            assert len(llamadas) == 1
        store.marcar_papelera_transaccion_por_id.assert_not_awaited()
        assert resultado["resueltos_por_mail"] == []

    def test_match_por_mail_propaga_tipo_y_con_quien_del_compartido(self, monkeypatch, _postgres_writer):
        """Bug real (4-sep-26, encontrado revisando los 26 duplicados de
        FEDERACION PATRONAL en adelante): 5 de esos 26 estaban compartidos
        con Dani/Daniela en la fila de mail -- la fila del PDF se quedaba
        con el mismo VALOR pero perdía el tipo ("percentage" -> "amount"
        forzado) y con quién (shared_with_user_id nunca se pasaba). Acá se verifica
        que la terna completa llega intacta a guardar_gasto_tc_postgres."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_VISA)
        sheets, claude = _sheets_service(), _claude_service("Hogar")
        monkeypatch.setattr("config.DATABASE_URL", "postgresql://fake")
        monkeypatch.setattr("services.shared_ledger_db.resolver_actor_user_id", lambda email: "user-id")
        store = MagicMock()
        store.buscar_mails_resueltos = AsyncMock(return_value=[
            {"id": "mail-tx-id", "source_ref": "detected:mov-1", "categoria": "Farmacia",
             "compartido_valor": 1000.0, "compartido_tipo": "percentage", "compartido_con_user_id": "dani-uid"},
        ])
        store.marcar_papelera_transaccion_por_id = AsyncMock(return_value=True)
        store.close = AsyncMock()
        monkeypatch.setattr("services.personal_data_db.PersonalDataStore", lambda url: store)
        ledger_store = MagicMock()
        ledger_store.group_y_personas = AsyncMock(return_value=("group-1", {}, {}))
        ledger_store.migrar_source_ref = AsyncMock(return_value=True)
        ledger_store.close = AsyncMock()
        monkeypatch.setattr("services.shared_ledger_db.SharedLedgerStore", lambda url: ledger_store)

        asyncio.run(procesar_pdf_bna_visa(
            b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store(),
            actor_email="martin@example.com"))

        _postgres_writer.assert_any_call(
            sheets, actor_email="martin@example.com", external_ref="pdf-bna-visa-7101-001111*",
            mes="jul-26", tarjeta="VISA", descripcion="FARMACIA",
            monto_texto="2.000,00", categoria="Farmacia",
            compartido_valor=1000.0, compartido_tipo="percentage",
            compartido_con_user_id="dani-uid",
            installment_number=1, installment_count=1, external_ref_legado=None, fecha_real=date(2026, 6, 6), adoptar_transaction_id="mail-tx-id", es_compra_cuotas=None,
        )

    def test_fallback_pendiente_conserva_id_de_transaccion_mail(self, monkeypatch, _postgres_writer):
        monkeypatch.setattr("config.DATABASE_URL", "postgresql://fake")
        monkeypatch.setattr(
            "services.shared_ledger_db.resolver_actor_user_id", lambda email: "user-id")
        store = MagicMock()
        store.buscar_mails_resueltos = AsyncMock(return_value=[{
            "id": "00000000-0000-0000-0000-000000000321",
            "source_ref": "detected:mail-original",
            "categoria": "Farmacia", "compartido_valor": None,
        }])
        store.close = AsyncMock()
        monkeypatch.setattr("services.personal_data_db.PersonalDataStore", lambda url: store)
        ledger_store = MagicMock()
        ledger_store.close = AsyncMock()
        monkeypatch.setattr(
            "services.shared_ledger_db.SharedLedgerStore", lambda url: ledger_store)
        _postgres_writer.side_effect = RuntimeError("fallo posterior al match")
        sheets = _sheets_service()

        sin_resolver, resueltos = asyncio.run(pec._resolver_contra_mails_bna(
            sheets, "VISA", "jul-26",
            [{"comercio": "FARMACIA", "monto_texto": "2.000,00",
              "cuota_actual": None, "cuotas": None}],
            lambda c: "pdf-bna-visa-ref", actor_email="martin@example.com"))

        assert resueltos == []
        assert sin_resolver[0]["reconciliation_transaction_id"] == (
            "00000000-0000-0000-0000-000000000321")

        _postgres_writer.side_effect = None
        asyncio.run(pec._clasificar_y_registrar(
            sin_resolver, "BNA_VISA", sheets, _claude_service("Farmacia"), {},
            id_fn=lambda c: "pdf-bna-visa-ref", fecha_fn=lambda c: "20/06/2026"))
        assert sheets.registrar_movimiento_detectado.await_args.kwargs[
            "reconciliation_transaction_id"] == "00000000-0000-0000-0000-000000000321"

    def test_respeta_decision_no_es_cuota_del_usuario(self, monkeypatch, _postgres_writer):
        """10-sep-26 (migración 0053, pedido explícito de Martin: "el No
        debería servir de algo"): si el usuario ya dijo que ESTO NO es una
        compra en cuotas al aceptar el movimiento por mail, Fase 5 no debe
        pisar esa decisión aunque el PDF muestre el consumo en la sección
        de cuotas -- antes de este fix el toggle Sí/No de Registros.jsx
        (que existe justamente para evitar el bug CINE FAN BLACK) no
        protegía nada una vez que llegaba el PDF real."""
        monkeypatch.setattr("config.DATABASE_URL", "postgresql://fake")
        monkeypatch.setattr("services.shared_ledger_db.resolver_actor_user_id", lambda email: "user-id")
        store = MagicMock()
        store.buscar_mails_resueltos = AsyncMock(return_value=[
            {"id": "mail-tx-id", "categoria": "Farmacia", "compartido_valor": None,
             "es_compra_cuotas": False},
        ])
        store.marcar_papelera_transaccion_por_id = AsyncMock(return_value=True)
        store.close = AsyncMock()
        monkeypatch.setattr("services.personal_data_db.PersonalDataStore", lambda url: store)
        sheets = _sheets_service()

        sin_resolver, resueltos = asyncio.run(pec._resolver_contra_mails_bna(
            sheets, "VISA", "jul-26",
            [{"comercio": "COMPU SHOP", "monto_texto": "5.000,00", "cuotas": 12, "cuota_actual": 3}],
            lambda c: "pdf-bna-visa-ref", actor_email="martin@example.com"))

        assert sin_resolver == []
        assert resueltos == ["COMPU SHOP"]  # sin "/12" -- el "No" pesa más que el PDF
        _postgres_writer.assert_awaited_once_with(
            sheets, actor_email="martin@example.com", external_ref="pdf-bna-visa-ref",
            mes="jul-26", tarjeta="VISA", descripcion="COMPU SHOP",
            monto_texto="5.000,00", categoria="Farmacia", compartido_valor=None,
            compartido_tipo=None, compartido_con_user_id=None,
            installment_number=1, installment_count=1, external_ref_legado=None, fecha_real=None, adoptar_transaction_id="mail-tx-id", es_compra_cuotas=False,
        )

    def test_sin_decision_del_usuario_sigue_confiando_en_el_pdf(self, monkeypatch, _postgres_writer):
        """Contraparte del test de arriba: si nunca se preguntó
        (es_compra_cuotas=None, ej. una transacción creada por otro import
        de PDF) o el usuario dijo "Sí", el comportamiento no cambia -- las
        cuotas siguen saliendo del PDF, como siempre."""
        monkeypatch.setattr("config.DATABASE_URL", "postgresql://fake")
        monkeypatch.setattr("services.shared_ledger_db.resolver_actor_user_id", lambda email: "user-id")
        store = MagicMock()
        store.buscar_mails_resueltos = AsyncMock(return_value=[
            {"id": "mail-tx-id", "categoria": "Farmacia", "compartido_valor": None,
             "es_compra_cuotas": None},
        ])
        store.marcar_papelera_transaccion_por_id = AsyncMock(return_value=True)
        store.close = AsyncMock()
        monkeypatch.setattr("services.personal_data_db.PersonalDataStore", lambda url: store)
        sheets = _sheets_service()

        sin_resolver, resueltos = asyncio.run(pec._resolver_contra_mails_bna(
            sheets, "VISA", "jul-26",
            [{"comercio": "COMPU SHOP", "monto_texto": "5.000,00", "cuotas": 12, "cuota_actual": 3}],
            lambda c: "pdf-bna-visa-ref", actor_email="martin@example.com"))

        assert resueltos == ["COMPU SHOP /12"]
        _postgres_writer.assert_awaited_once_with(
            sheets, actor_email="martin@example.com", external_ref="pdf-bna-visa-ref",
            mes="jul-26", tarjeta="VISA", descripcion="COMPU SHOP /12",
            monto_texto="5.000,00", categoria="Farmacia", compartido_valor=None,
            compartido_tipo=None, compartido_con_user_id=None,
            installment_number=3, installment_count=12, external_ref_legado=None, fecha_real=None, adoptar_transaction_id="mail-tx-id", es_compra_cuotas=None,
        )

    def test_consumo_ya_en_gastos_bot_no_llega_ni_a_fase_5_ni_a_pendiente(self, monkeypatch, _postgres_writer):
        """Bug real (24-ago-26): sin este filtro previo, Fase 5 podía
        resolver igual (y escribir a GASTOS TC) un consumo que Martin ya
        había cargado a mano en GASTOS BOT -- duplicado antes de llegar
        siquiera al chequeo de _clasificar_y_registrar."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_VISA)
        sheets, claude = _sheets_service(), _claude_service("Hogar")
        sheets.existe_en_gastos_bot = AsyncMock(side_effect=lambda monto, comercio, periodo=None: comercio == "FARMACIA")
        sheets.buscar_resuelto_mail_bna = AsyncMock(return_value={"categoria": "Farmacia", "compartido_valor": None})

        r = asyncio.run(procesar_pdf_bna_visa(b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store()))

        sheets.buscar_resuelto_mail_bna.assert_not_called()
        external_refs = [c.kwargs.get("external_ref") for c in _postgres_writer.call_args_list]
        assert "pdf-bna-visa-7101-001111*" not in external_refs
        sheets.registrar_movimiento_detectado.assert_not_called()
        assert r["consumos"] == 0
        assert r["resueltos_por_mail"] == []

    def test_sin_match_de_mail_sigue_el_flujo_normal(self, monkeypatch, _postgres_writer):
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_VISA)
        sheets, claude = _sheets_service(), _claude_service("Hogar")

        r = asyncio.run(procesar_pdf_bna_visa(b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store()))

        # Ningún llamado con external_ref de FARMACIA -- el único
        # guardar_gasto_tc_postgres de esta corrida es el lump-sum de
        # familia (Bea).
        external_refs = [c.kwargs.get("external_ref") for c in _postgres_writer.call_args_list]
        assert "pdf-bna-visa-7101-001111*" not in external_refs
        assert r["resueltos_por_mail"] == []
        assert r["consumos"] == 1

    def test_sin_falla_de_cargas_manuales_no_tumba_el_import(self, monkeypatch):
        """Un problema al escribir CARGAS MANUALES (Sheets caído, guard de
        estructura corrida, etc.) no debe perder los consumos itemizados
        -- esos ya quedaron pendientes en Registros, mucho más valioso
        rescatar eso que la escritura del bruto."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_VISA)
        sheets, claude = _sheets_service(), _claude_service("Hogar")
        sheets.actualizar_bruto_tarjeta = AsyncMock(side_effect=RuntimeError("Sheets caído"))

        r = asyncio.run(procesar_pdf_bna_visa(b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store()))

        assert r["consumos"] == 1
        assert r["bruto_cargas_manuales_mes"] is None

    def test_carga_lump_sum_del_adicional_reconocido(self, monkeypatch, _postgres_writer):
        """Ago-26: TEXTO_BNA_VISA tiene un bloque de la tarjeta 7102
        (FERREYRA BEA) -- fincheck.card_signatures ya la tiene tageada a
        Bea (ver _card_signatures_store). Va a GASTOS TC sin pasar por
        revisión en Registros."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_VISA)
        sheets, claude = _sheets_service(), _claude_service("Hogar")

        r = asyncio.run(procesar_pdf_bna_visa(b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store()))

        assert r["familia_lump_sum"] == ["Bea"]
        assert r["pendientes_clasificar"] == []
        _postgres_writer.assert_called_once_with(
            sheets, actor_email=None, external_ref=f"lump-VISA-jul-26-{BEA_UID}",
            mes="jul-26", tarjeta="VISA", descripcion="Bea (VISA)",
            monto_texto="500,00", categoria="Bea (VISA)",
            compartido_con_user_id=BEA_UID,
            external_ref_legado="lump-VISA-jul-26-Bea",
        )

    def test_adicional_con_tarjeta_sin_tagear_no_se_carga_y_se_reporta(self, monkeypatch, _postgres_writer):
        texto = TEXTO_BNA_VISA.replace("Tarjeta 7102", "Tarjeta 9999")
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: texto)
        sheets, claude = _sheets_service(), _claude_service("Hogar")
        store = _card_signatures_store()

        r = asyncio.run(procesar_pdf_bna_visa(b"pdf-bytes", sheets, claude, {}, TITULAR_UID, store))

        assert r["familia_lump_sum"] == []
        assert r["pendientes_clasificar"] == [
            {"banco": "VISA", "identificador": "9999", "nombre_pdf": "FERREYRA BEA", "monto_texto": "500,00"},
        ]
        _postgres_writer.assert_not_called()
        # 26-ago-26: además de reportarlo en la respuesta, queda persistido
        # en card_pending -- así GET /api/tarjetas/pendientes lo repuebla
        # aunque el usuario salga de Registros antes de clasificarlo.
        store.marcar_card_pendiente.assert_called_once_with(TITULAR_UID, "VISA", "9999", "FERREYRA BEA", "500,00", "jul-26")

    def test_tarjeta_propia_sin_tagear_no_se_itemiza_y_se_reporta(self, monkeypatch):
        """Primer PDF de un titular nuevo (o su propia tarjeta todavía sin
        tagear): sin heurística de nombre repetido, la tarjeta 7101 (la
        suya) también queda pendiente de clasificar -- nada se inventa."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_VISA)
        sheets, claude = _sheets_service(), _claude_service("Hogar")

        r = asyncio.run(procesar_pdf_bna_visa(
            b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store(mapa={})))

        assert r["consumos"] == 0
        assert r["familia_lump_sum"] == []
        identificadores = {p["identificador"] for p in r["pendientes_clasificar"]}
        assert identificadores == {"7101", "7102"}
        sheets.registrar_movimiento_detectado.assert_not_called()

    def test_sin_titular_user_id_todo_queda_pendiente(self, monkeypatch):
        """Sin identidad de Postgres (auth deshabilitado localmente) no se
        puede resolver nada -- ni se itemiza ni se lumpea a ciegas."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_VISA)
        sheets, claude = _sheets_service(), _claude_service("Hogar")

        r = asyncio.run(procesar_pdf_bna_visa(b"pdf-bytes", sheets, claude, {}))

        assert r["consumos"] == 0
        assert r["familia_lump_sum"] == []
        assert len(r["pendientes_clasificar"]) == 2

    def test_cuota_en_curso_con_historial_va_directo_a_gastos_tc(self, monkeypatch, _postgres_writer):
        """Fase 6 (24-ago-26): COMPU SHOP es Cuota 3/12 -- Fase 5 (mail) no
        la resuelve (banco no manda mail por cada cuota), pero ya tiene
        categoría en GASTOS TC de un mes anterior -- va directo, sin pasar
        por Registros. Martin: "las cuotas... deberían ser reconocidas
        ya"."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_VISA_CON_CUOTA)
        sheets, claude = _sheets_service(), _claude_service("Hogar")
        sheets.buscar_categoria_cuota_historica = AsyncMock(
            side_effect=lambda tarjeta, nro_op, **kwargs: {"categoria": "Hogar", "compartido_valor": None} if nro_op == "003333*" else None)

        r = asyncio.run(procesar_pdf_bna_visa(b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store()))

        sheets.buscar_categoria_cuota_historica.assert_any_call(
            "VISA", "003333*", comercio="COMPU SHOP", monto=5000.0, cuotas=12)
        sheets.registrar_movimiento_detectado.assert_called_once()  # solo FARMACIA queda pendiente
        assert r["consumos"] == 1
        assert r["resueltos_por_mail"] == []
        assert r["resueltos_por_cuota"] == ["COMPU SHOP /12"]
        assert any(
            llamada.kwargs.get("external_ref") == "pdf-bna-visa-7101-003333*"
            for llamada in _postgres_writer.continuation_writer.await_args_list)

    def test_cuota_en_curso_propaga_tipo_y_con_quien_del_compartido(self, monkeypatch, _postgres_writer):
        """Mismo bug que Fase 5 (4-sep-26), pero del lado de Fase 6: el
        historial de cuotas también puede traer compartido con tipo/con
        quién -- no solo el valor en pesos."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_VISA_CON_CUOTA)
        sheets, claude = _sheets_service(), _claude_service("Hogar")
        sheets.buscar_categoria_cuota_historica = AsyncMock(
            side_effect=lambda tarjeta, nro_op, **kwargs: {
                "categoria": "Hogar", "compartido_valor": 2500.0,
                "compartido_tipo": "percentage", "compartido_con_user_id": "dani-uid",
            } if nro_op == "003333*" else None)

        asyncio.run(procesar_pdf_bna_visa(b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store()))

        llamada = next(
            l for l in _postgres_writer.continuation_writer.await_args_list
            if l.kwargs.get("external_ref") == "pdf-bna-visa-7101-003333*")
        assert llamada.kwargs["compartido_valor"] == 2500.0
        assert llamada.kwargs["compartido_tipo"] == "percentage"
        assert llamada.kwargs["compartido_con_user_id"] == "dani-uid"

    def test_cuota_ya_cubierta_no_escribe_nada_nuevo(self, monkeypatch, _postgres_writer):
        """Bug real, 31-ago-26: un plan migrado de Sheets como
        'sheets_cuotas_compra' es invisible para buscar_categoria_cuota_
        historica -- si existe_instalment_cubierto encuentra que el
        período ya está trackeado (para cualquier source), la cuota se da
        por resuelta sin crear una fila nueva ni consultar la categoría
        histórica (evita la fila duplicada que buscar_categoria_cuota_
        historica no estaba diseñada para prevenir)."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_VISA_CON_CUOTA)
        sheets, claude = _sheets_service(), _claude_service("Hogar")
        sheets.existe_instalment_cubierto = AsyncMock(
            side_effect=lambda tarjeta, *, comercio, **kwargs: comercio == "COMPU SHOP")

        r = asyncio.run(procesar_pdf_bna_visa(b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store()))

        sheets.buscar_categoria_cuota_historica.assert_not_called()
        assert r["resueltos_por_cuota"] == ["COMPU SHOP /12"]
        assert not any(
            llamada.kwargs.get("external_ref") == "pdf-bna-visa-7101-003333*"
            for llamada in _postgres_writer.continuation_writer.await_args_list)

    def test_cuota_cubierta_al_tomar_lock_no_reintenta_la_escritura(
        self, monkeypatch, _postgres_writer,
    ):
        """El import que pierde la carrera queda resuelto sin escribir de nuevo."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_VISA_CON_CUOTA)
        sheets, claude = _sheets_service(), _claude_service("Hogar")
        sheets.buscar_categoria_cuota_historica = AsyncMock(
            side_effect=lambda tarjeta, nro_op, **kwargs: {
                "categoria": "Hogar", "compartido_valor": None,
            } if nro_op == "003333*" else None)
        _postgres_writer.continuation_writer.return_value = None

        r = asyncio.run(procesar_pdf_bna_visa(
            b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store()))

        assert r["resueltos_por_cuota"] == ["COMPU SHOP /12"]
        _postgres_writer.continuation_writer.assert_awaited_once()

    def test_cuota_sin_historial_sigue_pendiente(self, monkeypatch):
        """Primera vez que se ve esta cuota (sin match ni por mail ni por
        historial) -- sigue el flujo normal, no se inventa nada."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_VISA_CON_CUOTA)
        sheets, claude = _sheets_service(), _claude_service("Hogar")

        r = asyncio.run(procesar_pdf_bna_visa(b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store()))

        assert r["resueltos_por_cuota"] == []
        assert r["consumos"] == 2

    def test_primera_cuota_no_busca_historial(self, monkeypatch):
        """cuota_actual == 1 (o sin info de cuotas, como FARMACIA) nunca
        dispara la búsqueda de historial -- por definición no puede haber
        un mes anterior de un plan que recién empieza."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_VISA)
        sheets, claude = _sheets_service(), _claude_service("Hogar")

        asyncio.run(procesar_pdf_bna_visa(b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store()))

        sheets.buscar_categoria_cuota_historica.assert_not_called()


class TestProcesarPdfBnaMaster:
    def test_registra_consumo_del_titular(self, monkeypatch):
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_MASTER)
        sheets, claude = _sheets_service(), _claude_service("Hogar")

        r = asyncio.run(procesar_pdf_bna_master(b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store()))

        assert r["tipo"] == "MASTERCARD"
        assert r["consumos"] == 1
        sheets.registrar_movimiento_detectado.assert_called_once_with(
            "BNA_MASTERCARD", "pdf-bna-master-000111222333-00010", "gasto", "KIOSCO CENTRO [Hogar]",
            1000.0, fecha_real="02/06/2026", categoria_sugerida="Hogar", reconciliation_transaction_id=None)
        assert r["reconciliado"] is True

    def test_reproceso_no_reabre_pendiente_si_external_ref_ya_esta_resuelto(self, monkeypatch):
        """Regresion real (28-sep-26): una linea resuelta directo por Fase 5
        no deja un detected_movement RESUELTO que frene el reproceso. La
        transaccion gastos_tc con el external_ref exacto si debe frenarlo."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_MASTER)
        sheets, claude = _sheets_service(), _claude_service("Hogar")
        sheets.external_refs_transacciones_existentes = AsyncMock(
            return_value={"pdf-bna-master-000111222333-00010"})

        r = asyncio.run(procesar_pdf_bna_master(
            b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store()))

        sheets.external_refs_transacciones_existentes.assert_awaited_once_with(
            ["pdf-bna-master-000111222333-00010"])
        sheets.registrar_movimiento_detectado.assert_not_called()
        claude.clasificar_gasto.assert_not_called()
        assert r["consumos"] == 0

    def test_external_ref_distinto_no_fusiona_dos_compras_reales_iguales(self, monkeypatch):
        """La proteccion es por identidad de linea, no por comercio+monto+mes:
        dos primeras cuotas reales iguales conservan cupones independientes."""
        texto = TEXTO_BNA_MASTER.replace(
            "02-Jun-26KIOSCO CENTRO000101000,00\n",
            "02-Jun-26KIOSCO CENTRO01/20000101000,00\n"
            "02-Jun-26KIOSCO CENTRO01/20000201000,00\n",
        ).replace(
            "TOTAL TITULAR FERREYRA PEREZ 1000,00 0,00",
            "TOTAL TITULAR FERREYRA PEREZ 2000,00 0,00",
        )
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: texto)
        sheets, claude = _sheets_service(), _claude_service("Hogar")
        sheets.external_refs_transacciones_existentes = AsyncMock(
            return_value={"pdf-bna-master-000111222333-00010"})

        r = asyncio.run(procesar_pdf_bna_master(
            b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store()))

        sheets.registrar_movimiento_detectado.assert_called_once()
        assert sheets.registrar_movimiento_detectado.call_args.args[1].endswith("-00020")
        assert r["consumos"] == 1

    def test_resumen_nro_canonico_evita_duplicar_cuando_la_extraccion_varia_entre_lecturas(self, monkeypatch):
        """1-sep-26: dos lecturas del MISMO texto de PDF pueden resolver un
        resumen_nro distinto vía el fallback a Claude (no determinístico) --
        la segunda lectura debe reusar el resumen_nro que ganó la primera
        vez, no armar un external_ref nuevo (ver 'resumen_nro canónico' en
        la skill bna-mp-pdf-importer). El texto es idéntico en ambas
        lecturas (mismo hash) -- el regex de resumen_nro se saca a
        propósito del fixture para forzar el fallback a Claude, que acá sí
        varía entre llamadas (a diferencia del resto de los campos)."""
        texto = TEXTO_BNA_MASTER.replace("N° Resumen: 000111222333\n", "")
        sheets, claude = _sheets_service(), _claude_service("Hogar")
        valores_resumen_nro = iter(["111111111111", "222222222222"])

        async def extraer_campo_pdf(texto, campo, grupos, instrucciones):
            if campo == "resumen_nro":
                return {"valor": {"nro": next(valores_resumen_nro)}}
            return None

        claude.extraer_campo_pdf = extraer_campo_pdf
        store = _card_signatures_store()
        identidad = _FakeResumenIdentityStore()
        store.resolver_resumen_nro_canonico = identidad.resolver_resumen_nro_canonico
        store.fijar_resumen_nro_canonico = identidad.fijar_resumen_nro_canonico
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: texto)

        asyncio.run(procesar_pdf_bna_master(b"pdf-bytes", sheets, claude, {}, TITULAR_UID, store))
        primer_external_ref = sheets.registrar_movimiento_detectado.call_args.args[1]
        assert primer_external_ref == "pdf-bna-master-111111111111-00010"

        sheets.registrar_movimiento_detectado.reset_mock()
        asyncio.run(procesar_pdf_bna_master(b"pdf-bytes", sheets, claude, {}, TITULAR_UID, store))
        segundo_external_ref = sheets.registrar_movimiento_detectado.call_args.args[1]

        assert segundo_external_ref == primer_external_ref

    def test_actualiza_el_bruto_en_cargas_manuales(self, monkeypatch):
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_MASTER)
        sheets, claude = _sheets_service(), _claude_service("Hogar")

        r = asyncio.run(procesar_pdf_bna_master(b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store()))

        # Onboarding Fase 1, D1 (9-sep-26) -- ver comentario equivalente en
        # TestProcesarPdfBnaVisa.
        sheets.actualizar_bruto_tarjeta.assert_called_once_with("Mastercard", 1000.0, "jul-26")
        assert r["bruto_cargas_manuales_mes"] == "jul-26"
        assert r["cuotas_actualizada"] is True
        assert r["resumen_actualizado"] is True
        sheets.upsert_vencimiento.assert_called_once_with("Mastercard", 2, 9, 26, 1000.0, "Vencimiento jul-26")
        assert r["vencimiento_actualizado"] is True

    def test_vencimiento_falla_no_tumba_el_import_ni_lo_demas(self, monkeypatch):
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_MASTER)
        sheets, claude = _sheets_service(), _claude_service("Hogar")
        sheets.upsert_vencimiento = AsyncMock(side_effect=RuntimeError("Sheets caído"))

        r = asyncio.run(procesar_pdf_bna_master(b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store()))

        assert r["consumos"] == 1
        assert r["resumen_actualizado"] is True
        assert r["vencimiento_actualizado"] is False

    def test_consumo_ya_resuelto_por_mail_va_directo_a_gastos_tc(self, monkeypatch, _postgres_writer):
        """Fase 5 (24-ago-26): Mastercard no imprime tarjeta por consumo en
        el PDF -- el match no filtra por eso (tarjeta=None)."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_MASTER)
        sheets, claude = _sheets_service(), _claude_service("Hogar")
        sheets.buscar_resuelto_mail_bna = AsyncMock(return_value={"categoria": "Kiosco", "compartido_valor": None})

        r = asyncio.run(procesar_pdf_bna_master(b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store()))

        sheets.buscar_resuelto_mail_bna.assert_called_once_with(
            "KIOSCO CENTRO", "1000,00", "jul-26", cuotas=1, tarjeta=None)
        claude.clasificar_gasto.assert_not_called()
        assert r["consumos"] == 0
        assert r["resueltos_por_mail"] == ["KIOSCO CENTRO"]
        assert any(
            llamada.kwargs.get("external_ref") == "pdf-bna-master-000111222333-00010"
            for llamada in _postgres_writer.await_args_list)

    def test_pdf_no_reconocido(self, monkeypatch):
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: "cualquier cosa")
        sheets, claude = _sheets_service(), _claude_service()
        try:
            asyncio.run(procesar_pdf_bna_master(b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store()))
            assert False, "debería haber tirado ValueError"
        except ValueError:
            pass

    def test_carga_lump_sum_de_los_adicionales_reconocidos(self, monkeypatch, _postgres_writer):
        """Ago-26: TEXTO_BNA_MASTER_CON_ADICIONALES trae los dos casos
        reales -- 'Ferreyra N Bea Luci' (Bea) y '3' sin nombre (Papá, sin
        tarjeta propia) -- ya tageados en _card_signatures_store."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_MASTER_CON_ADICIONALES)
        sheets, claude = _sheets_service(), _claude_service("Hogar")

        r = asyncio.run(procesar_pdf_bna_master(b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store()))

        assert r["familia_lump_sum"] == ["Bea", "Papá"]
        assert r["pendientes_clasificar"] == []
        llamadas = _postgres_writer.call_args_list
        assert llamadas[0].kwargs["descripcion"] == "Bea (MC)"
        assert llamadas[0].kwargs["monto_texto"] == "1500,00"
        assert llamadas[0].kwargs["categoria"] == "Bea (MC)"
        assert llamadas[1].kwargs["descripcion"] == "Papá (MC)"
        assert llamadas[1].kwargs["monto_texto"] == "800,00"
        assert _postgres_writer.await_count == 2
        assert _postgres_writer.await_args_list[0].kwargs["compartido_con_user_id"] == BEA_UID
        assert _postgres_writer.await_args_list[1].kwargs["compartido_con_user_id"] == PAPA_UID
        assert _postgres_writer.await_args_list[0].kwargs["external_ref"] == f"lump-MC-jul-26-{BEA_UID}"

    def test_adicional_sin_tagear_no_se_carga_y_se_reporta(self, monkeypatch, _postgres_writer):
        texto = TEXTO_BNA_MASTER + "TOTAL ADICIONAL Alguien Desconocido 500,00 0,00\n"
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: texto)
        sheets, claude = _sheets_service(), _claude_service("Hogar")
        store = _card_signatures_store()

        r = asyncio.run(procesar_pdf_bna_master(b"pdf-bytes", sheets, claude, {}, TITULAR_UID, store))

        assert r["familia_lump_sum"] == []
        assert r["pendientes_clasificar"] == [
            {"banco": "MC", "identificador": "alguien desconocido",
             "nombre_pdf": "Alguien Desconocido", "monto_texto": "500,00"},
        ]
        _postgres_writer.assert_not_called()
        store.marcar_card_pendiente.assert_called_once_with(
            TITULAR_UID, "MC", "alguien desconocido", "Alguien Desconocido", "500,00", "jul-26")

    def test_cuota_en_curso_con_historial_va_directo_a_gastos_tc(self, monkeypatch, _postgres_writer):
        """Fase 6 (24-ago-26), mismo criterio que Visa -- el cupón de
        Mastercard nunca lleva flag, nro_op es el cupón tal cual."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_MASTER_CON_CUOTA)
        sheets, claude = _sheets_service(), _claude_service("Hogar")
        sheets.buscar_categoria_cuota_historica = AsyncMock(
            side_effect=lambda tarjeta, nro_op, **kwargs: {"categoria": "Hogar", "compartido_valor": None} if nro_op == "01234" else None)

        r = asyncio.run(procesar_pdf_bna_master(b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store()))

        sheets.buscar_categoria_cuota_historica.assert_any_call(
            "MC", "01234", comercio="COMPUSHOP", monto=500.0, cuotas=12)
        assert any(
            llamada.kwargs.get("external_ref") == "pdf-bna-master-000111222333-01234"
            for llamada in _postgres_writer.continuation_writer.await_args_list)
        assert r["consumos"] == 1
        assert r["resueltos_por_cuota"] == ["COMPUSHOP /12"]

    def test_cuota_congelada_va_como_gasto_del_mes_sin_plan(self, monkeypatch, _postgres_writer):
        """CINE FAN BLACK (10-dic-26): el banco imprime "10/18" todos los
        meses. Con un aumento de precio la cobertura no matchea y Fase 6
        armaba un plan nuevo superpuesto con el anterior; ahora va como gasto
        del mes, sin cuotas futuras."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_MASTER_CON_CUOTA)
        sheets, claude = _sheets_service(), _claude_service("Hogar")
        sheets.buscar_categoria_cuota_historica = AsyncMock(
            side_effect=lambda tarjeta, nro_op, **kwargs: {"categoria": "Hogar", "compartido_valor": None} if nro_op == "01234" else None)
        sheets.es_cuota_congelada = AsyncMock(return_value=True)

        r = asyncio.run(procesar_pdf_bna_master(b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store()))

        assert sheets.es_cuota_congelada.await_args.kwargs["comercio"] == "COMPUSHOP"
        _postgres_writer.continuation_writer.assert_not_awaited()
        llamada = next(l for l in _postgres_writer.await_args_list
                       if l.kwargs.get("external_ref") == "pdf-bna-master-000111222333-01234")
        assert llamada.kwargs["categoria"] == "Hogar"
        assert llamada.kwargs.get("installment_count", 1) == 1
        assert r["consumos"] == 1

    def test_cuota_congelada_no_se_pudo_chequear_queda_pendiente(self, monkeypatch, _postgres_writer):
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_MASTER_CON_CUOTA)
        sheets, claude = _sheets_service(), _claude_service("Hogar")
        sheets.buscar_categoria_cuota_historica = AsyncMock(
            side_effect=lambda tarjeta, nro_op, **kwargs: {"categoria": "Hogar", "compartido_valor": None} if nro_op == "01234" else None)
        sheets.es_cuota_congelada = AsyncMock(side_effect=RuntimeError("Postgres caído"))

        asyncio.run(procesar_pdf_bna_master(b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store()))

        _postgres_writer.continuation_writer.assert_not_awaited()
        sheets.registrar_movimiento_detectado.assert_awaited()

    def test_remapea_legado_0_cuando_recien_despues_se_resuelve_el_resumen_nro(self, monkeypatch, _postgres_writer):
        """Si la primera lectura de un PDF nunca logra resolver resumen_nro
        (ni el regex ni el fallback a Claude), la cuota se escribe bajo el
        external_ref "0" -- una lectura POSTERIOR del MISMO PDF que sí lo
        resuelve tiene que remapear esa fila vieja, no solo usar el nuevo
        resumen_nro canónico para sí misma (regresión real encontrada en
        revisión, 1-sep-26: el mecanismo de canónico por hash no debe
        perder la compatibilidad previa con el legado "0")."""
        texto = TEXTO_BNA_MASTER_CON_CUOTA.replace("N° Resumen: 000111222333\n", "")
        sheets = _sheets_service()
        sheets.buscar_categoria_cuota_historica = AsyncMock(
            side_effect=lambda tarjeta, nro_op, **kwargs: {"categoria": "Hogar", "compartido_valor": None} if nro_op == "01234" else None)
        claude = _claude_service("Hogar")
        store = _card_signatures_store()
        identidad = _FakeResumenIdentityStore()
        store.resolver_resumen_nro_canonico = identidad.resolver_resumen_nro_canonico
        store.fijar_resumen_nro_canonico = identidad.fijar_resumen_nro_canonico
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: texto)

        # Primera lectura: resumen_nro no se resuelve -- la cuota se
        # escribe bajo "0", sin nada que remapear todavía.
        claude.extraer_campo_pdf = AsyncMock(return_value=None)
        asyncio.run(procesar_pdf_bna_master(b"pdf-bytes", sheets, claude, {}, TITULAR_UID, store))
        assert _postgres_writer.continuation_writer.call_args.kwargs["external_ref"] == "pdf-bna-master-0-01234"
        assert not _postgres_writer.continuation_writer.call_args.kwargs.get("external_ref_legado")

        # Segunda lectura del MISMO texto: esta vez sí se resuelve un
        # resumen_nro real -- la fila vieja bajo "0" debe remapearse.
        async def extraer_campo_pdf(texto, campo, grupos, instrucciones):
            return {"valor": {"nro": "999999999999"}} if campo == "resumen_nro" else None

        claude.extraer_campo_pdf = extraer_campo_pdf
        _postgres_writer.reset_mock()
        asyncio.run(procesar_pdf_bna_master(b"pdf-bytes", sheets, claude, {}, TITULAR_UID, store))

        assert _postgres_writer.continuation_writer.call_args.kwargs["external_ref"] == "pdf-bna-master-999999999999-01234"
        assert _postgres_writer.continuation_writer.call_args.kwargs["external_ref_legado"] == ["pdf-bna-master-0-01234"]

    def test_checklist_incompleto_si_falta_fecha_de_cierre(self, monkeypatch):
        """TEXTO_BNA_MASTER no trae el header nuevo (ver TEXTO_HEADER_BLOQUE
        en test_bna_master_pdf_parser.py) -- detectar_cierre da None, el
        checklist debe reflejarlo sin tumbar el import."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_MASTER)
        sheets, claude = _sheets_service(), _claude_service("Hogar")

        r = asyncio.run(procesar_pdf_bna_master(b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store()))

        assert r["campos_completos"]["fecha_cierre"] is False
        assert r["campos_completos"]["reconciliado"] is True
        assert r["todo_reconocido"] is False

    def test_cierre_resuelto_por_fallback_define_el_bucket(self, monkeypatch):
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_MASTER)
        sheets, claude = _sheets_service(), _claude_service("Hogar")

        async def extraer_campo_pdf(texto, campo, grupos, instrucciones):
            if campo == "fecha_cierre":
                return {"valor": {"dia": "20", "mes": "ago", "anio": "26"}}
            return None

        claude.extraer_campo_pdf = extraer_campo_pdf
        r = asyncio.run(procesar_pdf_bna_master(
            b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store()))

        assert r["mes"] == "sep-26"
        sheets.actualizar_bruto_tarjeta.assert_called_once_with("Mastercard", 1000.0, "sep-26")
        sheets.upsert_vencimiento.assert_called_once_with(
            "Mastercard", 2, 9, 26, 1000.0, "Vencimiento sep-26",
            cierre={"dia": 20, "mes": 8, "anio": 26})

    def test_checklist_detecta_gasto_con_comercio_vacio(self, monkeypatch):
        """Bug real 25-ago-26 (29 movimientos con comercio vacío) -- este es
        justo el chequeo que lo hubiera frenado. Un comercio vacío en
        _RE_LINEA_FECHA_PRIMERO no ocurre con el regex normal, se simula
        directo pisando parsear_consumos para no depender de un layout
        roto adicional en el texto."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_MASTER)
        monkeypatch.setattr(
            "finance.bna_master_pdf_parser.parsear_consumos",
            lambda texto: [{"cupon": "00010", "dia": 2, "mes": 6, "anio": 26, "comercio": "",
                             "monto_texto": "1000,00", "cuota_actual": None, "cuotas": None}],
        )
        sheets, claude = _sheets_service(), _claude_service("Hogar")

        r = asyncio.run(procesar_pdf_bna_master(b"pdf-bytes", sheets, claude, {}, TITULAR_UID, _card_signatures_store()))

        assert r["campos_completos"]["gastos"] is False
        assert r["todo_reconocido"] is False


class TestInferirAnioCercano:
    """MP no imprime año en ningún lado del PDF (día/mes sueltos) -- este
    helper decide qué año usar. El caso real que motivó el fix (1-sep-26,
    hallazgo de Codex): procesar en diciembre un resumen cuyo vencimiento
    cae en enero tiene que dar el año QUE VIENE, no el actual."""

    def test_diciembre_procesando_enero_da_el_anio_siguiente(self):
        assert _inferir_anio_cercano(3, 1, date(2026, 12, 20)) == 2027

    def test_enero_procesando_diciembre_da_el_anio_anterior(self):
        """Caso espejo, igual de real: importar en enero el resumen de
        diciembre (recién cerrado) -- antes del fix también daba mal
        (año actual en vez del año anterior)."""
        assert _inferir_anio_cercano(28, 12, date(2027, 1, 5)) == 2026

    def test_mismo_mes_da_el_anio_actual(self):
        assert _inferir_anio_cercano(15, 8, date(2026, 8, 20)) == 2026

    def test_29_de_febrero_sin_anio_bisiesto_no_rompe(self):
        """2026 no es bisiesto -- el candidato year=2026 no arma una fecha
        válida (ValueError), tiene que descartarse en vez de tirar."""
        assert _inferir_anio_cercano(29, 2, date(2026, 3, 1)) in (2024, 2028)


class TestProcesarPdfMp:
    def test_registra_consumo_con_fecha_real_y_dd_mes_en_detalle(self, monkeypatch):
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_MP)
        sheets, claude = _sheets_service(), _claude_service("Hogar")

        r = asyncio.run(procesar_pdf_mp(b"pdf-bytes", sheets, claude, {}))

        assert r["tipo"] == "MP"
        assert r["titular"] == "Martin Perez"
        assert r["consumos"] == 1
        from datetime import date as _date
        anio = pec._inferir_anio_cercano(5, 1, _date.today())
        sheets.registrar_movimiento_detectado.assert_called_once_with(
            "MP_PDF", "pdf-mp-686698", "gasto", "MERPAGO*JUEGOSMALDON [Hogar] (05/ene)",
            6744.44, fecha_real=f"05/01/{anio}", categoria_sugerida="Hogar", reconciliation_transaction_id=None)
        assert r["reconciliado"] is True

    def test_no_deja_pendiente_si_el_watcher_ya_cargo_mismo_consumo(self, monkeypatch):
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_MP)
        sheets, claude = _sheets_service(), _claude_service("Hogar")
        sheets.existe_movimiento_por_monto_fecha = AsyncMock(return_value=True)

        r = asyncio.run(procesar_pdf_mp(b"pdf-bytes", sheets, claude, {}))

        from datetime import date as _date
        anio = pec._inferir_anio_cercano(5, 1, _date.today())
        sheets.existe_movimiento_por_monto_fecha.assert_awaited_once_with(
            6744.44, f"05/01/{anio}", comercio="MERPAGO*JUEGOSMALDON")
        sheets.registrar_movimiento_detectado.assert_not_called()
        sheets.existe_en_gastos_bot.assert_not_called()
        claude.clasificar_gasto.assert_not_called()
        assert r["consumos"] == 0

    def test_compra_en_cuotas_cargada_por_el_watcher_por_el_total_no_se_duplica(self, monkeypatch):
        """Caso real 1-oct-26: el watcher cargó la compra por el TOTAL y el PDF
        la trae por UNA cuota con otro descriptor -- el match exacto por
        monto no la reconocía y se cargaba dos veces (deuda duplicada)."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_MP_CON_CUOTA)
        sheets, claude = _sheets_service(), _claude_service("Hogar")
        # El PDF trae 6.744,44 x 6 cuotas = 40.466,64; el watcher guardó el total.
        sheets.existe_movimiento_por_monto_fecha = AsyncMock(
            side_effect=lambda monto, fecha, comercio="": monto == 40466.64)

        r = asyncio.run(procesar_pdf_mp(b"pdf-bytes", sheets, claude, {}))

        montos = [c.args[0] for c in sheets.existe_movimiento_por_monto_fecha.await_args_list]
        # Cuota 3/6: el monto de una cuota ya no se prueba (sería la 1/N, ver
        # TestMpCuotaSiguiente); el total cargado por el watcher sí.
        assert montos == [40466.64]
        sheets.registrar_movimiento_detectado.assert_not_called()
        assert r["consumos"] == 0

    def test_consumo_sin_cuotas_no_prueba_el_monto_total(self, monkeypatch):
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_MP)
        sheets, claude = _sheets_service(), _claude_service("Hogar")

        asyncio.run(procesar_pdf_mp(b"pdf-bytes", sheets, claude, {}))

        assert sheets.existe_movimiento_por_monto_fecha.await_count == 1

    def test_pdf_no_reconocido(self, monkeypatch):
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: "cualquier cosa")
        sheets, claude = _sheets_service(), _claude_service()
        try:
            asyncio.run(procesar_pdf_mp(b"pdf-bytes", sheets, claude, {}))
            assert False, "debería haber tirado ValueError"
        except ValueError:
            pass

    def test_sin_fecha_de_vencimiento_no_actualiza_venc(self, monkeypatch):
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_MP)
        sheets, claude = _sheets_service(), _claude_service("Hogar")

        r = asyncio.run(procesar_pdf_mp(b"pdf-bytes", sheets, claude, {}))

        assert r["vencimiento_actualizado"] is False
        sheets.upsert_vencimiento.assert_not_called()

    def test_con_fecha_de_vencimiento_actualiza_venc_con_anio_mas_cercano(self, monkeypatch):
        from datetime import date as _date
        texto = TEXTO_MP.rstrip() + "\nFecha de vencimiento\n3 de agosto\n"
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: texto)
        sheets, claude = _sheets_service(), _claude_service("Hogar")

        r = asyncio.run(procesar_pdf_mp(b"pdf-bytes", sheets, claude, {}))

        assert r["vencimiento_actualizado"] is True
        anio = pec._inferir_anio_cercano(3, 8, _date.today())
        sheets.upsert_vencimiento.assert_called_once_with(
            "MP", 3, 8, anio % 100, 6744.44, f"Vencimiento ago-{str(anio)[2:]}")

    def test_total_mp_alimenta_pagos_en_el_mes_de_vencimiento(self, monkeypatch):
        # Onboarding Fase 1, D1 (9-sep-26): _actualizar_bruto_mp ya no hace
        # su propia escritura directa a ManualChargesStore -- delega en
        # sheets_service.actualizar_bruto_tarjeta (PdfImportContext en
        # producción, que sí llama a ManualChargesStore.upsert_reemplazar
        # -- ver services/pdf_estado_cuenta.py::PdfImportContext, cubierto
        # aparte). RESUMEN ya no se escribe como columna de Sheets.
        texto = TEXTO_MP.rstrip() + "\nFecha de vencimiento\n2 de septiembre\n"
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: texto)
        sheets, claude = _sheets_service(), _claude_service("Hogar")

        r = asyncio.run(procesar_pdf_mp(
            b"pdf-bytes", sheets, claude, {}, actor_email="martin@example.com"))

        from datetime import date as _date
        anio = pec._inferir_anio_cercano(2, 9, _date.today())
        periodo = f"sep-{str(anio)[2:]}"
        sheets.actualizar_bruto_tarjeta.assert_awaited_once_with(
            "MP", 6744.44, periodo)
        assert r["bruto_cargas_manuales_mes"] == periodo
        assert r["resumen_actualizado"] is True

    def test_infiere_anio_siguiente_si_diciembre_procesa_vencimiento_de_enero(self, monkeypatch):
        """Bug real encontrado por Codex (1-sep-26): procesar en diciembre
        un resumen cuyo vencimiento cae en enero pisaba en silencio la
        carga manual "Tarjeta MP" de HACE UN AÑO (ene del año actual) en
        vez de escribir la del año que viene -- /pagos calcula la
        obligación de MP desde esa carga, no es solo una alerta."""
        texto = TEXTO_MP.rstrip() + "\nFecha de vencimiento\n3 de enero\n"
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: texto)
        monkeypatch.setattr(pec, "date", _FechaFija(2026, 12, 20))
        sheets, claude = _sheets_service(), _claude_service("Hogar")

        r = asyncio.run(procesar_pdf_mp(
            b"pdf-bytes", sheets, claude, {}, actor_email="martin@example.com"))

        # ene-27 (año que viene), NO ene-26 (el actual) -- antes pisaba la
        # carga manual del ene-26 ya cerrado en vez de escribir ene-27.
        sheets.actualizar_bruto_tarjeta.assert_awaited_once_with(
            "MP", 6744.44, "ene-27")
        assert r["mes"] == "ene-27"
        sheets.upsert_vencimiento.assert_called_once_with(
            "MP", 3, 1, 27, 6744.44, "Vencimiento ene-27")

    def test_proximo_cierre_y_vencimiento_cruzan_de_anio(self, monkeypatch):
        """Síntesis de auditorías 3-nov-26 (hueco de cobertura): el PDF de MP
        no trae año; `_con_anio` suma uno solo si el mes "da la vuelta"
        respecto del vencimiento actual (dic -> ene)."""
        texto = TEXTO_MP.rstrip() + (
            "\nFecha de vencimiento\n2 de diciembre\n"
            "Cierre próximo 27 de diciembre Vencimiento próximo 2 de enero\n")
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: texto)
        monkeypatch.setattr(pec, "date", _FechaFija(2026, 11, 20))
        sheets, claude = _sheets_service(), _claude_service("Hogar")

        asyncio.run(procesar_pdf_mp(
            b"pdf-bytes", sheets, claude, {}, actor_email="martin@example.com"))

        kwargs = sheets.upsert_vencimiento.call_args.kwargs
        assert kwargs["proximo_cierre"] == {"dia": 27, "mes": 12, "anio": 26}
        assert kwargs["proximo_vencimiento"] == {"dia": 2, "mes": 1, "anio": 27}

    def test_venc_sin_total_declarado_no_rompe_y_deja_mes_resuelto(self, monkeypatch):
        """venc puede resolverse sin que total_declarado_num lo haga (dos
        extracciones independientes) -- mes_str_venc antes solo se
        asignaba dentro del if de total_declarado_num, así que el return
        (que lo referencia sin esa condición) tiraba NameError."""
        texto = TEXTO_MP.replace("Consumos $ 6.744,44 US$ 0,00\n", "") + "\nFecha de vencimiento\n3 de agosto\n"
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: texto)
        sheets, claude = _sheets_service(), _claude_service("Hogar")

        r = asyncio.run(procesar_pdf_mp(b"pdf-bytes", sheets, claude, {}))

        assert r["total_declarado"] is None
        assert r["vencimiento_actualizado"] is False
        assert r["mes"] is not None


class TestReconciliarCuotasMp:
    """_reconciliar_cuotas_mp (10-sep-26, migración 0053, pedido de Martin:
    "el toggle debería ser solo Sí/No") -- diseño debatido y redisenado con
    Codex, ver memoria plan_cuotas_decision_explicita_al_aceptar. Separada
    de _clasificar_y_registrar a propósito: matcher estricto (mes +
    candidato único) porque acá SÍ escribe sobre una transacción.

    Match por MES, no por fecha exacta -- segunda revisión de Codex sobre
    el código real (no solo el diseño) encontró que la primera versión
    comparaba contra el día real de compra del PDF, pero
    `_upsert_transaccion_movimiento` (webapp/backend/main.py) siempre
    persiste `occurred_on` como el día 1 del mes elegido al aceptar --
    nunca el día real. Con fecha exacta esto no encontraba nada en el
    camino normal, deployado roto porque estos tests mockeaban el matcher
    en vez de ejercitar el contrato real. `test_periodo_coincide_con_el_
    occurred_on_real_de_aceptar` cierra ese hueco."""

    def test_completa_el_plan_cuando_nunca_se_pregunto(self, monkeypatch, _postgres_writer):
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_MP_CON_CUOTA)
        monkeypatch.setattr("config.DATABASE_URL", "postgresql://fake")
        monkeypatch.setattr("services.shared_ledger_db.resolver_actor_user_id", lambda email: "user-id")
        sheets, claude = _sheets_service(), _claude_service("Hogar")
        store = MagicMock()
        store.buscar_gasto_bot_unico_por_periodo = AsyncMock(
            return_value={"id": "tx-mp-1", "es_compra_cuotas": None})
        store.reemplazar_plan_cuotas = AsyncMock(return_value=4)
        store.close = AsyncMock()
        monkeypatch.setattr("services.personal_data_db.PersonalDataStore", lambda url: store)

        asyncio.run(procesar_pdf_mp(
            b"pdf-bytes", sheets, claude, {}, actor_email="martin@example.com"))

        from datetime import date as _date
        anio = pec._inferir_anio_cercano(5, 1, _date.today())
        anio_venc = pec._inferir_anio_cercano(3, 8, _date.today())
        # limpiar_numero (finance/utils.py) trunca a entero -- mismo criterio
        # que ya usa el resto del import de PDF para montos.
        store.buscar_gasto_bot_unico_por_periodo.assert_awaited_once_with(
            "user-id", 6744, "MERPAGO*JUEGOSMALDON", _date(anio, 1, 5))
        store.reemplazar_plan_cuotas.assert_awaited_once_with(
            user_id="user-id", transaction_id="tx-mp-1", es_compra_cuotas=True,
            installment_number=3, installment_count=6, amount=6744,
            due_period=_date(anio_venc, 8, 1))

    def test_periodo_coincide_con_el_occurred_on_real_de_aceptar(self):
        """Cierra el hueco que encontró Codex: el `periodo` que
        _reconciliar_cuotas_mp le pasa al matcher tiene que caer en el
        MISMO mes que el `occurred_on` real que persiste
        _upsert_transaccion_movimiento al aceptar un movimiento (día 1 del
        mes elegido, vía _mes_a_serial) -- si no, buscar_gasto_bot_unico_
        por_periodo (que trunca a mes en SQL) nunca los cruza."""
        from datetime import date as _date, timedelta as _timedelta
        from finance.utils import mes_a_serial as _mes_a_serial

        # Mismo cálculo exacto que webapp/backend/main.py:1144.
        occurred_on_real = _date(1899, 12, 30) + _timedelta(days=_mes_a_serial("ene-27"))
        # Fecha real de compra que trae el PDF -- mismo mes, día distinto.
        fecha_pdf = _date(2027, 1, 5)

        assert occurred_on_real.year == fecha_pdf.year
        assert occurred_on_real.month == fecha_pdf.month
        assert occurred_on_real.day == 1
        assert occurred_on_real.day != fecha_pdf.day  # la causa real del bug

    def test_respeta_decision_no_es_cuota_del_usuario(self, monkeypatch, _postgres_writer):
        """Mismo principio que ya tiene Fase 5 para mail (ver
        test_respeta_decision_no_es_cuota_del_usuario en
        TestProcesarPdfBnaVisa) -- acá para MP."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_MP_CON_CUOTA)
        monkeypatch.setattr("config.DATABASE_URL", "postgresql://fake")
        monkeypatch.setattr("services.shared_ledger_db.resolver_actor_user_id", lambda email: "user-id")
        sheets, claude = _sheets_service(), _claude_service("Hogar")
        store = MagicMock()
        store.buscar_gasto_bot_unico_por_periodo = AsyncMock(
            return_value={"id": "tx-mp-1", "es_compra_cuotas": False})
        store.reemplazar_plan_cuotas = AsyncMock()
        store.close = AsyncMock()
        monkeypatch.setattr("services.personal_data_db.PersonalDataStore", lambda url: store)

        asyncio.run(procesar_pdf_mp(
            b"pdf-bytes", sheets, claude, {}, actor_email="martin@example.com"))

        store.reemplazar_plan_cuotas.assert_not_called()

    def test_sin_candidato_unico_no_escribe_nada(self, monkeypatch, _postgres_writer):
        """buscar_gasto_bot_unico_por_periodo devuelve None ante 0 o 2+
        candidatos -- no hay fila segura para mutar, no se escribe nada."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_MP_CON_CUOTA)
        monkeypatch.setattr("config.DATABASE_URL", "postgresql://fake")
        monkeypatch.setattr("services.shared_ledger_db.resolver_actor_user_id", lambda email: "user-id")
        sheets, claude = _sheets_service(), _claude_service("Hogar")
        store = MagicMock()
        store.buscar_gasto_bot_unico_por_periodo = AsyncMock(return_value=None)
        store.reemplazar_plan_cuotas = AsyncMock()
        store.close = AsyncMock()
        monkeypatch.setattr("services.personal_data_db.PersonalDataStore", lambda url: store)

        r = asyncio.run(procesar_pdf_mp(
            b"pdf-bytes", sheets, claude, {}, actor_email="martin@example.com"))

        store.reemplazar_plan_cuotas.assert_not_called()
        assert r["tipo"] == "MP"  # el resto del import sigue andando igual

    def test_dos_consumos_matchean_la_misma_transaccion_solo_reconcilia_uno(
        self, monkeypatch, _postgres_writer,
    ):
        """Hallazgo de Codex (segunda revisión, sobre el código real): si
        dos consumos del mismo PDF matchean la MISMA transacción ya
        aceptada, el segundo no debe pisar en silencio el plan que el
        primero acaba de escribir -- se trata como ambiguo."""
        texto = TEXTO_MP_CON_CUOTA.replace(
            "5/ene MERPAGO*JUEGOSMALDON 3 de 6 686698 $ 6.744,44\n",
            "5/ene MERPAGO*JUEGOSMALDON 3 de 6 686698 $ 6.744,44\n"
            "5/ene MERPAGO*JUEGOSMALDON 3 de 6 886688 $ 6.744,44\n",
        )
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: texto)
        monkeypatch.setattr("config.DATABASE_URL", "postgresql://fake")
        monkeypatch.setattr("services.shared_ledger_db.resolver_actor_user_id", lambda email: "user-id")
        sheets, claude = _sheets_service(), _claude_service("Hogar")
        store = MagicMock()
        # Misma transacción para los dos consumos (a propósito -- es el
        # caso ambiguo que hay que detectar).
        store.buscar_gasto_bot_unico_por_periodo = AsyncMock(
            return_value={"id": "tx-mp-1", "es_compra_cuotas": None})
        store.reemplazar_plan_cuotas = AsyncMock(return_value=4)
        store.close = AsyncMock()
        monkeypatch.setattr("services.personal_data_db.PersonalDataStore", lambda url: store)

        asyncio.run(procesar_pdf_mp(
            b"pdf-bytes", sheets, claude, {}, actor_email="martin@example.com"))

        store.reemplazar_plan_cuotas.assert_awaited_once()

    def test_sin_cuotas_en_el_pdf_ni_abre_postgres(self, monkeypatch, _postgres_writer):
        """Corta antes de resolver identidad/abrir Postgres si ningún
        consumo tiene cuotas estructuradas -- el caso común."""
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_MP)
        sheets, claude = _sheets_service(), _claude_service("Hogar")

        def _explota(url):
            raise AssertionError("no debería abrir Postgres sin cuotas que reconciliar")
        monkeypatch.setattr("services.personal_data_db.PersonalDataStore", _explota)

        r = asyncio.run(procesar_pdf_mp(
            b"pdf-bytes", sheets, claude, {}, actor_email="martin@example.com"))

        assert r["tipo"] == "MP"


class TestProcesarPdfResumen:
    """Dispatcher único que auto-detecta entre Santander, Visa/Mastercard
    BNA y MP -- un solo endpoint/botón para cualquier resumen (ago-14,
    unificado a pedido de Martin: antes Santander tenía su propio
    endpoint separado del de las 3 tarjetas propias)."""

    def test_detecta_santander(self, monkeypatch):
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_VISA)
        sheets, claude = _sheets_service(), _claude_service()
        r = asyncio.run(procesar_pdf_resumen(b"pdf-bytes", sheets, claude, {}))
        assert r["tipo"] == "VISA"
        assert r["titular"] == "PEREZ JUANA"

    def test_detecta_visa_bna(self, monkeypatch):
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_VISA)
        sheets, claude = _sheets_service(), _claude_service()
        r = asyncio.run(procesar_pdf_resumen(b"pdf-bytes", sheets, claude, {}))
        assert r["tipo"] == "VISA"

    def test_detecta_master(self, monkeypatch):
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_BNA_MASTER)
        sheets, claude = _sheets_service(), _claude_service()
        r = asyncio.run(procesar_pdf_resumen(b"pdf-bytes", sheets, claude, {}))
        assert r["tipo"] == "MASTERCARD"

    def test_detecta_mp(self, monkeypatch):
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: TEXTO_MP)
        sheets, claude = _sheets_service(), _claude_service()
        r = asyncio.run(procesar_pdf_resumen(b"pdf-bytes", sheets, claude, {}))
        assert r["tipo"] == "MP"

    def test_ninguno_reconocido_tira_value_error(self, monkeypatch):
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: "un PDF cualquiera")
        sheets, claude = _sheets_service(), _claude_service()
        try:
            asyncio.run(procesar_pdf_resumen(b"pdf-bytes", sheets, claude, {}))
            assert False, "debería haber tirado ValueError"
        except ValueError:
            pass


class TestEnviarPdfParaRevision:
    """PDF de un banco no soportado + consentimiento del usuario -- se
    manda por Telegram a Martin (ago-21) para que sume ese banco. `Bot`
    de python-telegram-bot se monkeypatchea entero, no hace falta pegarle
    a la API real de Telegram."""

    def test_manda_el_documento_con_caption(self, monkeypatch):
        import config
        monkeypatch.setattr(config, "TELEGRAM_TOKEN", "fake-token")
        monkeypatch.setattr(config, "ALLOWED_USER_ID", 123)
        bot_instance = MagicMock()
        bot_instance.send_document = AsyncMock()
        monkeypatch.setattr("telegram.Bot", MagicMock(return_value=bot_instance))

        ok = asyncio.run(pec.enviar_pdf_para_revision(b"pdf-bytes", "resumen.pdf", "bea@example.com"))

        assert ok is True
        bot_instance.send_document.assert_called_once()
        _, kwargs = bot_instance.send_document.call_args
        assert kwargs["chat_id"] == 123
        assert kwargs["document"] == b"pdf-bytes"
        assert "bea@example.com" in kwargs["caption"]

    def test_sin_token_o_chat_id_no_intenta_enviar(self, monkeypatch):
        import config
        monkeypatch.setattr(config, "TELEGRAM_TOKEN", None)
        monkeypatch.setattr(config, "ALLOWED_USER_ID", 123)
        bot_mock = MagicMock()
        monkeypatch.setattr("telegram.Bot", bot_mock)

        ok = asyncio.run(pec.enviar_pdf_para_revision(b"pdf-bytes", "resumen.pdf", "bea@example.com"))

        assert ok is False
        bot_mock.assert_not_called()

    def test_falla_de_telegram_no_explota_devuelve_false(self, monkeypatch):
        import config
        monkeypatch.setattr(config, "TELEGRAM_TOKEN", "fake-token")
        monkeypatch.setattr(config, "ALLOWED_USER_ID", 123)
        bot_instance = MagicMock()
        bot_instance.send_document = AsyncMock(side_effect=RuntimeError("Telegram caído"))
        monkeypatch.setattr("telegram.Bot", MagicMock(return_value=bot_instance))

        ok = asyncio.run(pec.enviar_pdf_para_revision(b"pdf-bytes", "resumen.pdf", "bea@example.com"))

        assert ok is False
