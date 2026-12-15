---
name: ledger-recurrencias
description: Contratos funcionales del ledger compartido de Fincheck sobre Postgres: gastos bilaterales, splits, períodos, recurrencias, cuotas, liquidaciones, sobrepagos, cierres, carry, soft-delete e idempotencia. Usar para cambios en la lógica o persistencia de `/api/ledger`, `SharedLedgerStore`, `finance/split_ledger.py` o `finance/ledger_periodos.py`. No activar para UI local, pagos personales, migraciones generales, Google Sheets ni nombres históricos de Splitwise.
---

# Ledger compartido de Fincheck

## Propósito y límites

Esta skill orienta cambios funcionales en el ledger compartido vigente del checkout.

El camino principal comienza en:

- `webapp/backend/shared_ledger_pg.py`
- `services/shared_ledger_db.py`
- `finance/split_ledger.py`
- `finance/ledger_periodos.py`

El ledger propio de Fincheck es el sistema operativo actual. Splitwise es únicamente contexto histórico o un nombre residual; no es fuente, fallback, integración ni contrato a preservar.

El checkout y sus migraciones definidas no demuestran qué revisión está desplegada, qué migraciones fueron aplicadas ni cuáles son los datos reales de producción.

## Cuándo activarla

Activar para cambios en:

- Gastos compartidos y splits.
- Saldos bilaterales o deuda por período.
- Recurrencias mensuales y cuotas fijas.
- Materialización de ocurrencias.
- Edición, eliminación o restauración de series.
- Liquidaciones y sobrepagos.
- Cierres, carry y reversión.
- Identidad, concurrencia o idempotencia del ledger.
- Contratos HTTP de `/api/ledger`.

No activar para:

- Un cambio exclusivamente visual en `webapp/frontend/`.
- Pagos personales o de tarjetas.
- Migraciones, despliegues o diagnóstico de producción.
- Operación del scheduler no relacionada con materialización o recuperación del ledger.
- Componentes legacy de Google Sheets.
- Tareas sobre Splitwise.

## Mapa breve

- `webapp/backend/shared_ledger_pg.py`: validación HTTP, identidad, autorización y composición del dominio.
- `services/shared_ledger_db.py`: persistencia Postgres y transacciones principales.
- `finance/split_ledger.py`: splits, saldos, deuda bilateral y distribución de pagos.
- `finance/ledger_periodos.py`: períodos, cuotas, ocurrencias y saldos por mes.
- `webapp/backend/schemas.py`: requests HTTP.
- `db/migrations/`: esquema definido; no prueba aplicación.
- `services/scheduler.py`: wiring local de materialización de recurrencias.
- `webapp/frontend/src/compartido/`: caller principal de la webapp.
- `webapp/frontend/src/personal/Registros.jsx`: alta compartida desde movimientos detectados y `LedgerPendientesBanner` (reintento manual de `CARGADO_SIN_LEDGER`, no hay job automático).
- `services/undo.py`: undo específico de `ledger_mov_pg`.

Para contratos ampliados y tests aplicables, leer [references/current-ledger.md](references/current-ledger.md) sólo cuando la tarea lo requiera. Para antecedentes que explican restricciones vigentes, consultar selectivamente [references/history.md](references/history.md).

## Fuentes de verdad y persistencia

- `/api/ledger` usa `SharedLedgerStore` como persistencia principal.
- Los cálculos autoritativos deben permanecer en `finance/`.
- El frontend no reconstruye deuda, signos, períodos ni splits.
- El actor y el grupo se derivan de la identidad autenticada y las relaciones persistidas.
- Participantes, splits, movimientos, saldos y pares de cierres usan `user_id`
  (UUID) dentro de `finance/` y `SharedLedgerStore`; el nombre visible se agrega
  sólo al componer la respuesta HTTP/UI.
