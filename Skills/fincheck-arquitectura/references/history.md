# Antecedentes que explican restricciones vigentes

Este archivo conserva únicamente antecedentes necesarios para comprender restricciones arquitectónicas actuales. Git mantiene el detalle completo de implementaciones anteriores.

## Telegram es exclusivamente avisador de consumos (20-oct-26)

Decisión o restricción vigente:

- Telegram no debe tener ningún comando, callback, botón ni camino de escritura.
- Avisa únicamente: consumo/transferencia nueva detectada por un watcher, conexión caída/recuperada, y PDF no reconocido para revisión -- nada más.
- Cualquier ampliación requiere una decisión funcional explícita de Martín.

Antecedente mínimo necesario:

- 25-ago-26: la escritura financiera ya había pasado a la webapp; Telegram quedó "informativo" pero conservó 13 comandos de solo lectura (`/dashboard`, `/pagos`, `/deuda`, `/cuotas`, `/estado`, `/proyectado`, `/resumen_anual`, `/splitwise`, `/start`, `/testmp`, `/ayuda`, `/diccionario`) más un menú de botones (`^menu_`) y el watcher local `MPWatcher` (fallback, duplicaba aviso con el cron headless mientras ambos corrían).
- 20-oct-26: pedido explícito de Martin de reducir el bot a una única función ("solo me avisa cuando ingresa un consumo") -- se borraron los 13 comandos, el menú, `handlers/` y `ui/keyboards.py` completos, el webhook (`/api/telegram-webhook`), el mensaje "BCRA actualizado", y se migró MP al cron headless (`avisar_telegram=True` para Martin en `services/scheduler.py::sync_mp_secundarios_job`). `main.py`/`services/mp_watcher.py` (el fallback local) quedaron PENDIENTE DE BORRAR hasta confirmar en producción que el cron headless no pierde ningún consumo. Decisión explícita de Martin: las alertas de conexión y el envío de PDF no reconocido para revisión SIGUEN por Telegram a propósito (no son hallazgo de auditoría).

Consecuencia arquitectónica actual:

- `main.py` no registra ningún job ni tiene `Application`/polling -- es un placeholder inerte, pendiente de borrar.
- `webapp/backend/servicios.py::telegram_bot()` da un `telegram.Bot` de salida simple a los crons; no existe más `Application` con handlers en ningún proceso.
- Los agentes no deben reactivar comandos, callbacks, botones o un camino de escritura basándose en código o documentación histórica (ni la de 25-ago-26 ni ninguna anterior).

Archivos actuales:

- `main.py` (pendiente de borrar).
- `services/mp_watcher.py` (pendiente de borrar).
- `services/movimientos_notifier.py`.
- `services/scheduler.py`.
- `webapp/backend/cron.py`, `webapp/backend/servicios.py`.

Estado actual:

- Vigente en el checkout.
- No es una decisión irreversible del producto.

## Bot local y Cloud Run son procesos separados

Decisión o restricción vigente:

- No compartir supuestos de memoria, locks, lifecycle o filesystem entre el bot y la webapp.

Antecedente mínimo necesario:

- El bot fue diseñado como proceso local con polling y scheduler residente.
- La imagen web fue diseñada para servir FastAPI y el frontend compilado.

Consecuencia arquitectónica actual:

- Un lock de proceso o diccionario en memoria no coordina ambos entornos.
- El scheduler local no debe iniciarse implícitamente dentro del contenedor web.

Archivos actuales:

- `main.py`.
- `services/scheduler.py`.
- `Dockerfile`.
- `webapp/backend/main.py`.

Estado actual:

- Vigente en la arquitectura versionada.
- No confirma qué revisión está desplegada.

## La sesión depende del routing efectivo

Decisión o restricción vigente:

- La cookie de sesión se llama `__session`.
- Los hosts reenviados deben validarse.
- Los hosts aceptados deben permanecer restringidos.

Antecedente mínimo necesario:

- Cuando Firebase actúa como proxy, el host público y las cookies que llegan al backend pueden diferir del acceso directo a Cloud Run.

