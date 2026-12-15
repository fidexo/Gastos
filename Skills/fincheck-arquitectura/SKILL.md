---
name: fincheck-arquitectura
description: Mapa y router arquitectónico de Fincheck. Usar sólo para cambios transversales, decisiones de arquitectura, identificación de fuentes de verdad o tareas cuyo impacto cruce varias superficies como webapp, API, Postgres, Telegram, scheduler e integraciones. No activar para cambios pequeños y localizados cuando el archivo o subsistema ya está identificado y existe una skill específica.
---

# Fincheck — mapa y router arquitectónico

## Propósito

Esta skill sirve para:

- Ubicar responsabilidades entre las superficies de Fincheck.
- Identificar qué almacenamiento y contrato son autoritativos para un dominio.
- Evaluar el impacto de cambios transversales.
- Dirigir la tarea hacia una skill más específica.

No contiene procedimientos completos, incidentes detallados ni historia de implementación. Para el mapa técnico ampliado, leer `references/current-architecture.md` sólo cuando sea necesario. Para entender el origen de una restricción vigente, consultar selectivamente `references/history.md`.

## Cuándo activarla

Activar cuando:

- El cambio afecta dos o más superficies o procesos.
- No está claro dónde vive un flujo completo.
- Hay que decidir límites entre frontend, API, servicios, persistencia o integraciones.
- Se modifica una fuente de verdad, un mirror, una migración o un contrato compartido.
- Se evalúa compatibilidad entre webapp, Telegram, scheduler, Postgres y componentes legacy.
- Una ruta o módulo parece pertenecer a una arquitectura anterior.

No activar cuando:

- El cambio es local y el archivo o subsistema ya está identificado.
- Existe una skill específica que cubre completamente la tarea.
- Sólo se necesita buscar un símbolo, endpoint o error concreto.
- La tarea es exclusivamente visual, de parser, watcher, test o utilidad compartida.

## Mapa de alto nivel

- `webapp/frontend/`: interfaz React/Vite. Consume `/api/*` y usa rutas del navegador.
- `webapp/backend/main.py`: composición principal de FastAPI y endpoints de datos personales.
- `webapp/backend/auth.py`: autenticación, sesión e identidad web.
- `webapp/backend/shared_ledger_pg.py`: API del ledger compartido respaldada por Postgres.
- `services/`: persistencia, integraciones y lógica reutilizable por procesos distintos.
- `finance/`: contratos, transformaciones y cálculos financieros independientes del transporte.
- `db/migrations/`: evolución versionada del esquema Postgres.
- Bot local (`main.py`): **BORRADOS el 3-dic-26** (pedido de Martin, tras 6 semanas de MP headless detectando sin huecos): `main.py`, `services/mp_watcher.py`, `services/diccionario_bot_contador.py`, los lanzadores `iniciar_bot*.bat/.ps1` y `watchdog_bot.ps1`, sus tests, y las tareas programadas de Windows "Fincheck Bot Autostart"/"Fincheck Bot Watchdog". Ya no corre ningún proceso local. El bot de Telegram ya no tiene polling, Application, handlers ni webhook: la única superficie Telegram es la salida de `services/movimientos_notifier.py` desde los crons de Cloud Scheduler (`webapp/backend/cron.py`).
- `services/scheduler.py`: coordinación de jobs y watchers del proceso local.
- `tests/`: pruebas backend y de contratos.
- `webapp/frontend/src/**/*.test.*`: pruebas del frontend.
- `Dockerfile`: construye el frontend y sirve webapp y API en Cloud Run. No ejecuta el polling local de Telegram.

## Deploy — usar `.\deploy.ps1` (3-sep-26)

`deploy.ps1` (raíz del repo) es el wrapper recomendado: corre backend+frontend, verifica que Postgres tenga aplicadas TODAS las migraciones del repo, y recién ahí hace el deploy real + promoción de tráfico + healthcheck -- aborta en cualquier paso que falle, con la misma secuencia manual de abajo ya encapsulada (no hace falta repetirla a mano). Nace de que un CI en GitHub Actions no protegería nada acá -- el deploy se dispara directo desde el working directory local (`gcloud run deploy`), no desde un push a GitHub, así que la única barrera real es el propio comando de deploy. Opinión cruzada de Codex y Gemini (3-sep-26): coincidieron en que un gate en el propio comando de deploy pesa más que CI o que un git hook de pre-push (que ni siquiera se dispara acá, dado que no se despliega vía `git push`).

