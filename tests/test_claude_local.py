"""
tests/test_claude_local.py — services/claude.py, clasificación LOCAL (sin IA).

_intentar_clasificacion_local, extraer_palabra_clave y clasificar_gasto son
justo el camino "local-first" que la skill diccionario-clasificacion
describe como regla central del proyecto (nunca llamar a IA si hay match
local posible) — nunca tuvieron test propio.

ClaudeService() es seguro de instanciar sin red: el constructor solo arma
un cliente AsyncAnthropic (lazy, no llama a la API hasta el primer request).

Correr: pytest tests/ -v
"""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from finance.constants import CATEGORIAS_BASE, DICCIONARIO_CATEGORIAS
from services.claude import ClaudeService

svc = ClaudeService()


def test_extraer_campo_pdf_no_envia_temperature_al_sdk():
    servicio = ClaudeService()
    servicio.client.messages.create = AsyncMock(return_value=SimpleNamespace(
        content=[SimpleNamespace(text='{"valor": null, "regex": null}')]
    ))

    assert asyncio.run(servicio.extraer_campo_pdf(
        "texto", "fecha_cierre", ["dia", "mes", "anio"], "extraer fecha",
    )) is None
    kwargs = servicio.client.messages.create.await_args.kwargs
    assert "temperature" not in kwargs


class TestIntentarClasificacionLocal:
    def test_match_directo_con_monto(self):
        r = svc._intentar_clasificacion_local("compré en el coto 5000", {"coto": "Supermercado"})
        assert r["categoria"] == "Supermercado"
        assert r["monto"] == "5000"
        assert r["metodo"] == "local"
        assert r["palabra_clave"] == "coto"

    def test_sin_match_devuelve_none(self):
        assert svc._intentar_clasificacion_local("compré algo raro 5000", {"coto": "Supermercado"}) is None

    def test_word_boundary_no_matchea_dentro_de_otra_palabra(self):
        # "coto" no debe matchear dentro de "cotorra" (\b explícito en el regex).
        assert svc._intentar_clasificacion_local("compré una cotorra 5000", {"coto": "Supermercado"}) is None

    def test_descripcion_sin_monto_ni_relleno_cae_a_la_palabra_clave(self):
        r = svc._intentar_clasificacion_local("coto", {"coto": "Supermercado"})
        assert r["descripcion"] == "Coto"

    def test_descripcion_saca_el_monto_del_texto(self):
        r = svc._intentar_clasificacion_local("nafta 15000 en shell", {"shell": "Nafta"})
        assert "15000" not in r["descripcion"]

    def test_matching_ignora_tildes_en_ambas_direcciones(self):
        assert svc._intentar_clasificacion_local("heladeria 5000", {"heladería": "Comidas salidas"})
        assert svc._intentar_clasificacion_local("heladería 5000", {"heladeria": "Comidas salidas"})

    def test_match_local_usa_regex_unica_para_monto_abreviado(self):
        r = svc._intentar_clasificacion_local("coto 20k", {"coto": "Supermercado"})
        assert r["monto"].lower() == "20k"

    def test_clave_con_caracteres_especiales_no_rompe_el_regex(self):
        # "dia%" tiene un caracter que re.escape debe neutralizar.
        r = svc._intentar_clasificacion_local("compre en dia% 3000", {"dia%": "Supermercado"})
        assert r is not None
        assert r["categoria"] == "Supermercado"

    def test_regresion_dia_porciento_contra_el_diccionario_real(self):
        # Bug real (jul-26): con \b\b puro, "dia%" NUNCA matcheaba ningún
        # mensaje real (el % es no-word, así que \b no aplica cuando le
        # sigue un espacio o el final del texto). Se prueba acá contra el
        # DICCIONARIO_CATEGORIAS real, no un dict sintético.
        assert DICCIONARIO_CATEGORIAS.get("dia%") == "Supermercado"
        for texto in ("compré en dia% 3000", "gasté en el dia% 500", "dia% 1000"):
            r = svc._intentar_clasificacion_local(texto, DICCIONARIO_CATEGORIAS)
            assert r is not None, f"'dia%' no matcheó en: {texto!r}"
            assert r["categoria"] == "Supermercado"

    def test_ninguna_clave_real_rompe_al_construir_el_regex(self):
        # Sanity sweep: cada clave del diccionario fijo real debe poder
        # armar un patrón válido (_limite_regex + re.escape) sin explotar,
        # sea cual sea el primer/último caracter.
        for palabra_clave in DICCIONARIO_CATEGORIAS:
            svc._intentar_clasificacion_local(f"texto de prueba con {palabra_clave} adentro", DICCIONARIO_CATEGORIAS)


