"""
tests/test_sheets_buscar_resuelto_mail_bna.py — SheetsService._sync_buscar_resuelto_mail_bna.

Fase 5 (24-ago-26): cierra el hueco real de que un consumo ya resuelto
por mail durante el mes (MAILS_BNA -- categoría y compartido ya
elegidos al aceptar) nunca llegaba a GASTOS TC, solo se descartaba del
pendiente (ver memoria feature-resumen-pdf-vs-compartido-diario). Esta
búsqueda es la que decide si un consumo del PDF se escribe directo en
GASTOS TC (match único) o sigue el flujo normal (clasificar+pendiente).

Match base (comercio substring normalizado + monto ±1 peso + mes
imputado), afinado con Cuotas y Últimos4 de tarjeta para bajar la
ambigüedad -- pedido explícito de Martin: "que no falle" el modelo,
cero riesgo de duplicar.

Correr: pytest tests/ -v
"""
from services.sheets import SheetsService

_CABECERA = [
    "Fecha", "Tipo", "Comercio", "Monto", "Últimos4", "Cuotas", "Mes Imputado",
    "Categoría", "ID Mail", "Compartido", "Compartido $", "Compartido con",
]


class _WorksheetFake:
    def __init__(self, filas):
        self._filas = filas

    def get_all_values(self, value_render_option=None):
        return self._filas


class _SpreadsheetFake:
    def __init__(self, ws, existe=True):
        self._ws = ws
        self._existe = existe

    def worksheet(self, nombre):
        if not self._existe:
            from gspread.exceptions import WorksheetNotFound
            raise WorksheetNotFound("no existe")
        return self._ws


def _svc_con(filas_datos, existe=True):
    svc = SheetsService("id-fake")
    ws = _WorksheetFake([_CABECERA] + filas_datos)
    svc._get_spreadsheet = lambda: _SpreadsheetFake(ws, existe=existe)
    return svc


def _fila(comercio, monto, mes_imputado, categoria="Hogar", ultimos4="7101", cuotas="1",
          compartido="No", compartido_valor="", compartido_con=""):
    return [
        "24/07/2026 10:00", "VISA", comercio, monto, ultimos4, cuotas, mes_imputado,
        categoria, "mid1", compartido, compartido_valor, compartido_con,
    ]