**El chequeo de migraciones (`scripts/verificar_migraciones_aplicadas.py`, paso 3/5) encontró un bug real de RLS al construirlo (3-sep-26)**: `fincheck.schema_migrations` tenía RLS activado desde la migración `0006` (hardening general) pero NUNCA tuvo ninguna policy -- toda lectura normal (rol `fincheck_app`/`fincheck_backend`, el mismo que usa `DATABASE_URL`) devolvía 0 filas siempre, así que el chequeo marcaba las 44 migraciones como "sin aplicar" aunque estuvieran todas. Migración `0045` agrega una policy de lectura abierta (`FOR SELECT USING (true)` -- contenido no sensible, y un script de deploy no tiene ninguna sesión de usuario detrás para exigir `fincheck.current_user_id()`). De paso, verificando migración por migración salió un segundo hallazgo real: `0015_shared_ledger_settlement_atomicity` tenía su DDL completo aplicado en producción (columnas, constraint, 2 índices, confirmado con `information_schema`/`pg_constraint`/`pg_indexes`) pero le faltaba la fila de registro en `schema_migrations` -- backfillado con un `INSERT` directo, sin re-correr el archivo (que hubiera fallado, sus `CREATE UNIQUE INDEX`/`ADD CONSTRAINT` no son idempotentes).

Detalle de lo que el script automatiza, por si hace falta correrlo a mano o depurarlo:

El servicio `fincheck` (proyecto `mi-proyecto-gcp`, región `us-central1`) tiene el tráfico PINNEADO a una revisión con nombre, no a "latest" -- `gcloud run deploy fincheck --source . --region=us-central1 --project=mi-proyecto-gcp` crea la revisión nueva pero el 100% del tráfico se queda en la vieja hasta un `update-traffic` explícito (visto en producción: una revisión recién creada con 0% de tráfico, la anterior siguiendo activa). El patrón es taggear + promover en un solo paso:

```bash
gcloud run services update-traffic fincheck --region=us-central1 --project=mi-proyecto-gcp \
  --set-tags=candidate-<sha corto>=<nombre de la revisión nueva> --to-revisions=<nombre de la revisión nueva>=100
```

**El nombre de revisión del mensaje del CLI puede estar directamente desactualizado, no solo el tráfico** (encontrado 1-sep-26): un `deploy` de un commit nuevo, dentro de la MISMA sesión larga que ya había hecho un `deploy` anterior (de un commit previo) un rato antes, terminó imprimiendo el nombre de esa revisión VIEJA en su resumen final -- no el de la revisión que en realidad acababa de crear (reproducido de nuevo el 3-sep-26, mismo patrón). Confirmar SIEMPRE con `gcloud run revisions list --service=fincheck --region=us-central1 --project=mi-proyecto-gcp --sort-by="~metadata.creationTimestamp" --limit=3` cuál es la más nueva por timestamp real, no confiar en el nombre que imprimió el propio `deploy`. Verificar el healthcheck (`GET /api/health` en la URL principal del servicio, `{"ok":true,"revision":"..."}`) recién DESPUÉS del `update-traffic` final -- las URLs con tag `candidate-*` devuelven 400 "Invalid host header" siempre (rechazadas a propósito por `TrustedHostMiddleware`, no aceptan `*.run.app`), así que no sirven para healthcheck pre-promoción.

## Fuentes de verdad actuales

No existe una respuesta global válida para todo Fincheck. Determinar la fuente por dominio y por operación:

- Para datos personales productivos, categorías, cálculos agregados, cuotas, proyección, cargas manuales, movimientos detectados, conexiones OAuth y ledger compartido, comenzar por los stores Postgres y los callers productivos.
- Los módulos legacy, mirrors y helpers de compatibilidad no definen por sí solos la fuente actual.
- Una escritura autoritativa debe completarse antes de su mirror best-effort.
- Un fallo del sistema autoritativo no debe convertirse en un fallback silencioso a almacenamiento legacy.
- Identidad durable, actor, RLS, idempotencia y soft-delete forman parte del contrato, no son detalles de infraestructura.
- El checkout describe código disponible; confirmar revisión desplegada y datos reales antes de afirmar comportamiento de producción.

Para el mapa por dominio y sus archivos actuales, consultar `references/current-architecture.md`.

## Dependencias entre superficies

- El frontend depende de los contratos HTTP del backend.
- FastAPI debe delegar persistencia y lógica en `services/` y cálculos en `finance/`; no duplicar reglas financieras en endpoints.
- Telegram y la webapp pueden compartir servicios, pero corren en procesos y entornos distintos.
- El scheduler local no debe asumirse presente dentro de Cloud Run.
- Watchers, imports y acciones manuales pueden converger en los mismos contratos de transacciones, movimientos detectados y ledger.
- Los cambios de esquema requieren compatibilidad coordinada con stores, migraciones, endpoints, tests y datos existentes.
- Los componentes legacy o mirrors no deben introducir identidades alternativas ni pisar datos autoritativos.

