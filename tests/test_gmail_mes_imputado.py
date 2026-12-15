import asyncio
from datetime import date
from types import SimpleNamespace

import services.gmail_watcher as watcher
import services.resumen_db as resumen_db


def test_timeout_postgres_usa_fallback_y_cierra_store(monkeypatch):
    instancias = []

    class StoreLento:
        def __init__(self, _database_url):
            self.cerrado = False
            instancias.append(self)

        async def proximo_cierre_tarjeta(self, *_args):
            await asyncio.sleep(10)

        async def close(self):
            self.cerrado = True

    monkeypatch.setattr(resumen_db, "ResumenStore", StoreLento)
    monkeypatch.setattr(watcher, "CIERRE_DB_TIMEOUT_SECONDS", 0.01)
    sheets = SimpleNamespace(
        _database_url="postgresql://no-se-usa",
        _detected_movements_user_id="user-1",
    )

    resultado = asyncio.run(watcher.mes_imputado_bna(
        sheets, "VISA", date(2026, 7, 15)))

    assert resultado == "ago-26"
    assert instancias[0].cerrado is True


def _store_con_cierres(monkeypatch, proximo, ultimo):
    class Store:
        def __init__(self, _database_url):
            pass

        async def proximo_cierre_tarjeta(self, *_args):
            return proximo

        async def ultimo_cierre_tarjeta(self, *_args):
            return ultimo

        async def close(self):
            pass

    monkeypatch.setattr(resumen_db, "ResumenStore", Store)
    return SimpleNamespace(
        _database_url="postgresql://no-se-usa", _detected_movements_user_id="user-1")


def test_consumo_posterior_al_ultimo_cierre_conocido_va_al_ciclo_siguiente(monkeypatch):
    """Cierre 24-sep (vence oct): un gasto del 28-sep va a nov, no a oct."""
    sheets = _store_con_cierres(monkeypatch, None, date(2026, 9, 24))
    assert asyncio.run(watcher.mes_imputado_bna(sheets, "VISA", date(2026, 9, 28))) == "nov-26"


def test_consumo_hasta_el_cierre_proyectado_sigue_en_el_mismo_ciclo(monkeypatch):
    sheets = _store_con_cierres(monkeypatch, None, date(2026, 9, 24))
    # Cierre proyectado 24-oct: un gasto del 10-oct entra en el ciclo que vence en nov.
    assert asyncio.run(watcher.mes_imputado_bna(sheets, "VISA", date(2026, 10, 10))) == "nov-26"
    # Y uno del 25-oct ya es del que vence en dic.
    assert asyncio.run(watcher.mes_imputado_bna(sheets, "VISA", date(2026, 10, 25))) == "dic-26"


def test_sin_ningun_cierre_conocido_sigue_el_fallback_calendario(monkeypatch):
    sheets = _store_con_cierres(monkeypatch, None, None)
    assert asyncio.run(watcher.mes_imputado_bna(sheets, "VISA", date(2026, 9, 28))) == "oct-26"


def test_proyectar_cierre_recorta_fin_de_mes():
    assert watcher.proyectar_cierre(date(2026, 1, 31), date(2026, 2, 5)) == date(2026, 2, 28)


def test_redes_de_tarjeta_normaliza_el_label_del_mail_de_santander():
    assert watcher.redes_de_tarjeta("Santander Visa Crédito") == ["VISA"]
    assert watcher.redes_de_tarjeta("Santander American Express") == ["AMEX", "AMERICAN EXPRESS"]
    assert watcher.redes_de_tarjeta("MASTER") == ["MASTER", "MASTERCARD", "MC"]
    assert watcher.redes_de_tarjeta("VISA") == ["VISA"]
    assert watcher.redes_de_tarjeta("Otra") == ["OTRA"]


def test_label_santander_consulta_la_red_canonica(monkeypatch):
    redes_vistas = []

    class Store:
        def __init__(self, _database_url):
            pass

        async def proximo_cierre_tarjeta(self, _user, redes, _fecha):
            redes_vistas.append(redes)
            return date(2026, 10, 24)

        async def close(self):
            pass

    monkeypatch.setattr(resumen_db, "ResumenStore", Store)
    sheets = SimpleNamespace(_database_url="x", _detected_movements_user_id="u")

    # Consumo del 28-sep con cierre 24-oct: ciclo que vence en nov, no el fallback (oct).
    assert asyncio.run(watcher.mes_imputado_bna(
        sheets, "Santander Visa Crédito", date(2026, 9, 28))) == "nov-26"
    assert redes_vistas == [["VISA"]]


