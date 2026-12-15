"""
tests/test_vistos_store.py — services/vistos_store.py.

Extraído de la lógica copiada igual en mp_watcher.py y gmail_watcher.py
(jul-24) — nunca tuvo test propio en ninguno de los dos lugares.

Usa tmp_path para no tocar mp_vistos.json/bna_vistos.json reales.

Correr: pytest tests/ -v
"""
import json

from services.vistos_store import cargar_vistos, guardar_vistos, es_primera_corrida


class TestEsPrimeraCorrida:
    def test_archivo_inexistente_es_primera_corrida(self, tmp_path):
        assert es_primera_corrida(str(tmp_path / "no_existe.json")) is True

    def test_archivo_existente_no_es_primera_corrida(self, tmp_path):
        p = tmp_path / "vistos.json"
        p.write_text("[]")
        assert es_primera_corrida(str(p)) is False


class TestCargarVistos:
    def test_primera_corrida_devuelve_vacio_sin_leer_nada(self, tmp_path):
        # Ni siquiera intenta abrir el archivo si primera_corrida=True.
        assert cargar_vistos(str(tmp_path / "no_existe.json"), primera_corrida=True) == []

    def test_lee_lo_ya_guardado(self, tmp_path):
        p = tmp_path / "vistos.json"
        p.write_text(json.dumps(["abc123", "def456"]))
        assert cargar_vistos(str(p), primera_corrida=False) == ["abc123", "def456"]

    def test_archivo_corrupto_no_rompe(self, tmp_path):
        p = tmp_path / "vistos.json"
        p.write_text("{esto no es json valido")
        assert cargar_vistos(str(p), primera_corrida=False) == []

    def test_archivo_no_existe_pero_no_es_primera_corrida_no_rompe(self, tmp_path):
        # Caso borde: alguien borró el archivo a mano después del arranque.
        assert cargar_vistos(str(tmp_path / "borrado.json"), primera_corrida=False) == []


class TestGuardarVistos:
    def test_guarda_la_lista_completa(self, tmp_path):
        p = tmp_path / "vistos.json"
        guardar_vistos(str(p), ["a", "b", "c"], max_vistos=500)
        assert json.loads(p.read_text()) == ["a", "b", "c"]

    def test_recorta_al_maximo_quedandose_con_los_ultimos(self, tmp_path):
        p = tmp_path / "vistos.json"
        vistos = [f"id{i}" for i in range(10)]
        guardar_vistos(str(p), vistos, max_vistos=3)
        assert json.loads(p.read_text()) == ["id7", "id8", "id9"]

    def test_no_rompe_si_no_puede_escribir(self, tmp_path):
        # Path a un directorio inexistente (padre no existe) -> falla el
        # open(), pero la función no debe propagar la excepción.
        ruta_invalida = str(tmp_path / "no_existe" / "vistos.json")
        guardar_vistos(ruta_invalida, ["a"], max_vistos=500)  # no debe tirar