## Reglas invariantes de arquitectura y seguridad

Además de `AGENTS.md`:

- Trazar productor, transformación, persistencia, consumidor y reversión antes de modificar un flujo financiero.
- No inventar contratos de períodos, signos, monedas, categorías, deuda, cuotas ni identidad.
- Mantener la lógica financiera fuera de handlers, endpoints y componentes visuales.
- Propagar explícitamente actor e identidad de usuario en operaciones Postgres.
- Mantener RLS y contexto de request en cada acceso a datos de usuario.
- Usar claves durables de identidad e idempotencia; una fila o posición legacy no debe transformarse en identidad de API.
- Ejecutar mirrors sólo después de confirmar la operación autoritativa y tratarlos como secundarios.
- Telegram es exclusivamente avisador de consumos (20-oct-26, reducción explícita de alcance a pedido de Martin): avisa cuando un watcher detecta un gasto/transferencia nuevo, alertas de conexión caída/recuperada (`services/alertas_conexion.py`) y PDFs no reconocidos para revisión (`services/pdf_estado_cuenta.py::enviar_pdf_para_revision`) -- ningún otro mensaje ni comando. No tiene ningún comando, callback, botón inline, polling ni webhook -- se borraron `/dashboard`, `/cuotas`, `/estado`, `/proyectado`, `/resumen_anual`, `/splitwise`, `/pagos`, `/deuda`, `/start`, `/testmp`, `/ayuda`, `/diccionario` y el menú `^menu_`. Ningún agente debe restaurar comandos, callbacks, botones o un path de escritura; cualquier ampliación de alcance (incluido volver a mostrar un dato por comando) requiere una decisión funcional explícita de Martin.
- No usar estado local efímero como fuente durable para procesos desplegados.
- No asumir que código commiteado está desplegado ni que una migración aplicada en archivos está aplicada en producción.
- No exponer secretos, IDs sensibles ni datos financieros reales en skills, logs, tests o documentación.

## Router hacia skills específicas

- UI, React, Vite, navegación, estado visual y tests frontend:
  `webapp-frontend`.
- Migraciones, esquema, RLS y stores Postgres: `db/README.md`.
- Gastos compartidos, recurrencias, cierres y liquidaciones:
  `ledger-recurrencias`, verificando primero sus rutas contra
  `webapp/backend/shared_ledger_pg.py` y `services/shared_ledger_db.py` porque todavía no fue optimizada.
- Movimientos BNA y Gmail:
  `bna-gmail-watcher`.
- Movimientos de Mercado Pago:
  `mp-watcher`.
- Importación de resúmenes PDF:
  `bna-mp-pdf-importer` y `santander-pdf-importer`.
- Clasificación y diccionario:
  `diccionario-clasificacion`.
- Pagos propios, adicionales y deudas:
  `pagos-sistema`, verificando nombres de servicios y endpoints actuales.
- Proyección:
  `proyeccion-adelanto`.
- Scheduler, cierres y jobs:
  `scheduler-cierres`.
- BCRA, inflación y tipos de cambio:
  `bcra-indicadores`.
- Dashboard y agregados visuales:
  `dashboard-visual`.
- Undo y reversión:
  `deshacer-sistema`.
- Utilidades de fechas, meses, normalización y montos:
  `finance-utils`.
- Mantenimiento de skills:
  `actualizar-skills`.
- Protocolo de aprobación para cambios de código/skills, gates antes de
  migrar/desplegar, o evaluar si adoptar una plataforma de orquestación
  multiagente:
  `protocolo-hitl`.

Splitwise y la antigua máquina de estados de Telegram son exclusivamente contextos históricos. No tratarlos como subsistemas activos ni como destinos operativos del router.

## Checklist breve de impacto

Antes de cambiar arquitectura:

1. Identificar el entrypoint y caller productivo.
2. Confirmar la fuente autoritativa del dominio.
3. Buscar writers, readers, mirrors, undo, jobs y migraciones relacionados.
4. Verificar impacto en frontend, API, bot, scheduler y procesos asíncronos.
5. Confirmar identidad, actor, RLS, idempotencia y política de borrado.
6. Revisar la skill específica del subsistema.
7. Ejecutar primero tests dirigidos y luego la suite relevante.
8. Separar evidencia estática, resultados de tests y verificación real.
9. Confirmar estado de despliegue antes de atribuir el comportamiento a producción.
