# Arquitectura actual del checkout

## Alcance

Este documento describe únicamente la arquitectura verificable en el checkout actual.

Distinguir siempre:

- Código presente en el checkout.
- Configuración versionada.
- Migraciones definidas en `db/migrations/`.
- Migraciones efectivamente aplicadas.
- Revisión efectivamente desplegada.
- Comportamiento y datos reales de producción.

La existencia de código, configuración o una migración no demuestra por sí sola que esté desplegada o aplicada. Para afirmar algo sobre producción se necesita evidencia específica obtenida en esa tarea.

## Procesos y superficies

### Webapp

La superficie principal de interacción y escritura es la webapp:

- `webapp/frontend/`: aplicación React/Vite.
- `webapp/backend/main.py`: aplicación FastAPI y endpoints de datos personales.
- `webapp/backend/auth.py`: autenticación, sesión e identidad web.
- `webapp/backend/shared_ledger_pg.py`: router del ledger compartido.
- `webapp/backend/schemas.py`: modelos HTTP.
- `webapp/backend/servicios.py`: construcción de servicios dependientes del usuario.

El frontend usa `BrowserRouter` en `webapp/frontend/src/main.jsx`. Las rutas de pantalla se declaran en `webapp/frontend/src/App.jsx`.

Cuando existe `webapp/frontend/dist`, `webapp/backend/main.py`:

1. Monta los assets compilados.
2. Registra al final un fallback para servir archivos reales o `index.html`.
3. Deja que React Router resuelva la pantalla solicitada.

El fallback debe permanecer después de las rutas API para no interceptarlas.

### Bot de Telegram -- único avisador de consumos (20-oct-26)

No hay proceso local: `main.py`, `MPWatcher` y sus lanzadores/tareas de
Windows se borraron el 3-dic-26 (MP corre solo en el cron headless, ver
`Skills/mp-watcher/SKILL.md`). No hay `Application`, `CommandHandler`,
`CallbackQueryHandler` ni webhook en todo el repo -- se borraron
`handlers/` y `ui/keyboards.py` completos.

Telegram es exclusivamente avisador, sin ningún comando ni botón:

- Avisa cuando un watcher (MP, Gmail/BNA, Santander) detecta un gasto o
  transferencia nuevo -- `services/movimientos_notifier.py`, llamado desde
  las rutas `/api/cron/*` en `webapp/backend/cron.py` después de cada
  detección. `webapp/backend/servicios.py::telegram_bot()` da un
  `telegram.Bot` de salida simple (sin `Application`, sin
  initialize()/shutdown()) a esas rutas.
- Avisa conexión caída/recuperada (`services/alertas_conexion.py`) y PDFs
  no reconocidos para revisión (`services/pdf_estado_cuenta.py::
  enviar_pdf_para_revision`) -- excepciones explícitas, decisión de Martin
  (20-oct-26), no hallazgos de auditoría.
- Los jobs y watchers corren como métodos de `SchedulerService` invocados por las rutas `/api/cron/*`. El disparador varía por job: mp/gmail-secundarios usan Cloud Scheduler; bcra/materializar-recurrencias usan GitHub Actions (`.github/workflows/cron-*.yml`, corrección 13-oct-26 -- antes este archivo decía Cloud Scheduler para todos). Desde el 4-nov-26 esos workflows corren en el repo privado `tu-usuario/tu-repo`; en `tu-usuario/tu-repo` Actions está apagado. Ver `scheduler-cierres`.
- No debe recuperar comandos, callbacks, botones ni ningún camino de escritura históricos.

Este límite es obligatorio para los agentes. Puede cambiar únicamente mediante una decisión funcional explícita de Martín.

### Scheduler y watchers

`services/scheduler.py` coordina jobs del proceso local. Los watchers e integraciones viven principalmente en `services/`.

Antes de cambiar un job, determinar:

- Qué proceso lo ejecuta.
- Qué estado necesita conservar.
- Si depende de Telegram.
- Qué almacenamiento usa.
- Si existe además un endpoint HTTP o job desplegado equivalente.

No asumir que el scheduler residente de `main.py` corre dentro de Cloud Run.

## Capas del repositorio

### `webapp/frontend/`

Responsable de:

- Interfaz.
- Navegación.
- Estado de presentación.
- Consumo de contratos HTTP.
- Validaciones de experiencia de usuario.
- Tests de componentes y comportamiento visible.

No debe contener cálculos financieros autoritativos ni reconstruir reglas de deuda, períodos o cuotas.

### `webapp/backend/`

Responsable de:

- Transporte HTTP.
- Autenticación y autorización.
- Validación de requests.
- Composición de servicios.
- Adaptación de errores a respuestas HTTP.
- Routing del frontend compilado.

Los endpoints deben delegar persistencia a stores y servicios, y cálculos a módulos de dominio.

### `services/`

Contiene:

- Stores Postgres.
- Integraciones externas.
- Watchers.
- Persistencia y coordinación.
- Mirrors y compatibilidad legacy.
- Servicios reutilizados por más de un entrypoint.