class TestMatchContraComercioConSimbolos:
    """Bug real (jul-26): extraer_palabra_clave() guarda las claves
    aprendidas SIN símbolos (ej. "MERPAGO*BOSTONBAR" -> "merpagobostonbar"),
    pero _intentar_clasificacion_local buscaba esa clave tal cual dentro del
    texto CON el símbolo real del comercio — nunca volvía a matchear.
    Confirmado en vivo: "veces_usada" se quedaba en 0 y el bot preguntaba la
    categoría de nuevo en cada compra, aunque la palabra ya estuviera
    aprendida. Afecta sobre todo a comercios de Mercado Pago (MERPAGO*X,
    PVS*X, NSS*X...)."""

    def test_clave_aprendida_matchea_el_comercio_con_asterisco(self):
        r = svc._intentar_clasificacion_local(
            "MERPAGO*BOSTONBAR 14000", {"merpagobostonbar": "Comidas trabajo"})
        assert r is not None
        assert r["metodo"] == "local"
        assert r["categoria"] == "Comidas trabajo"
        assert r["palabra_clave"] == "merpagobostonbar"

    def test_clave_aprendida_matchea_comercio_con_coma_y_signos(self):
        # "NSS*FIRST,COFFEE!_" -> extraer_palabra_clave guarda "nssfirstcoffee_"
        r = svc._intentar_clasificacion_local(
            "NSS*FIRST,COFFEE!_ 5100", {"nssfirstcoffee_": "Comidas trabajo"})
        assert r is not None
        assert r["categoria"] == "Comidas trabajo"

    def test_no_fusiona_palabras_separadas_por_espacio(self):
        # La normalización saca símbolos DENTRO de cada palabra, pero no
        # debe pegar dos palabras separadas por espacio en una sola.
        assert svc._intentar_clasificacion_local(
            "la casa del pan 3000", {"acasa": "Hogar"}) is None

    def test_clave_fija_con_simbolo_propio_sigue_funcionando(self):
        # No debe romper el caso ya cubierto (dia%): la segunda pasada solo
        # se agrega, nunca reemplaza a la búsqueda original.
        r = svc._intentar_clasificacion_local("compré en dia% 3000", {"dia%": "Supermercado"})
        assert r is not None
        assert r["categoria"] == "Supermercado"

    def test_palabra_aprendida_de_extraer_palabra_clave_matchea_despues(self):
        # Integración end-to-end del ciclo completo: aprender -> volver a ver.
        extraccion = svc.extraer_palabra_clave("MERPAGO*SPORTCLUB 73600")
        palabra = extraccion["palabra_candidata"]
        r = svc._intentar_clasificacion_local(
            "MERPAGO*SPORTCLUB 73600", {palabra: "Gimnasio"})
        assert r is not None
        assert r["categoria"] == "Gimnasio"


class TestPrioridadClaveMasEspecifica:
    """Bug real (jul-26): "DLO*Rappi Pro" (suscripción, Servicios digitales)
    se clasificaba como "Comidas salidas" porque el diccionario tenía tanto
    "rappi" (genérico, pedidos de comida) como "rappi pro" (específico), y
    el matching recorría el dict en orden de inserción — "rappi" está
    primero y matchea igual (el "*" de "DLO*Rappi" ya es un boundary válido
    para \\brappi\\b), así que nunca se llegaba a evaluar la clave más
    específica. "rappipro" (pegado, sin espacio) tampoco es una solución:
    el texto real trae a "Rappi" y "Pro" separados por un espacio, así que
    esa clave nunca puede matchear este formato sin importar el orden."""

    def test_clave_mas_larga_gana_aunque_la_generica_matchee_primero(self):
        diccionario = {"rappi": "Comidas salidas", "rappi pro": "Servicios digitales"}
        r = svc._intentar_clasificacion_local("DLO*Rappi Pro 9990", diccionario)
        assert r is not None
        assert r["categoria"] == "Servicios digitales"
        assert r["palabra_clave"] == "rappi pro"

    def test_rappi_solo_sigue_siendo_comidas_salidas(self):
        diccionario = {"rappi": "Comidas salidas", "rappi pro": "Servicios digitales"}
        r = svc._intentar_clasificacion_local("DLO*Rappi 15000", diccionario)
        assert r is not None
        assert r["categoria"] == "Comidas salidas"
        assert r["palabra_clave"] == "rappi"