- Las migraciones describen el esquema esperado por el checkout; antes de operar una base real, verificar cuáles están aplicadas.
- Un módulo legacy, mirror o reconciliador no debe convertirse en fallback silencioso ni fuente de saldos.
- `CARGADO_SIN_LEDGER` representa una escritura personal completada cuyo alta posterior en el ledger falló. Su reconciliación residual debe reintentar sólo la parte faltante de forma idempotente, sin repetir la escritura personal.
- La transacción personal y el ledger correlacionan por `source_ref`, pero con un prefijo distinto según de dónde nació el gasto -- `source_ref_ledger_para_transaccion` (movida a `services/shared_ledger_db.py` el 11-oct-26 -- `services/` no puede importar de `webapp/backend/`, y `services/pdf_estado_cuenta.py` necesitaba la misma función; `webapp/backend/shared_ledger_pg.py` la reusa en vez de duplicarla) es la ÚNICA función que debe resolver esa traducción: `detected:<id>` (aceptado desde Registros) → `movimiento:<id>` (así lo creó `aceptar_movimiento` en el ledger); cualquier otro `source_ref` (creado desde `CargarGasto`) → `gasto_manual:<source_ref>`, sin tocar. Bug real corregido el 24-sep-26: antes SIEMPRE se armaba `gasto_manual:{transactions.source_ref}`, que para un gasto de Registros nunca coincidía con la fila real del ledger (`movimiento:<id>`) -- duplicaba la deuda al editar, o la dejaba fantasma al archivar/restaurar. Hallazgo Alta de auditoría (11-oct-26, mismo problema por otra vía): la conciliación de `pdf_estado_cuenta.py::_resolver_contra_mails_bna` reemplaza una transacción de mail ya compartida por una del PDF (identidad `detected:<id>` → `pdf:<external_ref>`). `SharedLedgerStore.migrar_source_ref` migra bajo el mutex del grupo tanto `shared_expenses.source_ref` como `shared_recurrences.source_ref`; no renombra ocurrencias de una serie, cuya identidad es `(recurrence_id, occurrence_n)` y cuyo `source_ref` materializado es propio. El mail se archiva sólo cuando la migración quedó confirmada (incluido un destino ya migrado en un reintento); ante `False`, grupo ausente o excepción queda activo para que reprocesar el PDF reintente la transición idempotente. Editar campos financieros o el reparto, quitar/cambiar contraparte, mandar a papelera o restaurar debe sincronizar ambas superficies mediante `sincronizar_gasto_manual` y las primitivas por `source_ref`; actualizar sólo `transactions.shared_*` deja una deuda fantasma o desactualizada. En `gastos.py`, la sincronización del ledger corre ANTES de escribir `shared_with_user_id`/papelera en la transacción personal (mismo día), para que un reintento tras fallo todavía conozca la contraparte anterior. `_actualizar_transaccion_pg` (editar monto/categoría/descripción/mes de un gasto YA compartido) tenía el orden al revés desde su creación (8-sep-26) y no se corrigió junto con sus hermanas -- quedó igualado recién el 4-oct-26 (hallazgo de auditoría), con el mismo test de fallo-y-reintento que las otras dos. Para fuentes de tarjeta (`FUENTES_CON_MES_DE_RESUMEN`) el período del ledger NO es el mes del resumen que guarda `transactions.occurred_on`: desde el 30-nov-26 (pedido de Martin) es el mes en que CIERRA el resumen que contiene la compra (`services/gmail_watcher.py::periodo_compartido_tarjeta`, mismo corte que `mes_imputado_bna` de Mis Finanzas, que rotula por el vencimiento); `occurred_on` del ledger queda la fecha real. Aplica a consumos con tarjeta y fecha real, únicos o en cuotas/recurrentes (una serie arranca en ese mes de cierre en vez del mes elegido al aceptar; `compartir_movimiento_pendiente(periodo=...)` es el mes del gasto único o de la primera cuota) (`main.py::_periodo_compartido_de_movimiento`, al aceptar en Registros, al reintentar `ledger_pendiente` y al compartir por primera vez desde Movimientos); sin cierre conocido ni proyectable cae al mes de la fecha. Un consumo de PDF sin mail (sin fecha real) sigue en el mes del resumen. Antes del 30-nov el período era el mes calendario de la compra y Martin/Dani movían a mano lo comprado después del cierre: toda edición sincroniza con `conservar_periodo=True` (1-oct-26) y `editar_gasto_por_source_ref` conserva occurred_on/period cuando reciben None. Al CAMBIAR de contraparte con `conservar_periodo=True`, la deuda nueva hereda `occurred_on` y `period` de la vieja (`fecha_de_gasto_por_source_ref` devuelve ambos, lectura sin mutex, aunque esté en papelera) y se valida el cierre del período y el reparto (422) en el grupo nuevo ANTES de archivar la vieja (409/422 sin tocar nada). LÍMITE CONOCIDO: archivar la vieja y crear/editar la nueva son transacciones separadas (no hay primitiva que bloquee ambos grupos); si falla algo transitorio entre ambas pasos (red, RLS, cierre concurrente) la vieja queda archivada y el reintento del mismo cambio lo repara por source_ref idempotente.
- El saldo total de `GET /api/ledger` (`saldos`) sale de `saldos_abiertos(periodos)` (finance/ledger_periodos.py): suma solo los períodos NO cerrados, porque el neto de un período cerrado ya está en el carry del siguiente (antes se contaba dos veces, caso Ramiro 1-oct-26). `editar_gastos_futuros` también reancla `shared_recurrences.start_period` (series mensuales) desde la ÚLTIMA ocurrencia afectada: `periodo_última - (n_última - 1)`. Anclar desde la primera editada duplicaba un período si un corrimiento previo desde n>1 había dejado un hueco (6-oct-26, test de invariantes de recurrencias). (7-oct-26) También sincroniza `currency`, `paid_by` y `participant_ids` de la plantilla (antes quedaban viejos y el materializador creaba las próximas con datos anteriores) y toma el mutex de grupo (`_bloquear_grupo_de_gasto`) ANTES de lockear filas, mismo orden que el materializador. El materializador salta (con warning) una ocurrencia cuyo período está cerrado: la serie queda atrasada hasta revertir el cierre, no se corre a otro período. (8-oct-26) Esa serie ahora se avisa: `SharedLedgerStore.listar_recurrencias_bloqueadas` (solo lectura, misma regla que el materializador) alimenta `recurrencias_bloqueadas` en `/api/para-hoy` (cuenta en el total) y `RecurrenciasBloqueadasCard` en Hoy. (9-oct-26) Cada ítem trae `persona` (la otra punta del cierre, lo haya hecho quien lo haya hecho) y `moneda`, y Hoy reabre el período directo con "Reabrir <período>" (`POST /api/ledger/cierres/revertir`, con confirmación) -- antes solo existía como "Deshacer" en la actividad reciente de Compartido, inaccesible sin saldo o con el cierre fuera de los últimos 15 eventos. `/cierres/revertir` ahora matchea el cierre por `counterpart_user_id` O `closed_by`, porque si lo hizo la contraparte yo soy su `counterpart_user_id`. "Revisar en Compartido" queda como botón secundario. NO se trasladó la ocurrencia al mes siguiente a propósito: `editar_gastos_futuros` reancla `start_period` desde el período real de la última ocurrencia, así que un período desplazado respecto de `start_period + n - 1` correría toda la serie (hallazgo de Codex). Trasladar bien requeriría un campo explícito de ocurrencia omitida + gasto único vinculado (migración); pendiente, sin caso real hoy.
- El wiring de un job en `services/scheduler.py` no demuestra que esté ejecutándose en producción.