Consecuencia arquitectónica actual:

- Cambiar el nombre de la cookie, confiar ciegamente en forwarded headers o ampliar hosts puede romper autenticación o debilitar su aislamiento.
- Firebase sólo debe considerarse cuando el request atraviesa el routing definido por su configuración.

Archivos actuales:

- `webapp/backend/main.py`.
- `webapp/backend/auth.py`.
- `firebase.json`.
- `Dockerfile`.

Estado actual:

- Restricción vigente del routing versionado.
- Su uso efectivo en producción requiere evidencia separada.

## El fallback SPA se registra después de las rutas API

Decisión o restricción vigente:

- El catch-all del frontend debe permanecer al final de la composición FastAPI.

Antecedente mínimo necesario:

- Las rutas de React no corresponden necesariamente a archivos físicos.
- Un montaje estático general no resuelve correctamente todas las entradas directas y puede interceptar rutas del backend.

Consecuencia arquitectónica actual:

- Primero se registran endpoints y routers API.
- Después se sirven assets y se aplica el fallback a `index.html`.

Archivos actuales:

- `webapp/backend/main.py`.
- `webapp/frontend/src/main.jsx`.
- `webapp/frontend/src/App.jsx`.

Estado actual:

- Vigente en el checkout.

## El filesystem efímero no es estado durable

Decisión o restricción vigente:

- Los procesos desplegados no deben usar archivos locales, locks de proceso o memoria como fuente durable o mecanismo de coordinación distribuida.

Antecedente mínimo necesario:

- Una instancia puede reiniciarse, ser reemplazada o coexistir con otras instancias.
- El bot local y el backend desplegado tampoco comparten filesystem.

Consecuencia arquitectónica actual:

- Idempotencia, estados compartidos y coordinación entre procesos deben persistirse en un sistema durable.
- Los archivos locales sólo pueden usarse como estado local deliberado cuando el flujo no dependa de continuidad entre instancias.

Archivos actuales:

- `Dockerfile`.
- `services/postgres_pool.py`.
- Stores bajo `services/*_db.py`.
- `main.py` para los límites del proceso local.

Estado actual:

- Restricción vigente para procesos desplegados.

## Un mirror no define la fuente autoritativa

Decisión o restricción vigente:

- La fuente de verdad se determina desde el caller productivo y el orden real de la operación.
- Un mirror no debe utilizarse como fallback silencioso.

Antecedente mínimo necesario:

- La migración de dominios se realizó por etapas y dejó stores, mirrors, backfills y módulos legacy coexistiendo en el checkout.
- Algunos comentarios conservan el estado de una etapa anterior.

Consecuencia arquitectónica actual:

- No clasificar un dominio por el nombre de un archivo o comentario aislado.
- Seguir endpoint, comando o job hasta su store.
- Confirmar primero la operación autoritativa y tratar el mirror como secundario.
- Distinguir código definido, migración aplicada y comportamiento real.

Archivos actuales:

- `webapp/backend/main.py`.
- `webapp/backend/shared_ledger_pg.py`.
- `services/personal_data_db.py`.
- `services/shared_ledger_db.py`.
- Módulos `*_mirror.py`.
- `db/migrations/`.

Estado actual:

- Restricción vigente mientras convivan caminos actuales y componentes legacy.

## Splitwise es sólo contexto histórico

Decisión o restricción vigente:

- Splitwise no es un subsistema operativo ni un destino del router.

Antecedente mínimo necesario:

- El repositorio conserva nombres y documentación originados en una integración retirada.

Consecuencia arquitectónica actual:

- Una referencia textual a Splitwise no demuestra un flujo activo.
- Los cambios de gastos compartidos deben comenzar por el ledger actual.
- No reactivar integraciones, jobs o dependencias de Splitwise sin una nueva decisión funcional explícita.

Archivos actuales:

- `webapp/backend/shared_ledger_pg.py`.
- `services/shared_ledger_db.py`.
- `finance/split_ledger.py`.

Estado actual:

- Integración retirada.
- Nombres residuales: contexto histórico.
