"""
tests/test_sheets_lock_import_pdf.py — SheetsService._lock_import_pdf.

Bug real (24-ago-26): un resumen real con 47 consumos terminó con varios
Nro Op duplicados 4-8 veces en GASTOS TC -- dos requests de /api/pdf/
resumen corrieron superpuestas (Martin reintentó/recargó antes de que la
primera terminara) y cada una, en algún punto de la carrera, escribió su
propia copia. Un lock más fino por id_mov debería alcanzar en teoría,
pero la corrupción real ocurrió igual -- este lock
GRUESO (una sola importación de PDF a la vez por spreadsheet) es la red
de seguridad simple: mientras esté tomado, cualquier otra importación
tiene que esperar a que la primera termine del todo antes de arrancar,
sin importar la causa exacta de la superposición.

Correr: pytest tests/ -v
"""
import asyncio

from services.sheets import SheetsService


class TestLockImportPdf:
    def test_dos_importaciones_concurrentes_se_serializan(self):
        svc = SheetsService("id-fake")
        orden = []

        async def importacion(nombre, duracion):
            async with svc._lock_import_pdf:
                orden.append(f"{nombre}-empieza")
                await asyncio.sleep(duracion)
                orden.append(f"{nombre}-termina")

        async def correr():
            # "primera" arranca antes y tarda más -- "segunda" no debe
            # poder arrancar hasta que "primera" termine del todo, aunque
            # las dos corran como tareas concurrentes (gather).
            await asyncio.gather(
                importacion("primera", 0.05),
                importacion("segunda", 0.01),
            )

        asyncio.run(correr())

        assert orden == ["primera-empieza", "primera-termina", "segunda-empieza", "segunda-termina"]

    def test_una_importacion_no_bloquea_a_otro_spreadsheet(self):
        """Cada spreadsheet tiene su propia instancia de SheetsService (ver
        webapp/backend/servicios.py::_cache_servicios) -- el lock es por
        INSTANCIA, no global al proceso, así que dos usuarios distintos no
        se bloquean entre sí."""
        svc_a = SheetsService("id-fake-a")
        svc_b = SheetsService("id-fake-b")
        orden = []

        async def importacion(svc, nombre, duracion):
            async with svc._lock_import_pdf:
                orden.append(f"{nombre}-empieza")
                await asyncio.sleep(duracion)
                orden.append(f"{nombre}-termina")

        async def correr():
            await asyncio.gather(
                importacion(svc_a, "A", 0.05),
                importacion(svc_b, "B", 0.01),
            )

        asyncio.run(correr())

        # B (spreadsheet distinto) termina ANTES que A -- no esperó a que
        # A soltara su propio lock.
        assert orden.index("B-termina") < orden.index("A-termina")