- Aclaración del fix mail→PDF (13-oct-26): la migración del ledger se confirma ANTES de escribir la transacción personal nueva del PDF y de archivar la del mail. Ante `False`, grupo ausente o excepción, el consumo vuelve a `sin_resolver`, no se crea la fila personal nueva y el mail queda activo; un reproceso puede reintentar la transición idempotente sin duplicar el gasto personal.

## Contratos invariantes

### Identidad y participantes

- Expense, settlement, recurrence y closure usan UUID.
- `source_ref` es correlación o idempotencia externa, no identidad de API.
- Una ocurrencia se identifica estructuralmente por `recurrence_id` y `occurrence_n`.
- Una edición requiere la versión esperada.
- El modelo actual es bilateral: pagador y una contraparte.
- El pagador debe participar y todos deben ser integrantes activos.
- Gotcha (bug real, 26-oct-26): `group_y_personas(user_id, contraparte_user_id)` espera `str` y le hace `.strip()`. Una columna `uuid` leída de Postgres vía psycopg (ej. `transactions.shared_with_user_id` por `PersonalDataStore.obtener_transaccion`, sin casteo) llega como `uuid.UUID`, no `str` -- `.strip()` tira `AttributeError`. Pasarla siempre con `str(...)` en el call site, no asumir que un dict-row de Postgres ya viene con strings.

### Splits y saldos

- Modos: igual, exacto y porcentaje.
- Los importes se calculan con `Decimal` y centavos.
- Exacto debe cerrar al centavo.
- Porcentaje debe sumar 100%.
- Ninguna parte puede ser negativa.
- El remanente de redondeo igual o porcentual corresponde al pagador.
- Los saldos son bilaterales y no compensan terceros.
- Positivo significa que la contraparte le debe a la persona consultada.

### Períodos

