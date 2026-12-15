# webapp/backend/diccionario.py
"""Rutas de /api/diccionario -- primer dominio extraído de main.py (H4,
auditoría 7-sep-26: main.py tenía 87 rutas en un solo archivo de 3097
líneas). Diccionario se extrajo primero por ser el más autocontenido: no
toca los singletons globales de main.py (scheduler, telegram application,
locks de PDF) ni depende del orden de registro frente al catch-all del SPA
(éste sigue siendo el último `@app.get` de main.py; cualquier router
incluido antes de esa línea sigue matcheando primero, sin importar en qué
orden se registren entre sí)."""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException

from config import DATABASE_URL
from services.personal_data_mirror import (
    agregar_palabra_diccionario, actualizar_categoria_diccionario,
    borrar_palabra_diccionario, restaurar_palabra_diccionario,
)
from webapp.backend.auth import require_auth
from webapp.backend.schemas import PalabraCategoria, PalabraDiccionario, PalabraNueva
from webapp.backend.servicios import (
    actor_email_personal, listar_categorias_postgres, user_id_postgres,
)

router = APIRouter()


@router.get("/api/diccionario", response_model=list[PalabraDiccionario])
async def listar_diccionario(_auth: Optional[str] = Depends(require_auth)):
    from services.personal_data_db import PersonalDataStore

    user_id = user_id_postgres(_auth)
    store = PersonalDataStore(DATABASE_URL)
    try:
        filas = await store.listar_reglas_categoria(user_id)
    finally:
        await store.close()
    return [
        PalabraDiccionario(
            palabra=str(fila["pattern"]),
            categoria=str(fila["category"]),
            fecha_agregada=(fila["created_at"].strftime("%d/%m/%Y")
                            if fila.get("created_at") else None),
            veces_usada=int(fila.get("times_used") or 0),
        )
        for fila in filas
    ]


@router.post("/api/diccionario")
async def agregar_palabra(p: PalabraNueva,
                           _auth: Optional[str] = Depends(require_auth)):
    """Onboarding Fase 1, lote 2, tajada B2 (9-sep-26): ya no depende de
    Depends(servicios)/USUARIOS_WEBAPP -- agregar_palabra_diccionario ya
    era 100% Postgres (fincheck.merchant_category_rules), el espejo a
    Sheets se retiró el 8-sep-26 (A8, desligar Sheets)."""
    categorias_validas = await listar_categorias_postgres(_auth)
    if p.categoria not in categorias_validas:
        from services.personal_data_db import PersonalDataStore

        store = PersonalDataStore(DATABASE_URL)
        try:
            archivada = await store.categoria_archivada(user_id_postgres(_auth), p.categoria)
        finally:
            await store.close()
        if archivada:
            # Mismo contrato que /api/gastos (error="categoria_archivada"):
            # hallazgo real, auditoría UX 16-oct-26 -- antes este caso caía
            # en el 422 genérico de abajo, que le mostraba al usuario el
            # listado completo de categorías válidas en vez de explicar que
            # la suya está archivada.
            raise HTTPException(
                status_code=422,
                detail={
                    "error": "categoria_archivada",
                    "categoria": p.categoria,
                    "mensaje": f"La categoría '{p.categoria}' está archivada. Creala de nuevo en Ajustes (mismo nombre) para reactivarla.",
                },
            )
        raise HTTPException(status_code=422, detail=f"Categoría '{p.categoria}' no reconocida. Válidas: {categorias_validas}")
    # Una palabra activa en OTRA categoría no se reasigna en silencio
    # (síntesis de auditorías 3-nov-26: el upsert la movía sin avisar). Mover
    # una palabra es explícito vía PATCH. Solo este endpoint: el aprendizaje
    # al aceptar un gasto (agregar_palabra_diccionario) sí reasigna a propósito.
    from services.personal_data_db import PersonalDataStore

    palabra = p.palabra.strip().lower()
    store = PersonalDataStore(DATABASE_URL)
    try:
        reglas = await store.listar_reglas_categoria(user_id_postgres(_auth))
    finally:
        await store.close()
    actual = next((str(r["category"]) for r in reglas if str(r["pattern"]) == palabra), None)
    if actual and actual != p.categoria:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "palabra_en_otra_categoria",
                "palabra": palabra,
                "categoria_actual": actual,
                "mensaje": f"'{palabra}' ya está en {actual}.",
            },
        )
    await agregar_palabra_diccionario(p.palabra, p.categoria, actor_email_personal(_auth))
    return {"ok": True, "palabra": p.palabra.strip().lower(), "categoria": p.categoria}


@router.patch("/api/diccionario/{palabra}")
async def modificar_palabra(palabra: str, cambio: PalabraCategoria,
                             _auth: Optional[str] = Depends(require_auth)):
    categorias_validas = await listar_categorias_postgres(_auth)
    if cambio.categoria not in categorias_validas:
        raise HTTPException(status_code=422, detail=f"Categoría '{cambio.categoria}' no reconocida. Válidas: {categorias_validas}")
    ok = await actualizar_categoria_diccionario(palabra, cambio.categoria, actor_email_personal(_auth))
    if not ok:
        raise HTTPException(status_code=404, detail=f"'{palabra}' no está en el diccionario.")
    return {"ok": True, "palabra": palabra, "categoria": cambio.categoria}


@router.delete("/api/diccionario/{palabra}")
async def eliminar_palabra(palabra: str,
                            _auth: Optional[str] = Depends(require_auth)):
    """Manda a Papelera, no borra la fila (ver services/personal_data_mirror.py::
    borrar_palabra_diccionario). Recuperable con POST .../restaurar."""
    ok = await borrar_palabra_diccionario(palabra, actor_email_personal(_auth))
    if not ok:
        raise HTTPException(status_code=404, detail=f"'{palabra}' no está en el diccionario (o ya estaba en Papelera).")
    return {"ok": True, "palabra": palabra}


@router.post("/api/diccionario/{palabra}/restaurar")
async def restaurar_palabra(palabra: str,
                             _auth: Optional[str] = Depends(require_auth)):
    ok = await restaurar_palabra_diccionario(palabra, actor_email_personal(_auth))
    if not ok:
        raise HTTPException(status_code=404, detail=f"'{palabra}' no está en Papelera.")
    return {"ok": True, "palabra": palabra}
