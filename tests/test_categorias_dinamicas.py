import asyncio
from types import SimpleNamespace

from finance.categorias import categorias_de
from finance.constants import CATEGORIAS_BASE


def _sheets_fake(user_id="usuario-fake"):
    return SimpleNamespace(_detected_movements_user_id=user_id)


def _mockear_listar_categorias(monkeypatch, categorias: list[str]):
    """Corte Postgres (H1, 7-sep-26): categorias_de ya no lee Sheets, lee
    PersonalDataStore.listar_categorias -- estos tests mockean esa store en
    vez de sheets_service.leer_categorias_propias (que ya no se llama)."""
    import finance.categorias as categorias_mod

    class Store:
        def __init__(self, _database_url): pass
        async def close(self): pass
        async def listar_categorias(self, _user_id):
            return categorias

    monkeypatch.setattr(categorias_mod, "PersonalDataStore", Store)


def test_union_sin_propias_devuelve_solo_las_18_base_en_orden(monkeypatch):
    _mockear_listar_categorias(monkeypatch, sorted(CATEGORIAS_BASE, key=str.casefold))
    resultado = asyncio.run(categorias_de(_sheets_fake()))
    assert len(resultado) == 18
    assert resultado == sorted(CATEGORIAS_BASE, key=str.casefold)


def test_union_elimina_duplicados_y_ordena_base_mas_propias(monkeypatch):
    # La dedup y el orden ya los garantiza Postgres (constraint + ORDER BY
    # lower(name)) -- este test verifica que categorias_de devuelve lo que
    # la store le da, sin reprocesarlo en Python.
    _mockear_listar_categorias(monkeypatch, sorted(set(CATEGORIAS_BASE) | {"Rocky"}, key=str.casefold))
    resultado = asyncio.run(categorias_de(_sheets_fake()))
    assert resultado == sorted(set(CATEGORIAS_BASE) | {"Rocky"}, key=str.casefold)
    assert resultado.count("Hogar") == 1
