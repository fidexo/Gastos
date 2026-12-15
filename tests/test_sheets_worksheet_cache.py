"""Evita que cada endpoint vuelva a consultar los metadatos del Sheet."""

from concurrent.futures import ThreadPoolExecutor

from services.sheets import SheetsService


class _WorksheetFake:
    title = "LEDGER_COMPARTIDO"


class _SpreadsheetFake:
    def __init__(self):
        self.llamadas = 0
        self.ws = _WorksheetFake()

    def worksheet(self, nombre):
        assert nombre == "LEDGER_COMPARTIDO"
        self.llamadas += 1
        return self.ws


def test_cachea_lookup_de_worksheet():
    spreadsheet = _SpreadsheetFake()
    servicio = SheetsService("id-fake")
    servicio._get_spreadsheet = lambda: spreadsheet

    assert servicio._get_worksheet("LEDGER_COMPARTIDO") is spreadsheet.ws
    assert servicio._get_worksheet("LEDGER_COMPARTIDO") is spreadsheet.ws
    assert spreadsheet.llamadas == 1


def test_serializa_lookup_concurrente_de_worksheet():
    spreadsheet = _SpreadsheetFake()
    servicio = SheetsService("id-fake")
    servicio._get_spreadsheet = lambda: spreadsheet

    with ThreadPoolExecutor(max_workers=8) as executor:
        resultados = list(executor.map(lambda _: servicio._get_worksheet("LEDGER_COMPARTIDO"), range(16)))

    assert all(resultado is spreadsheet.ws for resultado in resultados)
    assert spreadsheet.llamadas == 1
