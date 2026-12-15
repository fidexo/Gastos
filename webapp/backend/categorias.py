"""CRUD del catálogo de categorías personales, íntegramente en Postgres."""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException

from config import DATABASE_URL
from services.personal_data_db import CategoriaBaseError, CategoriaDuplicadaError
from services.personal_data_mirror import (
    archivar_categoria_propia,
    crear_categoria_propia,
    renombrar_categoria_propia,
)
from services.shared_ledger_db import resolver_actor_user_id
from webapp.backend.auth import require_auth
from webapp.backend.schemas import CategoriaEdicion, CategoriaNueva

router = APIRouter()


def _user_id(actor_email: Optional[str]) -> str:
    if not DATABASE_URL:
        raise HTTPException(status_code=503, detail="DATABASE_URL no configurado.")
    try:
        return resolver_actor_user_id(actor_email)
    except ValueError as exc:
        raise HTTPException(
            status_code=403,
            detail="Este usuario no tiene categorías en Postgres todavía.",
        ) from exc


@router.post("/api/categorias")
async def crear_categoria(
    body: CategoriaNueva, _auth: Optional[str] = Depends(require_auth),
):
    _user_id(_auth)
    try:
        await crear_categoria_propia(body.categoria, _auth)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"ok": True, "categoria": body.categoria.strip()}


@router.patch("/api/categorias/{categoria}")
async def renombrar_categoria(
    categoria: str, body: CategoriaEdicion,
    _auth: Optional[str] = Depends(require_auth),
):
    _user_id(_auth)
    try:
        encontrado = await renombrar_categoria_propia(categoria, body.categoria, _auth)
    except CategoriaBaseError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except CategoriaDuplicadaError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not encontrado:
        raise HTTPException(status_code=404, detail="Categoría propia activa no encontrada.")
    return {"ok": True, "categoria": body.categoria.strip()}


@router.delete("/api/categorias/{categoria}")
async def archivar_categoria(
    categoria: str, _auth: Optional[str] = Depends(require_auth),
):
    _user_id(_auth)
    try:
        encontrado = await archivar_categoria_propia(categoria, _auth)
    except CategoriaBaseError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not encontrado:
        raise HTTPException(status_code=404, detail="Categoría propia activa no encontrada.")
    return {"ok": True}