class TestExtraerPalabraClave:
    def test_saca_monto_y_relleno(self):
        r = svc.extraer_palabra_clave("gasté 5000 en el gimnasio")
        assert r["monto"] == "5000"
        assert "gimnasio" in r["descripcion"].lower()
        assert r["palabra_candidata"] == "gimnasio"

    def test_ambiguo_si_quedan_varias_palabras(self):
        r = svc.extraer_palabra_clave("compré cosas varias del hogar 2000")
        assert r["ambiguo"] is True

    def test_no_ambiguo_con_una_sola_palabra(self):
        r = svc.extraer_palabra_clave("gimnasio 5000")
        assert r["ambiguo"] is False
        assert r["palabra_candidata"] == "gimnasio"

    def test_sin_palabras_reconocibles_usa_el_texto_original(self):
        r = svc.extraer_palabra_clave("de en la")  # todo relleno, sin monto
        assert r["palabra_candidata"] is None
        assert r["descripcion"]  # no queda vacío, cae al texto original


class TestClasificarGasto:
    def test_con_match_local_metodo_local(self):
        r = asyncio.run(svc.clasificar_gasto("compré en coto 5000", diccionario_bot=None))
        assert r["metodo"] == "local"
        assert r["categoria"] == "Supermercado"

    def test_diccionario_bot_se_combina_con_el_fijo(self):
        # Una palabra que NO está en DICCIONARIO_CATEGORIAS pero sí en el
        # diccionario aprendido (bot_data) debe matchear igual. Se usa una
        # clave inventada que no colisiona con ninguna del diccionario fijo
        # (ej. "club" ya existe fijo -> "Club", por eso no se reusa acá), con
        # una categoría real del catálogo vigente (la validación del contrato de
        # clasificación degrada cualquier categoría que no esté en el
        # catálogo vigente a "Desconocido", ver test_categoria_aprendida_invalida_degrada_a_desconocido).
        r = asyncio.run(svc.clasificar_gasto(
            "pagué el trapito de la esquina 8000",
            diccionario_bot={"trapito": "Hogar"}))
        assert r["metodo"] == "local"
        assert r["categoria"] == "Hogar"

    def test_sin_match_devuelve_sin_match_para_botonera(self):
        r = asyncio.run(svc.clasificar_gasto("cosa rarisima nueva 5000", diccionario_bot=None))
        assert r["metodo"] == "sin_match"
        assert r["categoria"] is None
        assert r["palabra_candidata"] is not None

    def _mockear_categorias(self, monkeypatch, categorias: list[str]):
        # Corte Postgres (H1, 7-sep-26): clasificar_gasto valida contra
        # finance.categorias.categorias_de, que ya no lee Sheets.
        import finance.categorias as categorias_mod

        class Store:
            def __init__(self, _database_url): pass
            async def close(self): pass
            async def listar_categorias(self, _user_id):
                return categorias

        monkeypatch.setattr(categorias_mod, "PersonalDataStore", Store)

    def test_categoria_aprendida_invalida_degrada_a_desconocido(self, caplog, monkeypatch):
        self._mockear_categorias(monkeypatch, CATEGORIAS_BASE + ["Mascotas"])
        sheets = SimpleNamespace(_detected_movements_user_id="usuario-fake")
        r = asyncio.run(svc.clasificar_gasto(
            "trapito 8000", diccionario_bot={"trapito": "Categoria borrada"},
            sheets_service=sheets,
        ))
        assert r["categoria"] == "Desconocido"
        assert "Categoría inválida" in caplog.text

    def test_categoria_propia_del_bot_es_valida(self, monkeypatch):
        self._mockear_categorias(monkeypatch, CATEGORIAS_BASE + ["Rocky"])
        sheets = SimpleNamespace(_detected_movements_user_id="usuario-fake")
        r = asyncio.run(svc.clasificar_gasto(
            "pagué rocky 8000", diccionario_bot={"rocky": "Rocky"},
            sheets_service=sheets,
        ))
        assert r["categoria"] == "Rocky"
