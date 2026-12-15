"""Smoke test de SOLO LECTURA (GET) de la webapp contra los Sheets REALES
de cada usuario en USUARIOS_WEBAPP -- mismo patrón manual usado ago-13/14
para encontrar 3 bugs reales que ningún test unitario detectaba (guarda
de estructura fija, NameError universal, formato de fecha faltante --
ver Skills/fincheck-arquitectura/SKILL.md). Con dos usuarias reales y
activas, la estructura de cada Sheet diverge con cada feature nueva --
correr esto después de cualquier cambio que toque endpoints GET, antes
de asumir "andaba en los tests unitarios, listo".

Usa TestClient con require_auth overrideado (nunca hace un login real) y
servicios() SIN overridear, así que pega contra el Sheet real de cada
usuario vía la misma resolución que usa producción -- exactamente igual
que /api/health de la webapp deployada, pero corriendo local contra
datos reales. Dedupea por spreadsheet_id (algunos emails de prueba
apuntan al mismo Sheet que otro usuario real).

SOLO LECTURA -- nunca agregar un endpoint POST/PATCH/DELETE acá sin
pensarlo dos veces, escribiría en un Sheet real cada vez que se corre
este script.

Uso: py -m scripts.smoke_test_webapp
"""
import sys

from fastapi.testclient import TestClient

import config
import webapp.backend.main as wm
from webapp.backend.auth import require_auth

MES_EJEMPLO = "ago-26"

ENDPOINTS = [
    "/api/categorias",
    "/api/resumen",
    "/api/dashboard/categorias",
    "/api/cuotas",
    "/api/para-hoy",
    "/api/cargas/sueldo",
    f"/api/gastos?mes={MES_EJEMPLO}",
    f"/api/gastos-tc?mes={MES_EJEMPLO}",
    f"/api/estado?mes={MES_EJEMPLO}",
    "/api/pagos/mes-activo",
    "/api/proyectado",
    "/api/mp/estado",
    "/api/gmail/estado",
    "/api/conexiones/estado",
    "/api/movimientos-pendientes",
    "/api/deshacer",
    "/api/diccionario",
    "/api/proyeccion",
]


def _usuarios_unicos() -> list[tuple[str, str]]:
    """[(email, spreadsheet_id), ...], un solo email por spreadsheet_id
    (algún email de prueba apunta al mismo Sheet que otro real)."""
    vistos = set()
    salida = []
    for email, cfg in config.USUARIOS_WEBAPP.items():
        sid = cfg.get("spreadsheet_id")
        if not sid or sid in vistos:
            continue
        vistos.add(sid)
        salida.append((email, sid))
    return salida


def main() -> int:
    usuarios = _usuarios_unicos()
    if not usuarios:
        print("USUARIOS_WEBAPP está vacío -- nada que probar.")
        return 0

    client = TestClient(wm.app, raise_server_exceptions=False)
    huboFallas = False

    for email, sid in usuarios:
        print(f"\n=== {email} ({sid}) ===")
        wm.app.dependency_overrides[require_auth] = lambda email=email: email
        for path in ENDPOINTS:
            try:
                r = client.get(path)
            except Exception as e:
                print(f"  EXC   {path}\n        {type(e).__name__}: {e}")
                huboFallas = True
                continue
            if r.status_code >= 500:
                print(f"  {r.status_code}   {path}\n        {r.text[:300]}")
                huboFallas = True
            else:
                print(f"  {r.status_code}   {path}")

    wm.app.dependency_overrides.pop(require_auth, None)
    print("\n" + ("HAY FALLAS (5xx/excepciones) -- revisar arriba." if huboFallas else "TODO OK -- sin 500 ni excepciones."))
    return 1 if huboFallas else 0


if __name__ == "__main__":
    sys.exit(main())
