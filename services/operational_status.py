"""Estado operativo seguro y conciliaciones de solo lectura."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable

from services.detected_movements_db import DetectedMovementsStore

# Mismo patrón que services/gmail_watcher.py::CIERRE_DB_TIMEOUT_SECONDS: un
# chequeo lento (lock de Postgres, bucket de GCS con muchos jobs) no debe
# colgar el endpoint de diagnóstico entero -- se degrada ese componente sin
# afectar a los demás (asyncio.gather ya los corre independientes).
MOVIMIENTOS_TIMEOUT_SECONDS = 3.0
MOVIMIENTOS_CLOSE_TIMEOUT_SECONDS = 1.0
IMPORTACIONES_TIMEOUT_SECONDS = 5.0


def _fecha(valor: Any) -> datetime | None:
    if not valor:
        return None
    try:
        fecha = datetime.fromisoformat(str(valor).replace("Z", "+00:00"))
        return fecha if fecha.tzinfo else fecha.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


async def construir_estado_operativo(
    *, database_url: str, user_id: str,
    leer_conexiones: Callable[[], Awaitable[dict[str, bool]]],
    listar_tarjetas_pendientes: Callable[[], Awaitable[list[dict]]],
    pdf_jobs: Any = None,
) -> dict[str, Any]:
    """Ejecuta controles independientes; una caída no oculta los demás."""
    async def movimientos():
        store = DetectedMovementsStore(database_url)
        try:
            return await asyncio.wait_for(
                store.resumen_operativo(user_id), timeout=MOVIMIENTOS_TIMEOUT_SECONDS)
        finally:
            await asyncio.wait_for(
                store.close(), timeout=MOVIMIENTOS_CLOSE_TIMEOUT_SECONDS)

    async def importaciones():
        if pdf_jobs is None:
            return None
        return await asyncio.wait_for(
            pdf_jobs.listar(user_id=user_id), timeout=IMPORTACIONES_TIMEOUT_SECONDS)

    resultados = await asyncio.gather(
        movimientos(), leer_conexiones(), listar_tarjetas_pendientes(), importaciones(),
        return_exceptions=True,
    )
    movs, conexiones, tarjetas, jobs = resultados
    componentes = []
    conciliaciones = []

    if isinstance(movs, Exception):
        componentes.append({"key": "database", "label": "Base de datos", "status": "error",
                            "detail": "No se pudo verificar."})
        conciliaciones.extend([
            {"key": "ledger", "label": "Enlaces al ledger", "status": "unknown", "count": None,
             "detail": "No se pudo conciliar."},
            {"key": "movements", "label": "Movimientos para revisar", "status": "unknown", "count": None,
             "detail": "No se pudo verificar."},
        ])
    else:
        componentes.append({"key": "database", "label": "Base de datos", "status": "ok",
                            "detail": "Disponible"})
        sin_ledger = movs["sin_ledger"]
        antiguos = movs["pendientes_antiguos"]
        conciliaciones.extend([
            {"key": "ledger", "label": "Enlaces al ledger",
             "status": "ok" if sin_ledger == 0 else "attention", "count": sin_ledger,
             "detail": "Sin inconsistencias" if sin_ledger == 0 else "Cargas esperando reconciliación"},
            {"key": "movements", "label": "Movimientos para revisar",
             "status": "ok" if antiguos == 0 else "attention", "count": movs["pendientes"],
             "detail": "Sin pendientes antiguos" if antiguos == 0 else f"{antiguos} llevan más de 48 horas"},
        ])

    if isinstance(conexiones, Exception):
        componentes.append({"key": "connections", "label": "Conectores", "status": "error",
                            "detail": "No se pudieron verificar."})
    else:
        for nombre, etiqueta in (("gmail", "Gmail"), ("mp", "Mercado Pago")):
            valor = conexiones.get(nombre)
            if isinstance(valor, dict):
                oauth_status = valor.get("status", "unknown")
                estado_publico = "ok" if oauth_status == "ok" else (
                    "attention" if oauth_status in {"missing", "invalid"} else "error")
                detalle = valor.get("detail") or "No se pudo verificar"
            else:  # compatibilidad con lectores booleanos existentes
                estado_publico = "ok" if valor else "attention"
                detalle = "Credencial guardada" if valor else "Necesita conexión"
            componentes.append({"key": f"connection_{nombre}", "label": etiqueta,
                                "status": estado_publico, "detail": detalle})

    if isinstance(tarjetas, Exception):
        conciliaciones.append({"key": "cards", "label": "Tarjetas sin identificar", "status": "unknown",
                               "count": None, "detail": "No se pudo verificar."})
    else:
        cantidad = len(tarjetas)
        conciliaciones.append({"key": "cards", "label": "Tarjetas sin identificar",
                               "status": "ok" if cantidad == 0 else "attention", "count": cantidad,
                               "detail": "Todas identificadas" if cantidad == 0 else "Requieren asignación"})

    if isinstance(jobs, Exception):
        componentes.append({"key": "pdf_queue", "label": "Procesamiento de resúmenes", "status": "error",
                            "detail": "No se pudo verificar."})
        conciliaciones.append({"key": "pdf_jobs", "label": "Importaciones con problemas", "status": "unknown",
                               "count": None, "detail": "No se pudo verificar."})
    elif jobs is None:
        componentes.append({"key": "pdf_queue", "label": "Procesamiento de resúmenes", "status": "attention",
                            "detail": "Modo directo"})
        conciliaciones.append({"key": "pdf_jobs", "label": "Importaciones con problemas", "status": "ok",
                               "count": 0, "detail": "Cola no configurada"})
    else:
        ahora = datetime.now(timezone.utc)
        fallidos = sum(1 for job in jobs if job.get("status") == "failed")
        atascados = sum(
            1 for job in jobs
            if job.get("status") in {"queued", "processing"}
            and (actualizado := _fecha(job.get("updated_at"))) is not None
            and actualizado < ahora - (timedelta(minutes=20) if job.get("status") == "processing"
                                       else timedelta(minutes=5))
        )
        problemas = fallidos + atascados
        componentes.append({"key": "pdf_queue", "label": "Procesamiento de resúmenes", "status": "ok",
                            "detail": "Disponible"})
        conciliaciones.append({"key": "pdf_jobs", "label": "Importaciones con problemas",
                               "status": "ok" if problemas == 0 else "attention", "count": problemas,
                               "detail": "Sin fallos ni demoras" if problemas == 0
                               else f"{fallidos} fallidas, {atascados} demoradas"})

    estados = [item["status"] for item in componentes + conciliaciones]
    estado = "degraded" if "error" in estados or "unknown" in estados else (
        "attention" if "attention" in estados else "ok")
    return {
        "status": estado,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "components": componentes,
        "reconciliations": conciliaciones,
    }