def _store_con_vencimiento(monkeypatch, proximo, ultimo, vencimiento):
    class Store:
        def __init__(self, _database_url):
            pass

        async def proximo_cierre_tarjeta(self, *_args):
            return proximo

        async def ultimo_cierre_tarjeta(self, *_args):
            return ultimo

        async def vencimiento_de_cierre(self, _user, _redes, cierre):
            return vencimiento(cierre) if callable(vencimiento) else vencimiento

        async def close(self):
            pass

    monkeypatch.setattr(resumen_db, "ResumenStore", Store)
    return SimpleNamespace(
        _database_url="postgresql://no-se-usa", _detected_movements_user_id="user-1")


def test_cierre_que_vence_el_mismo_mes_no_suma_un_mes_de_mas(monkeypatch):
    """Visa de Dani: cierre 1-oct, vence 9-oct -> bucket oct (no nov)."""
    sheets = _store_con_vencimiento(monkeypatch, date(2026, 10, 1), None, date(2026, 10, 9))
    assert asyncio.run(watcher.mes_imputado_bna(sheets, "VISA", date(2026, 9, 28))) == "oct-26"


def test_consumo_posterior_a_un_cierre_que_vence_el_mismo_mes_va_al_ciclo_siguiente(monkeypatch):
    """Cierre 1-oct (vence 9-oct): un consumo del 5-oct cae en el ciclo que
    cierra ~1-nov y vence ~9-nov -> nov, no dic."""
    sheets = _store_con_vencimiento(monkeypatch, None, date(2026, 10, 1), date(2026, 10, 9))
    assert asyncio.run(watcher.mes_imputado_bna(sheets, "VISA", date(2026, 10, 5))) == "nov-26"


def test_vencimiento_al_mes_siguiente_sigue_igual(monkeypatch):
    """Cierre 27-ago vence 4-sep (caso real): consumo del 2-sep -> ciclo siguiente -> oct."""
    sheets = _store_con_vencimiento(monkeypatch, None, date(2026, 8, 27), date(2026, 9, 4))
    assert asyncio.run(watcher.mes_imputado_bna(sheets, "VISA", date(2026, 9, 2))) == "oct-26"


def test_consumo_posterior_al_proximo_cierre_impreso_proyecta_desde_esa_fecha(monkeypatch):
    """29-oct-26: Master cerró 22-oct y el PDF imprimió próximo cierre 19-nov
    (vence 2-dic). Un consumo del 20-nov, antes de subir el PDF de nov, ya
    es del ciclo que vence en ene -- proyectando desde el 22-oct (mismo día)
    caía en dic. ultimo_cierre_tarjeta devuelve el 19-nov impreso."""
    sheets = _store_con_vencimiento(
        monkeypatch, None, date(2026, 11, 19),
        lambda cierre: date(2026, 12, 2) if cierre == date(2026, 11, 19) else None)
    assert asyncio.run(watcher.mes_imputado_bna(sheets, "MASTER", date(2026, 11, 20))) == "ene-27"
    assert asyncio.run(watcher.mes_imputado_bna(sheets, "MASTER", date(2026, 12, 19))) == "ene-27"


def test_sin_vencimiento_coherente_conserva_el_mas_uno(monkeypatch):
    sheets = _store_con_vencimiento(monkeypatch, date(2026, 10, 1), None, None)
    assert asyncio.run(watcher.mes_imputado_bna(sheets, "VISA", date(2026, 9, 28))) == "nov-26"


def test_periodo_compartido_es_el_mes_en_que_cierra_el_resumen(monkeypatch):
    """30-nov-26: Compartido corta igual que Mis Finanzas (cierre real),
    pero rotula por el mes del cierre. Cierres reales de Martin: 22-oct y
    19-nov. Un 13-oct va a oct; un 24-oct (ya cerró octubre) va a nov."""
    class Store:
        def __init__(self, _database_url):
            pass

        async def proximo_cierre_tarjeta(self, _user_id, _redes, desde):
            return next((c for c in (date(2026, 10, 22), date(2026, 11, 19)) if c >= desde), None)

        async def ultimo_cierre_tarjeta(self, *_args):
            return date(2026, 11, 19)

        async def close(self):
            pass

    monkeypatch.setattr(resumen_db, "ResumenStore", Store)
    periodo = lambda d: asyncio.run(watcher.periodo_compartido_tarjeta("pg://x", "u", "VISA", d))
    assert periodo(date(2026, 10, 13)) == "oct-26"
    assert periodo(date(2026, 10, 24)) == "nov-26"
    assert periodo(date(2026, 11, 19)) == "nov-26"   # el día del cierre entra
    assert periodo(date(2026, 11, 20)) == "dic-26"   # proyectado 19-dic


def test_periodo_compartido_sin_cierres_devuelve_none(monkeypatch):
    _store_con_cierres(monkeypatch, None, None)
    assert asyncio.run(watcher.periodo_compartido_tarjeta("pg://x", "u", "VISA", date(2026, 9, 28))) is None
