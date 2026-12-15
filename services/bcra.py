# services/bcra.py
"""Dólar (oficial + blue + MEP, vía DolarAPI) e inflación mensual (BCRA,
idVariable=27) — APIs públicas argentinas, sin costo, sin API key.

Dólar MEP: DolarAPI lo expone como "bolsa" (Dólar Bolsa = Dólar MEP, mismo
concepto, nombre distinto). Verificado en vivo (jul-26).

Verificado en vivo (jul-26): DolarAPI responde OK con el schema esperado.
La API del BCRA para "monetarias" pasó por varias versiones deprecadas
(v1/v2.0/v3.0 devuelven HTTP 410 "Método...ha sido deprecado") — la vigente
hoy es v4.0, con un endpoint y una forma de respuesta distintos a los de
antes (ver BCRA_API_BASE y _sync_inflacion_mensual). Si esto vuelve a fallar
con 410 en el futuro, correr a mano contra
https://api.bcra.gob.ar/estadisticas/v4.0/monetarias/27 (con desde/hasta
como query params) y ajustar la versión de nuevo.
"""

import asyncio
import logging

import requests

logger = logging.getLogger(__name__)

DOLAR_API_BASE = "https://dolarapi.com/v1/dolares"
BCRA_API_BASE = "https://api.bcra.gob.ar/estadisticas/v4.0/monetarias"
BCRA_ID_INFLACION_MENSUAL = 27  # confirmado por terceros, no por doc oficial del BCRA


class BCRAService:
    """Todo sync (requests) — se llama vía asyncio.to_thread desde el scheduler."""

    def _sync_dolar(self, tipo: str) -> float:
        """tipo: 'oficial', 'blue' o 'bolsa' (dólar MEP — DolarAPI lo expone
        bajo el nombre 'bolsa', son el mismo dólar). Devuelve el valor de
        VENTA (el que la gente suele mirar como 'el dólar está a $X')."""
        r = requests.get(f"{DOLAR_API_BASE}/{tipo}", timeout=10)
        r.raise_for_status()
        return float(r.json()["venta"])

    def _sync_inflacion_mensual(self, desde: str, hasta: str) -> list:
        """desde/hasta en 'YYYY-MM-DD'. Devuelve [(fecha_iso, valor_pct), ...].
        El BCRA a veces exige un User-Agent 'de navegador' o rechaza la
        request; si esto falla con 403, ese es el motivo más probable.

        v4.0 filtra por query params (no por path) y anida los datos bajo
        results[].detalle[] (antes 'results' era la lista de {fecha,valor}
        directamente) — ver docstring del módulo."""
        url = f"{BCRA_API_BASE}/{BCRA_ID_INFLACION_MENSUAL}"
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
        r = requests.get(url, headers=headers, params={"desde": desde, "hasta": hasta}, timeout=15)
        r.raise_for_status()
        data = r.json()
        out = []
        for resultado in data.get("results", []):
            for fila in resultado.get("detalle", []):
                fecha = fila.get("fecha")
                valor = fila.get("valor")
                if fecha is not None and valor is not None:
                    out.append((fecha, float(valor)))
        return out

    async def dolar_oficial(self) -> float:
        return await asyncio.to_thread(self._sync_dolar, "oficial")

    async def dolar_blue(self) -> float:
        return await asyncio.to_thread(self._sync_dolar, "blue")

    async def dolar_mep(self) -> float:
        return await asyncio.to_thread(self._sync_dolar, "bolsa")

    async def inflacion_mensual(self, desde: str, hasta: str) -> list:
        return await asyncio.to_thread(self._sync_inflacion_mensual, desde, hasta)
