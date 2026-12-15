from datetime import date, datetime

from services.resumen_semanal import calcular_resumen_semanal


def test_calcular_resumen_semanal_compara_ventanas_y_limita_top_tres():
    hoy = date(2026, 9, 6)
    filas = [
        {"created_at": datetime(2026, 9, 5), "amount": 50, "categoria": "Comida"},
        {"created_at": datetime(2026, 9, 4), "amount": 40, "categoria": "Transporte"},
        {"created_at": datetime(2026, 9, 3), "amount": 30, "categoria": "Salud"},
        {"created_at": datetime(2026, 9, 2), "amount": 20, "categoria": "Otros"},
        {"created_at": datetime(2026, 8, 28), "amount": 100, "categoria": "Comida"},
    ]

    resultado = calcular_resumen_semanal(filas, hoy)

    assert resultado["total_ultimos_7_dias"] == 140
    assert resultado["total_7_dias_anteriores"] == 100
    assert resultado["diferencia_monto"] == 40
    assert resultado["variacion_porcentual"] == 40
    assert [item["categoria"] for item in resultado["top_categorias"]] == ["Comida", "Transporte", "Salud"]
