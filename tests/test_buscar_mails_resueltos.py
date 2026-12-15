"""Fase 5 del PDF: cruce de renglones del resumen contra mails ya aceptados
(services/personal_data_db.py::buscar_mails_resueltos).

9-dic-26: además de comercio+monto, cruza por monto + día real del mail. Antes
el banco nombraba distinto al comercio ("WWW.COTODIGITAL.COM.AR/SU" vs "COTO")
o había varios consumos iguales (subte), el cruce no daba exactamente uno y el
importador salteaba el renglón porque "ya existía" el mail: el consumo quedaba
vivo solo como mail (~$800k/mes de Visa sin categoría en Finanzas).
"""
import asyncio
from datetime import date

from tests.test_personal_data_categories_crud import USER_ID, _store

DIC = date(2026, 12, 1)


def _mail(id_, desc, monto, fecha, categoria="Transportes", compartido_con=None, mismo_mes=True):
    return {"mismo_mes": mismo_mes, "id": id_, "description": desc, "amount": monto, "shared_type": None,
            "shared_value": None, "shared_with_user_id": compartido_con,
            "es_compra_cuotas": None, "source_ref": f"detected:{id_}",
            "category": categoria, "fecha_real": fecha}


def _buscar(mails, consumos):
    store, _ = _store(fetchall=mails)
    return asyncio.run(store.buscar_mails_resueltos(USER_ID, DIC, consumos))


def test_nombre_distinto_cruza_por_monto_y_dia():
    mails = [_mail("m1", "WWW.COTODIGITAL.COM.AR/SU", 206517, date(2026, 10, 23), "Supermercado")]
    [match] = _buscar(mails, [{"comercio": "SUPERMERCADOS COTO 45", "monto": 206517, "fecha": date(2026, 10, 23)}])
    assert match["id"] == "m1" and match["categoria"] == "Supermercado"


def test_sin_fecha_mantiene_el_criterio_viejo():
    mails = [_mail("m1", "WWW.COTODIGITAL.COM.AR/SU", 206517, date(2026, 10, 23))]
    assert _buscar(mails, [{"comercio": "SUPERMERCADOS COTO 45", "monto": 206517, "fecha": None}]) == [None]


def test_otro_dia_no_cruza():
    mails = [_mail("m1", "WWW.COTODIGITAL.COM.AR/SU", 206517, date(2026, 10, 24))]
    assert _buscar(mails, [{"comercio": "SUPERMERCADOS COTO 45", "monto": 206517, "fecha": date(2026, 10, 23)}]) == [None]


def test_dos_subtes_iguales_del_mismo_dia_emparejan_con_mails_distintos():
    dia = date(2026, 10, 8)
    mails = [_mail("m1", "EMOVA SUBTE", 3719, dia), _mail("m2", "EMOVA SUBTE", 3719, dia)]
    consumo = {"comercio": "EMOVA SUBTE", "monto": 3719, "fecha": dia}
    a, b = _buscar(mails, [consumo, dict(consumo)])
    assert {a["id"], b["id"]} == {"m1", "m2"}


def test_tres_renglones_y_dos_mails_deja_uno_sin_resolver():
    dia = date(2026, 10, 8)
    mails = [_mail("m1", "EMOVA SUBTE", 3719, dia), _mail("m2", "EMOVA SUBTE", 3719, dia)]
    consumo = {"comercio": "EMOVA SUBTE", "monto": 3719, "fecha": dia}
    resultado = _buscar(mails, [consumo, dict(consumo), dict(consumo)])
    assert resultado[2] is None and resultado[0]["id"] != resultado[1]["id"]


def test_candidatos_del_dia_no_intercambiables_no_cruzan():
    """Mismo día y monto pero uno compartido y otro no: no se elige a ciegas."""
    dia = date(2026, 11, 5)
    mails = [_mail("m1", "PERTUTTI", 11600, dia, "Comidas trabajo"),
             _mail("m2", "PERTUTTI", 11600, dia, "Comidas trabajo", compartido_con="u-dani")]
    assert _buscar(mails, [{"comercio": "MERPAGO*X", "monto": 11600, "fecha": dia}]) == [None]


def test_mail_compartido_devuelve_el_id_de_la_persona_como_texto():
    """psycopg devuelve uuid.UUID; el ledger hace .strip() del id y la mudanza
    de deuda fallaba siempre ('UUID' object has no attribute 'strip')."""
    import uuid
    persona = uuid.UUID("ba08d6d4-088d-51f4-80e7-5fbf885bf5ee")
    mail = {**_mail("m1", "Res VILLA FICCION", 65283, date(2026, 9, 30), "Carnicería", persona),
            "shared_type": "percentage", "shared_value": 32674}
    [match] = _buscar([mail], [{"comercio": "RES VILLA FICCION", "monto": 65283, "fecha": None}])
    assert match["compartido_con_user_id"] == str(persona)


