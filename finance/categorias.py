"""Catálogo de categorías compartido por el bot y la webapp.

Corte Sheets -> Postgres (H1, auditoría 7-sep-26): antes sumaba
CATEGORIAS_BASE (finance/constants.py) + sheets_service.leer_categorias_
propias(), con dedup por norm() (case+tilde insensitive) hecho acá mismo en
Python. Eso podía divergir de lo que veía la webapp (que ya validaba contra
Postgres vía PersonalDataStore.listar_categorias) -- una categoría propia
creada solo de un lado se aceptaba en un flujo y se rechazaba en el otro
para el mismo gasto. fincheck.categories (user_id IS NULL) ya tiene las 18
categorías base sembradas por la migración de fundación (confirmado
7-sep-26), así que Postgres solo alcanza sin necesidad de mergear con
CATEGORIAS_BASE acá.

Nota de alcance: el orden/dedup en Postgres es case-insensitive (lower())
pero no saca tildes -- a diferencia del norm() viejo. "Mascotas"/"mascotas"
siguen tratándose como la misma (constraint real en la DB, ver migración
0049); "Máscotas" con tilde distinta hoy cuenta como otra categoría. No se
resolvió con unaccent() en un índice porque esa función no es IMMUTABLE en
Postgres (no se puede usar directo en un índice) -- si esto genera un caso
real, se resuelve con una función IMMUTABLE propia o una columna
normalizada generada, no antes de que haga falta."""
from services.personal_data_db import PersonalDataStore
from config import DATABASE_URL


def _user_id_de(sheets_service) -> str:
    user_id = getattr(sheets_service, "_detected_movements_user_id", None)
    if not user_id:
        raise RuntimeError("sheets_service sin detected_movements_user_id -- no puedo resolver categorías.")
    return user_id


async def categorias_de(sheets_service) -> list[str]:
    """Catálogo completo (base + propias) del usuario de `sheets_service`,
    ya ordenado -- misma fuente y mismo criterio que usa la webapp para
    validar el POST de un gasto."""
    store = PersonalDataStore(DATABASE_URL)
    try:
        return await store.listar_categorias(_user_id_de(sheets_service))
    finally:
        await store.close()
