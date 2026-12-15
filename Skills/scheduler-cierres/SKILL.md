---
name: scheduler-cierres
description: Jobs programados reales de Fincheck (SchedulerService en services/scheduler.py + rutas /api/cron/* de webapp/backend/cron.py disparadas por Cloud Scheduler) -- watchers MP/Gmail de usuarios secundarios, avisos Telegram de movimientos, BCRA, materialización de recurrencias, y cómo se resuelven vencimientos/cierres de tarjeta (on-demand, sin job). Usar cuando el usuario hable de cron, Cloud Scheduler, X-Cron-Secret, horarios de jobs, sync_mp_secundarios_job, sync_gmail_secundarios_job, sync_bcra_job, materializar_recurrencias_job, avisos de conexión rota, o quiera agregar/modificar un job.
---

# Scheduler y cron — jobs reales

Verificado contra el código el 2-oct-26. **Los jobs `check_vencimientos`, `check_cierres`, `sync_diccionario_bot`, `resumen_semanal` (como job) y `sync_splitwise_job` NO existen** (sacados en el commit `3e97137` "sacar jobs solo-notificacion y llevar resumen semanal a la app" y en el corte "bot solo informativo", 25-ago-26; `GmailBNAWatcher` también se borró, ver `services/gmail_watcher.py` docstring). No buscarlos ni documentarlos como vigentes.

## Cómo corre cada cosa en producción

`services/scheduler.py::SchedulerService` se instancia una sola vez en `webapp/backend/servicios.py` (`_cron_scheduler`, con `movimientos_notifier`, `bcra_service` y `claude_service`; **sin** `mp_watcher`). **No se llama a `_cron_scheduler.start()`**: en producción NO corre APScheduler dentro de Cloud Run. Los métodos `sync_*` se invocan directo desde rutas HTTP protegidas por `X-Cron-Secret == CRON_SECRET` (`webapp/backend/cron.py`, sin `require_auth`) que dispara Cloud Scheduler (zona `America/Argentina/Buenos_Aires`).

| Ruta (POST) | Método que ejecuta | Cadencia | Qué hace |
|---|---|---|---|
| `/api/cron/mp-secundarios` | `sync_mp_secundarios_job(None)` + `movimientos_notifier.chequear_nuevos` | `*/5 * * * *` (job `fincheck-mp-secundarios`, comando en el docstring de `cron.py`) | Detecta pagos de MP de la cuenta de Martin (`MP_ACCESS_TOKEN`) y de cada owner con OAuth activo, los deja PENDIENTE en `fincheck.detected_movements`; luego avisa por Telegram los pendientes con `avisar_telegram`. Ver skill `mp-watcher` |
| `/api/cron/gmail-secundarios` | `sync_gmail_secundarios_job(None)` + `movimientos_notifier.chequear_nuevos` | `*/5 * * * *` (job `fincheck-gmail-secundarios`) | Igual para mails BNA/Santander vía Gmail OAuth. Ver skill `bna-gmail-watcher` |
| `/api/cron/bcra` | `sync_bcra_job(bot)` | GitHub Actions, `.github/workflows/cron-bcra.yml` — diario 08:00 AR (`cron: "0 11 * * *"`) | Dólar oficial/blue/MEP + inflación en `fincheck.economic_indicators` (idempotente). Ver skill `bcra-indicadores` |
| `/api/cron/materializar-recurrencias` | `materializar_recurrencias_job()` | GitHub Actions, `.github/workflows/cron-materializar-recurrencias.yml` — diario 03:30 AR (`cron: "30 6 * * *"`) | Asegura la próxima ocurrencia mensual del ledger (idempotente, silencioso). Ver skill `ledger-recurrencias` |

Corrección (13-oct-26, hallazgo de auditoría): la fila de arriba decía "Definida en Cloud Scheduler, no en el repo" para bcra/materializar -- era un error, están VERSIONADAS en GitHub Actions (disparan el endpoint con `X-Cron-Secret`, mismo mecanismo que mp/gmail). Solo mp-secundarios/gmail-secundarios usan Cloud Scheduler de verdad (comandos `gcloud scheduler` en el docstring de `webapp/backend/cron.py`). Cloud Run solo aloja los endpoints `/api/cron/*`; no determina quién los dispara -- confundir esto hace buscar el disparador equivocado (Cloud Scheduler en vez del workflow de GitHub) si bcra/materializar dejan de correr.

Dónde corren (4-nov-26): los tres workflows de GitHub Actions (`cron-bcra.yml`, `cron-materializar-recurrencias.yml` y `database-backup.yml`) se ejecutan en el repo privado `tu-usuario/tu-repo` (el historial anterior al 4-nov-26), que es el que tiene los secrets `FINCHECK_*`. En `tu-usuario/tu-repo` Actions está apagado a propósito: en un repo de cuenta personal todo colaborador tiene permiso de escritura y podría leer los secrets con un workflow propio. Un cambio a cualquiera de esos archivos se commitea en `tu-usuario/tu-repo` y se replica con un commit sobre `archivo/main`; si no se replica, producción sigue corriendo la versión vieja.

`SchedulerService.start()` (APScheduler en proceso) se BORRÓ el 4-dic-26 junto con la dependencia `apscheduler`: no tenía caller desde que se borró el bot local (3-dic-26). Todo job corre por Cloud Scheduler -> `webapp/backend/cron.py`.

## Vencimientos y cierres de tarjeta: on-demand, no son un job

No hay aviso programado de vencimientos ni cierres. Se calculan al consultar, desde `fincheck.card_statements`/`fincheck.cards` con `ResumenStore.alertas_tarjetas(user_id, hoy)` (`services/resumen_db.py`; ventana de +-7 días sobre `due_date`/`closing_date`, MÁS el próximo cierre futuro de cada tarjeta siempre, sin ventana, desde `next_closing_date` -- 29-oct-26, migración 0066, pedido de Martin: saber hasta qué día entran los gastos del resumen en curso; un mismo cierre no se repite aunque sea `closing_date` de un resumen y `next_closing_date` del anterior; devuelve items `tipo` `vencimiento`/`cierre`):

- webapp: `/api/para-hoy` (`_leer_vencimientos_para_hoy_postgres` en `webapp/backend/main.py`).
- bot: ninguno -- `/estado` se borró el 20-oct-26 junto con todos los comandos del bot (reducción a único avisador de consumos, ver skill `fincheck-arquitectura`).

La hoja `VENCIMIENTOS` ya no tiene escritor productivo (ver `mapa-hojas`). El resumen semanal tampoco es un job: es el endpoint `GET /api/resumen-semanal` (`services/resumen_semanal.py::obtener_resumen_semanal`, lee `fincheck.transactions`, ventana de 14 días: semana actual vs previa).

## Estado de vistos de los watchers

`SchedulerService._detectar_con_vistos(servicio, user_id, detector, ...)` hidrata un JSON temporal desde `fincheck.watcher_seen_items`, corre el detector, vuelca los ids y borra el archivo (detalle en skill `mp-watcher`). Los dos `sync_*_secundarios_job` construyen un `WatcherPostgresContext` por owner (cacheado en `_watcher_contextos`) y procesan los usuarios en paralelo con `asyncio.gather`. Mide cada fase con logs `watcher_timing ...` / `cron_timing ...`.

## Patrón para un job nuevo

1. Método `async def mi_job(self, ...)` en `SchedulerService` (idempotente: Cloud Scheduler puede reintentar).
2. Ruta `POST /api/cron/<nombre>` en `webapp/backend/cron.py` con `dependencies=[Depends(_verificar_cron_secret)]`.
3. Crear el job en Cloud Scheduler con header `X-Cron-Secret` (no ejecutar desde el deploy ni exponer el secreto).
4. Si depende de una API externa, cablear `avisar_estado_conexion` (abajo).

## Avisos de "conexión rota"

`services/alertas_conexion.py::avisar_estado_conexion(bot, estado, nombre, ok, detalle="")` avisa por Telegram **una sola vez** cuando una conexión externa se rompe y de nuevo cuando se recupera. `estado` es un dict del caller (no persiste a disco). `SchedulerService` usa `self._estado_conexiones` (hoy solo `"DolarAPI / BCRA"` en `sync_bcra_job`); `MPWatcher` usa `bot_data`. Para OAuth secundarios, `_marcar_conexion_rota_y_avisar(servicio, email, motivo)` marca `reauth_required` en `fincheck.oauth_connections` y avisa a Martin con `avisar_standalone` (Bot sin polling, funciona desde Cloud Run). Tests: `tests/test_alertas_conexion.py`, `tests/test_scheduler_mp_secundarios.py`.