def test_mail_del_dia_de_cierre_quedo_en_el_mes_anterior():
    """Compra del 22-oct (cierre Visa): el mail quedó en nov, el banco la
    cobró en el resumen de dic (SportClub $84.000, 9-dic-26)."""
    dia = date(2026, 10, 22)
    mails = [_mail("m1", "MERPAGO*SPORTCLUB", 84000, dia, "Deportes", mismo_mes=False)]
    [match] = _buscar(mails, [{"comercio": "MERPAGO*SPORTCLU", "monto": 84000, "fecha": dia}])
    assert match["id"] == "m1"


def test_mes_anterior_no_cruza_por_comercio_sin_fecha():
    mails = [_mail("m1", "MERPAGO*SPORTCLUB", 84000, date(2026, 10, 22), mismo_mes=False)]
    assert _buscar(mails, [{"comercio": "MERPAGO*SPORTCLUB", "monto": 84000, "fecha": None}]) == [None]


def test_un_dia_de_diferencia_con_mismo_comercio():
    """Federación Patronal: mail 20-oct, renglón del PDF 19.10."""
    mails = [_mail("m1", "FEDERACION PATRONAL", 88888, date(2026, 10, 20), "Seguros")]
    [match] = _buscar(mails, [{"comercio": "FEDERACION PAT0001234567890-044-000",
                               "monto": 88888, "fecha": date(2026, 10, 19)}])
    assert match["id"] == "m1"


def test_un_dia_de_diferencia_con_otro_comercio_no_cruza():
    mails = [_mail("m1", "MERPAGO*LAMARY", 11000, date(2026, 10, 22))]
    assert _buscar(mails, [{"comercio": "MERPAGO*PERTUTTIPLAZA", "monto": 11000,
                            "fecha": date(2026, 10, 23)}]) == [None]


def test_un_dia_de_diferencia_no_le_roba_el_mail_al_cruce_exacto():
    """Subtes de días seguidos: el exacto se resuelve primero y el vecino no
    toma un mail ya usado."""
    mails = [_mail("m22", "EMOVA SUBTE", 2914, date(2026, 10, 22)),
             _mail("m23", "EMOVA SUBTE", 2914, date(2026, 10, 23))]
    a, b = _buscar(mails, [
        {"comercio": "EMOVA SUBTE X", "monto": 2914, "fecha": date(2026, 10, 24)},
        {"comercio": "EMOVA SUBTE X", "monto": 2914, "fecha": date(2026, 10, 23)},
    ])
    assert b["id"] == "m23" and a is None


def test_dos_dias_de_diferencia_con_mismo_comercio():
    mails = [_mail("m1", "FEDERACION PATRONAL", 88888, date(2026, 9, 20), "Seguros")]
    [match] = _buscar(mails, [{"comercio": "FEDERACION PAT0001234567890-044-000",
                               "monto": 88888, "fecha": date(2026, 9, 18)}])
    assert match["id"] == "m1"


def test_tres_dias_de_diferencia_no_cruza():
    mails = [_mail("m1", "FEDERACION PATRONAL", 88888, date(2026, 9, 21))]
    assert _buscar(mails, [{"comercio": "FEDERACION PAT0001234567890-044-000",
                            "monto": 88888, "fecha": date(2026, 9, 18)}]) == [None]


def test_un_dia_de_diferencia_ambiguo_no_cruza():
    mails = [_mail("m1", "EMOVA SUBTE", 2914, date(2026, 10, 22)),
             _mail("m2", "EMOVA SUBTE", 2914, date(2026, 10, 24))]
    assert _buscar(mails, [{"comercio": "EMOVA SUBTE X", "monto": 2914,
                            "fecha": date(2026, 10, 23)}]) == [None]


def test_debito_repetido_de_visa_lleva_fecha_si_el_comprobante_es_de_otro_mes():
    from services.pdf_estado_cuenta import _id_fn_visa_debitos_repetidos

    class Fake:
        async def filas_por_external_ref(self, refs):
            return {"pdf-bna-visa-0001-019686*": {"mes": date(2026, 9, 1), "dia": None, "monto": 88888},
                    "pdf-bna-visa-0001-000777*": {"mes": date(2026, 11, 1), "dia": date(2026, 11, 2), "monto": 1},
                    "pdf-bna-visa-0001-454685*": {"mes": date(2026, 9, 1), "dia": None, "monto": 1}}

    base = lambda c: f"pdf-bna-visa-0001-{c['referencia']}{c['flag']}"
    fed = {"referencia": "019686", "flag": "*", "dia": 19, "mes": 10, "anio": 26}
    mismo_mes = {"referencia": "000777", "flag": "*", "dia": 2, "mes": 11, "anio": 26}
    cuota = {"referencia": "454685", "flag": "*", "dia": 3, "mes": 8, "anio": 26, "cuotas": 9}
    nuevo = {"referencia": "555555", "flag": "*", "dia": 4, "mes": 11, "anio": 26}
    id_fn = asyncio.run(_id_fn_visa_debitos_repetidos(Fake(), [fed, mismo_mes, cuota, nuevo], "nov-26", base))
    assert id_fn(fed) == "pdf-bna-visa-0001-019686*-191026"
    assert id_fn(mismo_mes) == base(mismo_mes)
    assert id_fn(cuota) == base(cuota)
    assert id_fn(nuevo) == base(nuevo)