El nombre o comentario de un módulo no demuestra que sea el camino productivo. Para determinarlo, seguir un caller actual desde el entrypoint.

### `finance/`

Contiene contratos y transformaciones financieras reutilizables:

- Períodos.
- Fechas.
- Normalización.
- Cálculos de splits.
- Parsers.
- Constantes de dominio.

La lógica pura debe permanecer separada de FastAPI, Telegram y detalles de persistencia.

### `db/migrations/`

Contiene las migraciones Postgres definidas y versionadas.

Una migración presente aquí está definida, no necesariamente aplicada. No inferir el esquema real de una base desplegada sin consultar su historial de migraciones con autorización.

### `tests/`

- `tests/`: pruebas backend, stores, migraciones, servicios y contratos.
- `webapp/frontend/src/**/*.test.*`: pruebas Vitest del frontend.
- `scripts/test_compacto.py`: entrada común para ejecutar tests con output compacto.

## Fuentes de verdad verificables por caller

No existe una fuente de verdad universal para todo Fincheck. Determinarla por dominio y operación.

### Identidad y autorización web

Callers principales:

- `webapp/backend/auth.py`.
- Dependencias `require_auth` y las dependencias de identidad del ledger.
- Stores de identidad y contexto Postgres utilizados por esos módulos.

Restricciones:

- La identidad autenticada no debe reemplazarse por nombres visibles.
- Las operaciones Postgres deben conservar actor, `user_id`, contexto de request y RLS.
- No aceptar un email o identificador enviado por el cliente como autoridad cuando la sesión ya aporta la identidad.

### Transacciones personales

Callers productivos concretos:

- `POST /api/gastos` en `webapp/backend/main.py` crea la transacción mediante `services.personal_data_db.PersonalDataStore`.
- `GET /api/gastos`, `GET /api/gastos-tc` y `GET /api/mails` convergen en `_listar_transacciones_pg`.
- Las modificaciones y eliminaciones actuales deben seguirse desde sus endpoints hasta los métodos Postgres llamados por ellos.

Consecuencia:

- Para cambiar identidad, lectura o escritura de transacciones, comenzar por esos endpoints y `PersonalDataStore`.
- No usar helpers sin caller actual como evidencia de la fuente productiva.

### Categorías

Callers productivos concretos:

- `GET /api/categorias` conserva `categorias: string[]` y agrega `detalle: {name,is_base}[]`; usa las fachadas Postgres de `webapp/backend/servicios.py`.
- `POST/PATCH/DELETE /api/categorias[/{categoria}]` viven en `webapp/backend/categorias.py`, sin `Depends(servicios)` ni Sheets. `PersonalDataStore` crea/restaura, renombra o archiva sólo categorías propias activas; las base son inmutables.
- `PersonalDataStore.resolver_categoria`, `listar_categorias` y `listar_categorias_detalle` excluyen `archived_at IS NOT NULL`, de modo que el histórico conserva su FK pero una categoría archivada no se ofrece ni valida para cargas nuevas.
- La validación de categorías de nuevas transacciones parte del mismo catálogo.

El diccionario de clasificación tiene persistencia y flujos adicionales. Para modificarlo, usar `diccionario-clasificacion` y comprobar por separado sus callers actuales.

### RESUMEN y agregados por categoría

Callers productivos concretos:

- `GET /api/resumen` usa `_resumen_productivo`.
- `_resumen_productivo` usa `services.resumen_db.ResumenStore`.
- `GET /api/dashboard/categorias` usa `ResumenStore` y `services.categorias_db.CategoriasStore`.
- `GET /api/resumen-anual` agrega el resultado productivo de RESUMEN.

Desde el 5-sep-26 hay un único motor para todos los UUID desde `ago-26`.
`ResumenStore.listar_periodos` aplica el corte global y una consulta puntual
anterior lanza `ResumenNoDisponible`. Tarjetas propias se calculan restando
adicionales dinámicos; ingresos/fijos vienen de `manual_charge_concepts.bucket`
y los pagos recibidos suman cualquier contraparte ARS distinta del titular.

Los comentarios históricos dentro de un store pueden describir una etapa paralela anterior. El caller productivo actual tiene prioridad para mapear el flujo del checkout.

### CUOTAS

Caller productivo concreto:

- `GET /api/cuotas` llama a `_leer_cuotas_postgres`.
- `_leer_cuotas_postgres` usa `services.cuotas_db.CuotasStore`.

`/api/cuotas-postgres` es un alias del mismo camino y no representa una segunda fuente independiente.

### PROYECCIÓN y adelantos

Callers productivos concretos:

- `GET /api/proyeccion` usa `services.proyeccion_db.ProyeccionStore`.

Desde el 5-sep-26 el baseline son los agregados del RESUMEN genérico: no hay
catálogos ni desglose por concepto y las cuotas se agrupan dinámicamente por
cualquier red presente.
- Los endpoints de adelantos consultan los overrides mediante `PersonalDataStore`.

