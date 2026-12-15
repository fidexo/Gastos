"""
tests/test_resumen_anual.py — finance/utils.py::agregar_anual.

Agregación año-por-año: nominal siempre, pesos constantes (vía
factor_deflactor) y equivalente USD cuando hay datos completos para TODOS
los meses del año — si falta un solo mes, esa columna queda en None en vez
de mezclar meses ajustados y sin ajustar en el mismo total.

Movido de handlers/consultas.py (20-oct-26, reducción del bot a único
avisador de consumos): /resumen_anual del bot se borró; _formato_ajustes
era exclusivo de ese comando y se borró con él (sin caller productivo
fuera del bot). agregar_anual la sigue usando la webapp.

Correr: pytest tests/ -v
"""
from finance.utils import agregar_anual


class TestAgregarAnual:
    def test_nominal_siempre_se_calcula(self):
        r = agregar_anual({"ene-26": 1000, "feb-26": 2000}, {}, {}, "feb-26")
        assert r["nominal"] == 3000

    def test_constantes_con_inflacion_completa(self):
        datos = {"jun-26": 1000, "jul-26": 1000}
        infl = {"jul-26": 2.0}  # jun-26 -> jul-26 sube 2%
        r = agregar_anual(datos, infl, {}, "jul-26")
        # jun-26: 1000*1.02=1020; jul-26 (mismo que base): 1000*1.0=1000
        assert round(r["constantes"], 2) == 2020.0
        assert r["constantes_faltan"] == []

    def test_constantes_none_si_falta_un_mes(self):
        datos = {"may-26": 1000, "jun-26": 1000, "jul-26": 1000}
        infl = {"jul-26": 2.0}  # falta jun-26 -> no se puede llegar de may-26 a jul-26
        r = agregar_anual(datos, infl, {}, "jul-26")
        assert r["constantes"] is None
        assert "may-26" in r["constantes_faltan"]

    def test_usd_con_dolar_completo(self):
        datos = {"jun-26": 150000, "jul-26": 151000}
        dolar = {"jun-26": 1500, "jul-26": 1510}
        r = agregar_anual(datos, {}, dolar, "jul-26")
        assert round(r["usd"], 2) == round(150000 / 1500 + 151000 / 1510, 2)
        assert r["usd_faltan"] == []

    def test_usd_none_si_falta_un_mes(self):
        datos = {"jun-26": 150000, "jul-26": 151000}
        dolar = {"jul-26": 1510}  # falta jun-26
        r = agregar_anual(datos, {}, dolar, "jul-26")
        assert r["usd"] is None
        assert r["usd_faltan"] == ["jun-26"]

    def test_diccionario_vacio_no_rompe(self):
        r = agregar_anual({}, {}, {}, "jul-26")
        assert r["nominal"] == 0
        assert r["constantes"] == 0.0
        assert r["usd"] == 0.0