def _peajes():
    base = lambda c: f"pdf-bna-visa-0001-{c['referencia']}{c['flag']}"
    a = {"referencia": "000001", "flag": "*", "dia": 1, "mes": 9, "anio": 26, "monto_texto": "1.876,54"}
    b = {"referencia": "000001", "flag": "*", "dia": 8, "mes": 9, "anio": 26, "monto_texto": "497,08"}
    return base, a, b


class _FakePeajes:
    def __init__(self, filas):
        self.filas = filas

    async def filas_por_external_ref(self, refs):
        return self.filas

    @staticmethod
    def limpiar_numero(texto):
        from finance.utils import limpiar_numero
        return limpiar_numero(texto)


def test_cupon_repetido_en_el_mismo_resumen_primera_carga():
    """Bug real 10-dic-26: dos peajes 000001* en el resumen vto oct-26 y el
    segundo chocaba en external_ref y se perdía."""
    from services.pdf_estado_cuenta import _id_fn_visa_debitos_repetidos
    base, a, b = _peajes()
    id_fn = asyncio.run(_id_fn_visa_debitos_repetidos(_FakePeajes({}), [a, b], "oct-26", base))
    assert id_fn(a) == "pdf-bna-visa-0001-000001*"
    assert id_fn(b) == "pdf-bna-visa-0001-000001*-080926"


def test_cupon_repetido_reprocesa_con_las_refs_de_produccion():
    """Producción: la base quedó en el del 08-sep y el del 01-sep se cargó a
    mano como -010926. Reprocesar tiene que generar esas mismas refs."""
    from services.pdf_estado_cuenta import _id_fn_visa_debitos_repetidos
    base, a, b = _peajes()
    filas = {"pdf-bna-visa-0001-000001*": {"mes": date(2026, 10, 1), "dia": date(2026, 9, 8), "monto": 497}}
    id_fn = asyncio.run(_id_fn_visa_debitos_repetidos(_FakePeajes(filas), [a, b], "oct-26", base))
    assert id_fn(a) == "pdf-bna-visa-0001-000001*-010926"
    assert id_fn(b) == "pdf-bna-visa-0001-000001*"
    # Fila vieja sin día guardado: desempata por monto.
    filas["pdf-bna-visa-0001-000001*"]["dia"] = None
    id_fn = asyncio.run(_id_fn_visa_debitos_repetidos(_FakePeajes(filas), [a, b], "oct-26", base))
    assert (id_fn(a), id_fn(b)) == ("pdf-bna-visa-0001-000001*-010926", "pdf-bna-visa-0001-000001*")


def test_cupon_repetido_mismo_dia_y_base_de_otro_mes():
    from services.pdf_estado_cuenta import _id_fn_visa_debitos_repetidos
    base, a, b = _peajes()
    b = {**b, "dia": 1}
    filas = {"pdf-bna-visa-0001-000001*": {"mes": date(2026, 9, 1), "dia": date(2026, 8, 3), "monto": 800}}
    id_fn = asyncio.run(_id_fn_visa_debitos_repetidos(_FakePeajes(filas), [a, b], "oct-26", base))
    assert id_fn(a) == "pdf-bna-visa-0001-000001*-010926"
    assert id_fn(b) == "pdf-bna-visa-0001-000001*-010926-2"


def test_no_poder_leer_las_refs_frena_la_importacion():
    """Auditoría 10-dic: antes caía a la identidad base y el peaje repetido
    se perdía en silencio."""
    import pytest
    from services.pdf_estado_cuenta import _id_fn_visa_debitos_repetidos
    base, a, b = _peajes()

    class Rota(_FakePeajes):
        async def filas_por_external_ref(self, refs):
            raise RuntimeError("Postgres caído")

    with pytest.raises(RuntimeError):
        asyncio.run(_id_fn_visa_debitos_repetidos(Rota({}), [a, b], "oct-26", base))


def test_un_mail_no_se_usa_para_dos_renglones():
    """Revisión Codex 9-dic-26: el cruce por comercio no excluía el mail que
    ya había tomado el cruce por fecha -> dos filas de Tarjeta por un mail."""
    mails = [_mail("m1", "LAMARY", 11000, date(2026, 11, 5))]
    a, b = _buscar(mails, [
        {"comercio": "LAMARY", "monto": 11000, "fecha": date(2026, 11, 5)},
        {"comercio": "LAMARY", "monto": 11000, "fecha": date(2026, 11, 9)},
    ])
    assert a["id"] == "m1" and b is None
