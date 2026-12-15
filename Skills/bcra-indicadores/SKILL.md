---
name: bcra-indicadores
description: Dólar oficial/blue/MEP (DolarAPI) e inflación mensual (BCRA) guardados automáticamente en fincheck.economic_indicators, una vez por mes. Cubre services/bcra.py (BCRAService) y el job diario sync_bcra_job en services/scheduler.py. Usar cuando el usuario hable de BCRA, dólar oficial, dólar blue, dólar MEP, inflación mensual, DolarAPI, idVariable, economic_indicators, o algo relacionado con esos indicadores en RESUMEN se vea mal o falte.
---

# BCRA — dólar e inflación en Postgres

Julio 2026. Dos APIs públicas argentinas, **sin costo, sin API key** (no son Anthropic, no gastan tokens):
- **Dólar oficial + blue + MEP**: `dolarapi.com/v1/dolares/{oficial|blue|bolsa}` (MEP = `bolsa`) → usa el campo `venta` ("el dólar está a $X" = valor de venta, no compra).
- **Inflación mensual**: API monetaria v4.0 del BCRA (ver `services/bcra.py`, query params), variable 27.

## ⚠️ Sin verificar contra la API real en producción

`idVariable=27` para "inflación mensual" está confirmado por código de terceros publicado (no por documentación oficial del BCRA, que no expone la lista de IDs en texto plano fácil de citar). El schema de DolarAPI sí está confirmado por su doc oficial. Si `sync_bcra_job` nunca escribe nada en la indicador `inflacion_mensual`, **este `idVariable` es lo primero a chequear** — puede que haya cambiado, o que la API pida un header distinto (a veces el BCRA rechaza requests sin `User-Agent` de navegador, ya contemplado en el código, pero puede necesitar más).

## Cómo se completa (diseño: referencia, no cotización en vivo)

`SchedulerService.sync_bcra_job` corre **una vez por día**: en producción lo dispara `.github/workflows/cron-bcra.yml` (GitHub Actions del repo `tu-usuario/tu-repo`, no Cloud Scheduler -- corrección 13-oct-26, hallazgo de auditoría) vía `POST /api/cron/bcra` (`webapp/backend/cron.py`, `X-Cron-Secret`), diario 08:00 AR; el cron 08:00 de `SchedulerService.start()` solo aplica al camino APScheduler local, que hoy no se invoca (ver skill `scheduler-cierres`):
1. **Dólar** (oficial + blue + MEP): trae la cotización de HOY y la guarda para el mes actual **solo si ese (indicador, período) no existe**. Como nunca pisa un valor ya cargado, el resultado es "la cotización del primer día del mes en que corrió el job" — no un promedio, no se actualiza el resto del mes. Es a propósito: es una referencia de "cómo estaba el dólar este mes", no una cotización en vivo.
2. **Inflación mensual**: revisa los últimos ~4 meses y completa cualquier período faltante si el BCRA ya publicó ese dato (INDEC suele publicar con ~2 semanas de atraso del mes siguiente, por eso la ventana de 4 meses hacia atrás en vez de solo el mes actual).

Ninguno pisa un valor ya guardado (`ON CONFLICT DO NOTHING` sobre `(indicator, period)`) — es idempotente, correr el job de más no hace daño ni gasta cuota.

## Dónde vive cada pieza

- `services/bcra.py::BCRAService` — el cliente HTTP (`requests`, sync, se llama vía `asyncio.to_thread`). `dolar_oficial()`, `dolar_blue()`, `inflacion_mensual(desde, hasta)`.
- `services/bcra.py` también expone `dolar_mep()` (DolarAPI `/bolsa`).
- `services/scheduler.py::_reflejar_indicador_bcra(indicator, mes_anio, valor)` — inserta en `fincheck.economic_indicators` (`dolar_oficial`, `dolar_blue`, `dolar_mep`, `inflacion_mensual`); devuelve si insertó algo. Persistencia primaria: `SheetsService.actualizar_indicador_bcra` se retiró del job productivo.
- `services/resumen_db.py::ResumenStore` — lee esos 4 indicadores desde `fincheck.economic_indicators`. Backfill histórico: `scripts/backfill_indicadores_bcra.py`.
- `services/scheduler.py::sync_bcra_job` — consulta las series, guarda con `_reflejar_indicador_bcra` y arma el mensaje de Telegram con lo que se guardó ese día (si no hay nada nuevo, no manda mensaje — no hay spam diario de "no pasó nada").
- **Aviso de conexión rota (jul-26):** cada una de las 4 sub-consultas (dólar oficial/blue/mep, inflación) tiene su propio try/except que solo hacía `logger.warning` — **el job venía fallando en silencio hace quién sabe cuánto tiempo, sin que Martin se enterara** (ver el incidente real documentado en `tests/test_bcra.py`, que fue justo por esto: la inflación mensual dejó de escribirse cuando el endpoint del BCRA cambió de versión). Ahora, si al menos una de las 4 falla, `sync_bcra_job` llama a `avisar_estado_conexion(bot, self._estado_conexiones, "DolarAPI / BCRA", ok=not hubo_error, ...)` (`services/alertas_conexion.py`, ver skill `scheduler-cierres`) al final del job — avisa por Telegram una sola vez hasta que las 4 vuelvan a andar. Los `logger.warning` individuales se mantienen (siguen siendo útiles para saber CUÁL de las 4 falló), el aviso agregado es a nivel job completo, no por sub-consulta (evita que un fallo aislado dispare aviso-de-corte + aviso-de-recuperación en la misma corrida si las otras 3 sí andan).
- `webapp/backend/servicios.py` — `BCRAService()` se instancia sin argumentos (no necesita credenciales) y se pasa a `SchedulerService(..., bcra_service=BCRAService())` (`_cron_scheduler`); `main.py` ya no construye `SchedulerService`.

## Gotcha: no confundir con PROYECCIÓN

Estos indicadores alimentan el **RESUMEN** (Postgres), no la PROYECCIÓN — son datos de referencia histórica/contextual (cuánto estaba el dólar, cuánta fue la inflación), no una proyección de gastos futuros. No tienen relación con el motor de PROYECCIÓN (ver skill `proyeccion-adelanto`).