- El formato funcional es `mmm-aa`.
- No asumir que `occurred_on`, mes de tarjeta y período de deuda son intercambiables.
- Determinar el período desde el productor actual.
- Cada parte de una liquidación conserva el período al que se aplicó.
- Un cierre opera sobre período, par y moneda.

### Recurrencias y cuotas

- Tipos: fija y mensual.
- Una fija requiere cantidad.
- El importe puede ser total o por cuota.
- La última cuota absorbe cualquier diferencia de centavos.
- En modo exacto con importe total, los splits ingresados (que suman al total) se reescalan por ocurrencia contra el monto de esa cuota (`finance/split_ledger.py::escalar_splits_exacto`) -- la definición de la serie (`shared_recurrences.splits`) conserva los splits originales tal como los ingresó el usuario, sin reescalar.
- Serie y primeras ocurrencias se crean en una transacción.
- Las mensuales se materializan de forma idempotente hasta el horizonte vigente.
- No asumir que el job local está ejecutándose en un entorno desplegado.

### Edición y papelera

- `solo` afecta una ocurrencia.
- `futuras` afecta la seleccionada y las posteriores de su serie.
- Editar futuras revalida todas las versiones y sincroniza la plantilla.
- Eliminar usa `deleted_at`; restaurar revierte el soft-delete.
- El alcance `futuras` no aplica a settlements.
- Un período cerrado bloquea editar, eliminar, restaurar y crear (bug real corregido 15-sep-26, auditoría cruzada: la creación —gasto directo, recurrencia y el paso de compartir un movimiento aceptado— no chequeaba `existe_cierre_activo`, solo edición/archivado/restauración lo hacían; la deuda entraba al ledger pero nunca se reflejaba en el cierre ya hecho). `existe_cierre_activo` acepta una lista de períodos (`period = ANY`): compartir una serie en cuotas/recurrente chequea todos sus períodos en un solo viaje, no uno por cuota (~0,7 s c/u cross-region, 28-nov-26). **Excepción, 11-dic-26 (decisión de Martin):** compartir un movimiento aceptado (`compartir_movimiento_pendiente`) ya no da 409 si su período está cerrado. Va al primer período posterior al último cierre (`periodo_destino_ajuste`) con "(de <mes>)" en la descripción, o la serie arranca ahí. El mes cerrado nunca se reabre.

### Liquidaciones e idempotencia

- Los pagos se aplican FIFO al período abierto más antiguo de la misma contraparte y moneda.
- Un excedente requiere confirmación explícita.
- El excedente confirmado produce saldo a favor.
- Una liquidación multiparte es una sola intención transaccional.
- Toda liquidación requiere una clave de idempotencia.
- Reintentar la misma intención conserva la clave; cambiar el payload requiere otra.

### Cierres y reversión

