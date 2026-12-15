"""
tests/test_sheets_ledger.py — parser fila->dict del LEDGER_COMPARTIDO legado
(Sheet congelado; lo usan scripts/reconciliar_ledger_compartido.py y
scripts/exportar_delta_rollback.py). El ledger vivo está en Postgres.
"""
import json

from services.sheets import SheetsService

SERIAL = 46233  # 30/07/2026
_parse = SheetsService._fila_a_movimiento_ledger


def _fila(id_="lg-1", splits_json="", modo="igual"):
    return [id_, SERIAL, "Super", "Supermercado", 1000, "ARS", "Martin", "Martin, Daniela",
            modo, splits_json, "NO", "webapp", "x@x.com", "31/07/2026 10:00:00"]


def test_parsea_movimiento_completo():
    m = _parse(_fila(splits_json=json.dumps({"Daniela": 700}), modo="exacto"))
    assert m["id"] == "lg-1"
    assert m["participantes"] == ["Martin", "Daniela"]
    assert m["splits"] == {"Daniela": 700}
    assert m["modo"] == "exacto"
    assert m["es_pago"] is False
    assert m["origen"] == "webapp"


def test_splits_json_invalido_no_rompe():
    assert _parse(_fila(splits_json="{roto"))["splits"] == {}


def test_fila_vacia_devuelve_none():
    assert _parse([""]) is None