class TestBuscarResueltoMailBna:
    def test_matchea_por_comercio_monto_mes_y_cuotas(self):
        filas = [_fila("EDENORDIGITAL", 71836, "2026-09-05", categoria="Servicios casa")]
        svc = _svc_con(filas)
        r = svc._sync_buscar_resuelto_mail_bna("EDENORDIGITAL", 71836, "sep-26", cuotas=1)
        assert r == {"categoria": "Servicios casa", "compartido_valor": None}

    def test_incluye_compartido_valor_si_esta_marcado(self):
        filas = [_fila("MERPAGO*MERCADOLIBRE", 27318, "2026-09-05", categoria="Hogar",
                        cuotas="6", compartido="%", compartido_valor=13612.5)]
        svc = _svc_con(filas)
        r = svc._sync_buscar_resuelto_mail_bna("MERPAGO*MERCADOLIBRE /06", 27318, "sep-26", cuotas=6)
        assert r == {"categoria": "Hogar", "compartido_valor": 13612}  # limpiar_numero redondea

    def test_no_compartido_da_compartido_valor_none_pero_igual_matchea(self):
        filas = [_fila("KIOSCO", 1000, "2026-09-05", categoria="Comidas salidas")]
        svc = _svc_con(filas)
        r = svc._sync_buscar_resuelto_mail_bna("KIOSCO", 1000, "sep-26", cuotas=1)
        assert r == {"categoria": "Comidas salidas", "compartido_valor": None}

    def test_no_matchea_si_las_cuotas_difieren(self):
        """Dos compras del mismo comercio+monto pero distinto plan de
        cuotas -- la señal extra evita un falso match."""
        filas = [_fila("MEGATONE", 28149, "2026-09-05", cuotas="6")]
        svc = _svc_con(filas)
        assert svc._sync_buscar_resuelto_mail_bna("MEGATONE", 28149, "sep-26", cuotas=24) is None

    def test_pago_unico_matchea_contra_cuotas_1(self):
        filas = [_fila("FARMACIA", 2000, "2026-09-05", cuotas="1")]
        svc = _svc_con(filas)
        assert svc._sync_buscar_resuelto_mail_bna("FARMACIA", 2000, "sep-26", cuotas=1) is not None

    def test_filtra_por_tarjeta_cuando_se_pasa(self):
        filas = [_fila("KIOSCO", 1000, "2026-09-05", ultimos4="9999")]
        svc = _svc_con(filas)
        assert svc._sync_buscar_resuelto_mail_bna("KIOSCO", 1000, "sep-26", cuotas=1, tarjeta="7101") is None
        assert svc._sync_buscar_resuelto_mail_bna("KIOSCO", 1000, "sep-26", cuotas=1, tarjeta="9999") is not None

    def test_sin_tarjeta_no_filtra_por_eso(self):
        """Mastercard no imprime la tarjeta por consumo en el PDF --
        tarjeta=None no debe descartar candidatos por Últimos4."""
        filas = [_fila("KIOSCO", 1000, "2026-09-05", ultimos4="9999")]
        svc = _svc_con(filas)
        assert svc._sync_buscar_resuelto_mail_bna("KIOSCO", 1000, "sep-26", cuotas=1, tarjeta=None) is not None

    def test_sin_categoria_no_es_candidato(self):
        filas = [_fila("KIOSCO", 1000, "2026-09-05", categoria="")]
        svc = _svc_con(filas)
        assert svc._sync_buscar_resuelto_mail_bna("KIOSCO", 1000, "sep-26", cuotas=1) is None

    def test_match_ambiguo_devuelve_none(self):
        filas = [
            _fila("EMOVA SUBTE", 3517, "2026-09-05", cuotas="1"),
            _fila("EMOVA SUBTE", 3517, "2026-09-10", cuotas="1"),
        ]
        svc = _svc_con(filas)
        assert svc._sync_buscar_resuelto_mail_bna("EMOVA SUBTE", 3517, "sep-26", cuotas=1) is None

    def test_las_cuotas_desambiguan_un_caso_que_seria_ambiguo(self):
        """Mismo comercio+monto+mes pero DISTINTO plan de cuotas -- antes
        hubiera sido ambiguo (2 candidatos), la señal de cuotas lo resuelve."""
        filas = [
            _fila("MEGATONE", 500, "2026-09-05", categoria="Hogar", cuotas="6"),
            _fila("MEGATONE", 500, "2026-09-05", categoria="Regalos", cuotas="12"),
        ]
        svc = _svc_con(filas)
        assert svc._sync_buscar_resuelto_mail_bna("MEGATONE", 500, "sep-26", cuotas=6) == {
            "categoria": "Hogar", "compartido_valor": None}

    def test_no_matchea_si_el_mes_difiere(self):
        filas = [_fila("EDENORDIGITAL", 71836, "2026-08-05")]
        svc = _svc_con(filas)
        assert svc._sync_buscar_resuelto_mail_bna("EDENORDIGITAL", 71836, "sep-26", cuotas=1) is None

    def test_matchea_aunque_el_pdf_pegue_un_codigo_al_comercio(self):
        """Bug real "Federación Patronal" (24-ago-26): el PDF trajo el
        comercio pegado a un código de referencia sin espacio -- exigir el
        string completo del mail como substring nunca matcheaba. Con la
        primera palabra alcanza (comercio de varias palabras, sin
        ambigüedad)."""
        filas = [_fila("FEDERACION PATRONAL", 88888, "2026-09-05", categoria="Seguros")]
        svc = _svc_con(filas)
        r = svc._sync_buscar_resuelto_mail_bna(
            "FEDERACION PAT0001234567890-044-000", 88888, "sep-26", cuotas=1)
        assert r == {"categoria": "Seguros", "compartido_valor": None}

    def test_no_matchea_con_comercio_totalmente_distinto(self):
        """La relajación por primera palabra no abre la puerta a cualquier
        cosa -- un comercio sin ninguna palabra en común sigue sin
        matchear."""
        filas = [_fila("FEDERACION PATRONAL", 88888, "2026-09-05", categoria="Seguros")]
        svc = _svc_con(filas)
        assert svc._sync_buscar_resuelto_mail_bna("OTRO COMERCIO", 88888, "sep-26", cuotas=1) is None

    def test_matchea_cuando_el_pdf_trae_el_nombre_bare_sin_prefijo_del_mail(self):
        """Bug real "Rappi" (24-ago-26), dirección contraria al de
        Federación: acá el MAIL trae el nombre más largo ("DLO*Rappi", con
        el prefijo del agregador de pago) y el PDF el nombre bare
        ("RAPPI", ya fusionado con la propina, ver bna_visa_pdf_parser.py::
        _fusionar_propinas)."""
        filas = [_fila("DLO*Rappi", 23517, "2026-09-05", categoria="Comidas salidas")]
        svc = _svc_con(filas)
        r = svc._sync_buscar_resuelto_mail_bna("RAPPI", 23517, "sep-26", cuotas=1)
        assert r == {"categoria": "Comidas salidas", "compartido_valor": None}

    def test_sin_match_devuelve_none(self):
        svc = _svc_con([])
        assert svc._sync_buscar_resuelto_mail_bna("EDENORDIGITAL", 71836, "sep-26", cuotas=1) is None

    def test_hoja_inexistente_devuelve_none(self):
        svc = _svc_con([], existe=False)
        assert svc._sync_buscar_resuelto_mail_bna("EDENORDIGITAL", 71836, "sep-26", cuotas=1) is None