Las escrituras de adelantos deben seguirse completas desde el endpoint hasta su operación autoritativa, mirror y undo antes de modificarlas. No inferir ese contrato sólo por el nombre de un helper.

### Ledger compartido

Callers productivos concretos:

- `webapp/backend/main.py` incluye el router de `webapp/backend/shared_ledger_pg.py`.
- El router expone las operaciones `/api/ledger`.
- `shared_ledger_pg.py` usa `services.shared_ledger_db.SharedLedgerStore`.
- Los cálculos reutilizan `finance/split_ledger.py` y `finance/ledger_periodos.py`.

La identidad del ledger es `user_id` (UUID) de punta a punta: persistencia,
movimientos intermedios, participantes, saldos y cierres usan UUID. Los nombres
visibles se resuelven únicamente al componer la respuesta HTTP/UI. En las
transacciones personales, el destinatario compartido se persiste en
`transactions.shared_with_user_id`. La migración `0048` retira la columna
textual legacy `shared_with` y su índice de lumps anterior.

`services/ledger.py` y nombres relacionados con implementaciones anteriores no deben tratarse como autoridad sin demostrar un caller actual.

La skill `ledger-recurrencias` usa carga progresiva desde `83627f3`; seguir sus rutas acotadas y contrastar los contratos relevantes con el código actual.

### Otros dominios

Cargas manuales, movimientos detectados, conexiones OAuth, watchers, undo y compatibilidad legacy combinan servicios especializados y fachadas compartidas.

Para esos dominios:

1. Empezar por el endpoint, comando o job actual.
2. Seguir el read o write hasta su store.
3. Identificar mirrors, compatibilidad y undo por separado.
4. No deducir la fuente autoritativa desde un nombre histórico.

## Componentes legacy de Google Sheets

El checkout conserva dependencias y componentes relacionados con Google Sheets.

Su auditoría fue postergada. Este documento no clasifica por dominio si actúan como fuente, mirror, fallback o compatibilidad.

Cuando una tarea alcance esos componentes:

- No inferir su contrato.
- No ampliar el cambio desde esta referencia.
- Consultar las skills específicas solamente cuando Martín habilite ese trabajo.

## Persistencia, mirrors y compatibilidad

Los módulos pueden pertenecer a etapas diferentes de una migración. Distinguir:

- Store autoritativo.
- Mirror posterior a una escritura.
- Adaptador de compatibilidad.
- Backfill.
- Reconciliador.
- Módulo legacy sin caller productivo.

Reglas:

- Seguir el caller actual.
- La escritura autoritativa debe confirmarse antes del mirror.
- Un mirror best-effort no debe convertirse en fallback silencioso.
- Una fila o posición legacy no debe reemplazar una identidad durable de API.
- Preservar `user_id`, actor, claves de idempotencia, soft-delete y referencias externas.
- Los fallos de persistencia autoritativa deben permanecer visibles.

## Routing y configuración versionada

### Contenedor web

El `Dockerfile` versionado:

- Compila el frontend con Node.
- Construye una imagen Python para FastAPI.
- Copia el frontend compilado.
- Ejecuta Uvicorn.
- No inicia `main.py` ni el polling de Telegram.

Esto describe la imagen definida en el checkout, no demuestra qué revisión está desplegada.

### Firebase

`firebase.json` y la configuración versionada describen un routing opcional de Firebase Hosting hacia Cloud Run.

Firebase no forma parte necesaria de todos los entornos. Sus restricciones sólo aplican cuando el request atraviesa ese proxy.

### Sesión y proxy

La configuración actual materializa estas restricciones:

- `SessionMiddleware` usa la cookie `__session`.
- Los redirects consideran forwarded host mediante lógica validada.
- `TrustedHostMiddleware` limita hosts aceptados.
- El frontend compilado se sirve después de registrar las rutas API.

Cambios en auth, proxy, cookies, hosts o routing deben revisar conjuntamente:

- `webapp/backend/main.py`.
- `webapp/backend/auth.py`.
- `Dockerfile`.
- `firebase.json`.
- Tests de autenticación y backend.

## Matriz breve de impacto

Cambio en contrato HTTP:
- Backend.
- Consumidores frontend.
- Schemas.
- Tests backend y frontend.

Cambio financiero:
- Caller.
- Motor en `finance/`.
- Store autoritativo.
- Mirrors.
- Undo.
- Agregados y proyecciones.

Cambio Postgres:
- Store.
- Migración.
- RLS.
- Identidad.
- Backfill o reconciliación.
- Compatibilidad durante el despliegue.

Cambio en watcher o scheduler:
- Proceso que lo ejecuta.
- Estado durable.
- Idempotencia.
- Notificación.
- Endpoints o jobs equivalentes.

Cambio en auth o hosting:
- Sesión.
- Hosts.
- Proxy.
- Cookies.
- Redirects.
- Routing SPA.
- Configuración versionada y evidencia de despliegue.