- No se cierran períodos futuros.
- No es obligatorio liquidar antes de cerrar.
- Cualquier saldo neto no nulo se traslada al período siguiente preservando su dirección económica; carry no es sinónimo universal de saldo a favor.
- Cierre y carry se crean atómicamente.
- Sólo puede existir un cierre activo por par, período y moneda.
- Revertir conserva la fila del cierre y manda el carry asociado a papelera.
- El carry (`origen="saldo_favor"`) y el `saldo_inicial` no se editan, borran ni restauran por `/api/ledger/gastos/*`: `_proteger_saldo_inicial` responde 422 y Compartido oculta Editar/Borrar (`esProtegido`). Antes del 19-nov-26 el carry se podía borrar porque el mes siguiente sigue abierto; la única vía es reabrir el cierre.
- (8-dic-26) Un movimiento aceptado EN CUOTAS desde Registros deja el `source_ref` (`movimiento:<id>`) solo en `shared_recurrences`; sus ocurrencias no lo llevan. `editar_gasto_por_source_ref` no las encuentra y `sincronizar_gasto_manual` caía a `compartir_movimiento_pendiente` (único): creaba un gasto suelto que duplicaba la deuda (bug real: una cuota de sep-26 contada dos veces, ya mandada a papelera con `source_ref` sufijado `:duplicado-serie-8dic26`). Ahora `shared_ledger_pg._sincronizar_serie` (vía `serie_por_source_ref`, que devuelve `primera_activa`/`primera_borrada` contando solo cuotas de períodos ABIERTOS) aplica lo de Movimientos a la serie con las mismas operaciones "esta y las siguientes" de Compartido: papelera/restaurar -> `marcar_papelera_gastos_futuros`/`restaurar_gastos_futuros`; dejar de compartir -> papelera de las abiertas; volver a compartir -> restaura el último lote (no crea deuda nueva); cambiar el reparto -> `editar_gastos_futuros` desde la primera abierta. Las cuotas de meses cerrados nunca se tocan. Cambiar el monto o pasar a otra persona sigue siendo 409 con mensaje claro ("editalo desde Compartido").
- (9-oct-26) Compartir POR PRIMERA VEZ un gasto de tarjeta ya aceptado (`PATCH /api/gastos/{fila}/compartido`, `gastos.py::_actualizar_compartido_pg`): `occurred_on` de las fuentes en `FUENTES_CON_MES_DE_RESUMEN` es el mes del RESUMEN, no el consumo. `_fecha_real_del_consumo` lee `fecha_real` de `detected_movements` (source_ref `detected:<id>`) y se la pasa a `sincronizar_gasto_manual`, igual que `aceptar_movimiento`; sin fecha real (PDF, carga vieja) cae a `occurred_on`. Antes la deuda caía en el mes del resumen.
- (24-nov-26) Movimientos no ofrecía "+ Compartir" en las filas de Tarjeta (`GASTOS TC`, fuentes `gastos_tc`/`sheets_gastos_tc`), aunque el endpoint de arriba ya las contemplaba; Manual y Mail sí lo tenían. Martin cargó un consumo de Visa como solo suyo, no pudo compartirlo y lo mandó a papelera para re-subir el PDF, que no lo vuelve a ofrecer (mismo archivo = mismo job, y el movimiento ya está `CARGADO`). Ahora `MovimientosTab` pasa `permitirCompartido` a esa rama y usa el mismo `PATCH /api/gastos/{id}/compartido`. Ojo: las filas que el PDF resolvió solas contra un mail tienen `source_ref` `pdf:<external_ref>`, así que `_fecha_real_del_consumo` devuelve None y la deuda nueva queda en `occurred_on` (mes del resumen), no en la fecha real del consumo.
- `revertir_cierre` toma primero el mutex de grupo (`_bloquear_grupo`); `set_request_context` y el `FOR UPDATE` permanecen en statements separados por RLS. Toda escritura real de `shared_expenses`/`shared_recurrences` sigue el mismo patrón, sin excepción por ser "solo un método por source_ref" -- `editar_gasto_por_source_ref`/`marcar_papelera_gasto_por_source_ref`/`restaurar_gasto_por_source_ref` (usados por `sincronizar_gasto_manual`, 23-sep-26) también toman `_bloquear_grupo` desde que dejaron de ser dead code sin caller y pasaron a ser el camino real de edición/papelera desde Movimientos. Desde el 24-sep-26 las 3 revalidan el cierre de período DENTRO de esa misma transacción/mutex (`_gasto_abierto_por_source_ref`, levanta `PeriodoCerradoConcurrente`) -- antes sólo se chequeaba una vez en `sincronizar_gasto_manual`, afuera del mutex, dejando una ventana de carrera con un cierre concurrente.
- `/deshacer` no es la reversión universal del ledger; sólo integra el flujo específico que creó `ledger_mov_pg`.

## Router

- UI, routing, estado React y tests Vitest:
  `webapp-frontend`.
- Migraciones, RLS, backfills, reconciliación de datos o estado real del esquema:
  `fincheck-supabase-migration`.
- Pagos personales y de tarjetas:
  `pagos-sistema`.
- Arquitectura transversal o límites entre procesos:
  `fincheck-arquitectura`.
- Undo global:
  `deshacer-sistema`, distinguiendo la integración específica `ledger_mov_pg`.
- Scheduler:
  `scheduler-cierres` sólo para wiring o ejecución del job; la semántica de materialización y recuperación del ledger permanece aquí.

No dirigir ninguna tarea operativa a Splitwise.

## Checklist de impacto

1. Identificar caller, actor, grupo y store.
2. Confirmar identidad, período, moneda, signo y participantes.
3. Revisar transacción, idempotencia, versión y política de borrado.
4. Buscar impacto en recurrencia, ocurrencias futuras, cierre y carry.
5. Si el flujo puede fallar después de la escritura personal, revisar `CARGADO_SIN_LEDGER` y su recuperación sin repetir esa escritura.
6. Verificar el método de `api.js` y el caller frontend.
7. Revisar migraciones definidas sin asumir que están aplicadas.
8. Ejecutar primero tests puros y del store.
9. Ejecutar después router, frontend y suite relevante.
10. Separar inspección estática, tests, migraciones aplicadas y datos reales.
