# Contratos actuales del ledger compartido

## Alcance

Este documento describe contratos funcionales y técnicos verificables en el checkout actual.

Distinguir siempre:

- Código presente en el checkout.
- Esquema esperado por el código.
- Migraciones definidas en `db/migrations/`.
- Migraciones efectivamente aplicadas.
- Wiring versionado de jobs.
- Procesos efectivamente activos.
- Revisión desplegada.
- Comportamiento y datos reales de producción.

La presencia de una migración o un job no demuestra que haya sido aplicado o esté ejecutándose.

## Clasificación de componentes

### Ledger autoritativo del checkout

El camino principal de `/api/ledger` es:

1. `webapp/backend/main.py` registra el router.
2. `webapp/backend/shared_ledger_pg.py` valida identidad, permisos y contratos HTTP.
3. `services/shared_ledger_db.py::SharedLedgerStore` persiste en Postgres.
4. `finance/split_ledger.py` calcula splits, saldos y distribución de pagos.
5. `finance/ledger_periodos.py` resuelve períodos, cuotas y ocurrencias.

En todo ese camino la identidad funcional es `user_id` (UUID). Los dicts que
entran al motor, las claves de participantes y saldos, y los pares usados por
los cierres no deben convertirse a nombres. `shared_ledger_pg.py` resuelve el
nombre visible recién al preparar la respuesta para el frontend.

Los componentes visuales consumen ese contrato mediante:

- `webapp/frontend/src/lib/api.js`.
- `webapp/frontend/src/compartido/`.
- Callers transversales puntuales en `webapp/frontend/src/personal/`.

### Recuperación residual vigente

`CARGADO_SIN_LEDGER` representa una escritura personal completada cuyo alta posterior en el ledger no pudo completarse.

El checkout conserva:

- La asignación de `CARGADO_SIN_LEDGER` en `webapp/backend/main.py`.
- El payload de recuperación en `detected_movements.ledger_pending`.
- `GET /api/movimientos-pendientes-ledger`.
- `POST /api/movimientos-pendientes/{id_mov}/reintentar-ledger`.
- `LedgerPendientesBanner` en `webapp/frontend/src/personal/Registros.jsx`,
  que expone el botón manual `Reintentar`.

Este mecanismo es vigente mientras el flujo pueda completar la persistencia personal y fallar después en el ledger.

No es:

- El motor principal de `/api/ledger`.
- La fuente autoritativa de saldos.
- Una transacción atómica entre persistencia personal y ledger.
- Autorización para repetir la escritura personal.
- Un job automático de reconciliación.

El reintento manual vuelve a ejecutar solamente `compartir_movimiento_pendiente`
con el `source_ref` persistido. Nunca repite la escritura personal. Si funciona,
el movimiento pasa a `CARGADO`; si falla, conserva `CARGADO_SIN_LEDGER` y su
payload para permitir otro intento.

Sólo puede retirarse si una tarea futura demuestra que:

- El alta personal y el alta del ledger son atómicas; o
- Existe otro mecanismo durable e idempotente que represente y recupere el fallo parcial sin duplicar la escritura personal.

### Compatibilidad legacy

El checkout conserva módulos y ramas que permiten:

- Reconocer cambios antiguos.
- Recuperar estados parciales.
- Correlacionar escrituras anteriores.
- Mantener compatibilidad durante la transición.

Su existencia no los convierte en fuente de verdad ni motor principal.

`services/ledger.py` y su reconciliador automático pertenecen al historial:
fueron retirados del checkout y no tienen un caller operativo actual.

### Código histórico sin caller operativo

Una ruta o símbolo sólo debe clasificarse como histórico sin caller después de una búsqueda dirigida desde entrypoints actuales.

Ejemplos ya retirados del contrato `/api/ledger`:

- `webapp/backend/ledger.py`.
- Endpoints de importación o conciliación de Splitwise.
- Handlers interactivos antiguos que ya no existen en el checkout.

Splitwise aparece únicamente como residuo histórico o deuda técnica. No es integración, fuente, fallback ni subsistema del ledger actual.

## Identidad, actor y pertenencia

### UUID

Los registros principales usan identidad durable de Postgres:

- Gasto compartido.
- Liquidación.
- Recurrencia.
- Cierre.

El frontend debe tratar esos IDs como valores opacos. No convertirlos a números ni inferir una posición física.

### Grupo y actor

Cada operación del store establece contexto de request con el usuario autenticado.

El router resuelve:

- `user_id`.
- Grupo bilateral aplicable.
- Nombre visible por usuario.
- Contraparte seleccionada.

La identidad económica no debe derivarse únicamente de un nombre enviado por el cliente. El nombre se resuelve dentro del grupo autorizado.

Las migraciones definidas incluyen validación de integrantes y RLS, pero antes de atribuir esas protecciones a una base real se debe comprobar que estén aplicadas.

### `source_ref`

`source_ref` correlaciona una fila Postgres con una intención o registro externo estable.

Usos actuales incluyen:

- Evitar duplicar un gasto compartido al reintentar un productor externo.
- Encontrar una fila creada por una etapa de compatibilidad.
- Identificar materializaciones determinísticas.

No reemplaza al UUID.

Una misma `source_ref` dentro del grupo representa la misma intención. Reintentar no debe crear otra deuda.

### `recurrence_id` y `occurrence_n`

Una ocurrencia recurrente conserva:

- UUID propio como expense.
- `recurrence_id` de la plantilla.
- `occurrence_n` dentro de la serie.
- Período materializado.
- Total de ocurrencias cuando la serie es fija.

La combinación `recurrence_id` y `occurrence_n` protege la identidad estructural de la ocurrencia. La migración que define su índice único puede estar presente sin estar aplicada; verificar el esquema real antes de depender operacionalmente de ella.

### Versión

`shared_expenses.version` implementa concurrencia optimista.

Al editar:

- El cliente devuelve la versión observada.
- El store actualiza sólo si coincide.
- La versión se incrementa.
- Una discrepancia produce conflicto.
- Una edición de futuras comprueba las versiones de todas las ocurrencias afectadas antes de escribir.

No eliminar el control de versión para resolver un conflicto visual. Primero volver a leer el estado vigente y preservar la intención del usuario.

## Participantes y splits

El modelo funcional actual es bilateral:

- Pagador.
- Una contraparte.
- Ambos incluidos como participantes.

Todos deben ser integrantes activos del grupo.

Modos de división:

- `igual`.
- `exacto`.
- `porcentaje`.

Reglas:

- El importe debe ser positivo.
- La moneda admitida por el motor actual es ARS o USD.
- No se repiten participantes.
- El pagador debe participar.
- Ninguna parte puede ser negativa.
- En modo exacto, ninguna parte puede superar el total y la suma debe cerrar al centavo.
- En modo porcentaje, ninguna parte puede superar 100 y la suma debe ser 100%.
- En modo igual o porcentaje, el remanente de redondeo se asigna al pagador.

`finance/split_ledger.py` usa `Decimal` y cuantiza a centavos. Los `float` de los bordes HTTP no deben convertirse en la base de un cálculo financiero paralelo.

Evidencia principal:

- `finance/split_ledger.py::compute_shares`.
- `finance/split_ledger.py::validar_gasto`.
- `webapp/backend/shared_ledger_pg.py::_splits_por_user_id`.
- `tests/test_split_ledger.py`.
- Casos de creación y edición en `tests/test_shared_ledger_pg.py`.

## Saldos y deuda

### Perspectiva

`calc_balances_persona` devuelve saldos desde la perspectiva de la persona consultada:

- Positivo: la contraparte le debe a esa persona.
- Negativo: esa persona le debe a la contraparte.

No trasladar esta convención a otro endpoint sin verificar su contrato. Algunos nombres residuales fuera de `/api/ledger` pueden invertir el signo por compatibilidad histórica.

### Bilateralidad

El motor:

- Ignora movimientos entre terceros.
- Mantiene saldos separados por contraparte.
- Mantiene monedas separadas.
- No simplifica una deuda mediante terceros.

Una deuda de A con B no debe cancelarse por una relación de B con C.

### Movimientos activos

Sólo los movimientos activos afectan el saldo:

- Expense con `deleted_at` nulo.
- Settlement con `deleted_at` nulo.
- Ocurrencias no enviadas a papelera.

La papelera preserva el registro pero lo excluye del cálculo.

### Deuda por período

`resumen_periodos_persona` agrupa movimientos por período y reutiliza el mismo motor bilateral.

Cada fila combina:

- Período.
- Moneda.
- Contraparte.
- Saldo.
- Estado de cierre.

Un cierre activo marca el período como cerrado. Un cierre revertido deja de cerrarlo sin borrar la historia del cierre.

## Períodos

### Formato

El formato funcional es `mmm-aa`.

Las funciones actuales:

- Parsean el período.
- Suman meses.
- Cruzan años.
- Obtienen una fecha representativa dentro del período.
- Ordenan períodos cronológicamente.

No usar orden alfabético para comparar períodos.

### Semántica por productor

No existe una equivalencia universal entre:

- Fecha real del gasto.
- Mes de resumen de tarjeta.
- Período de deuda.
- Fecha de pago.
- Inicio de recurrencia.

Seguir el caller concreto.

Casos actuales:

- Un gasto directo creado por `/api/ledger/gastos` obtiene su período del mes de la fecha enviada.
- Un gasto único compartido desde Registros usa la fecha real del movimiento cuando existe.
- Si no existe una fecha real utilizable, el flujo usa el período seleccionado como respaldo.
- Una recurrencia aceptada desde Registros comienza en el mes seleccionado, no en una fecha histórica del evento detectado.
- Una recurrencia creada desde Compartido usa `mes_inicio`.
- Una liquidación se divide entre los períodos de deuda a los que se aplica.
- Un remanente confirmado sin deuda abierta conocida usa el período actual definido por el caller.
- Un cierre usa el período solicitado.

No usar comentarios históricos de una migración para reemplazar el comportamiento actual de estos callers.

### Compatibilidad de períodos anteriores

`finance/ledger_periodos.py` conserva normalización para valores históricos no textuales y fallbacks de compatibilidad.

Eso no autoriza a productores nuevos a persistir períodos inválidos. Los nuevos contratos deben producir el formato vigente explícitamente.

Evidencia principal:

- `finance/ledger_periodos.py`.
- Creación, liquidación y cierre en `shared_ledger_pg.py`.
- Flujo de aceptación en `webapp/backend/main.py`.
- `tests/test_ledger_periodos.py`.
- Casos de Registros en `tests/test_webapp_backend.py`.

## Recurrencias y cuotas

### Tipos

Tipos vigentes:

- `fija`.
- `mensual`.

Un gasto único no necesita plantilla de recurrencia.

### Recurrencia fija

Requiere una cantidad positiva.

El importe puede significar:

- Valor de cada cuota.
- Total a dividir entre cuotas.

Cuando es total:

- Se cuantiza a centavos.
- Se calcula un importe base.
- La última cuota absorbe la diferencia para que la suma coincida exactamente.

La descripción puede incorporar la posición y el total de la cuota, pero la identidad no depende del texto.

### Recurrencia mensual

Una mensual no tiene cantidad total.

La plantilla debe conservar lo necesario para futuras materializaciones:

- Descripción.
- Categoría.
- Moneda.
- Pagador.
- Participantes.
- Modo y splits.
- Importe.
- Tipo de importe.
- Período inicial.
- Estado de archivado.

Las columnas esperadas por el materializador están definidas por las migraciones actuales. Verificar su aplicación antes de operar una base real.

### Creación atómica

`SharedLedgerStore.crear_recurrencia_con_gastos` crea:

- Plantilla.
- Ocurrencias iniciales.
- Participantes de cada ocurrencia.

La operación usa una transacción. Si falla una ocurrencia, no debe quedar una serie parcial.

Evidencia:

- `services/shared_ledger_db.py::crear_recurrencia_con_gastos`.
- `webapp/backend/shared_ledger_pg.py::ledger_crear_recurrencia`.
- `test_crear_recurrencia_con_gastos_revierte_todo_si_falla_una_ocurrencia`.
- `TestCrearRecurrencia` en `tests/test_shared_ledger_pg.py`.

## Materialización mensual

`SharedLedgerStore.materializar_proximas_recurrencias` materializa series mensuales activas.

Contrato actual:

- El horizonte por defecto llega al mes siguiente.
- La transacción toma primero, en orden estable, el lock de cada grupo con
  recurrencias activas antes de leer plantillas o movimientos.
- La plantilla se bloquea durante la decisión.
- Se obtiene la última `occurrence_n`.
- Se intenta crear la siguiente.
- Cada ejecución crea como máximo una ocurrencia pendiente por serie.
- Si una serie quedó atrasada varios meses, necesita sucesivas ejecuciones para alcanzar el horizonte.
- Una serie archivada no genera.
- Una serie fija agotada no genera.
- Una plantilla histórica sin definición completa se omite.
- La unicidad estructural evita duplicación concurrente o consecutiva.

### Wiring del scheduler

Corregido (11-oct-26, hallazgo de auditoría): el caller vigente en el checkout
NO es el proceso local -- es el endpoint autenticado
`POST /api/cron/materializar-recurrencias`
(`webapp/backend/cron.py::cron_materializar_recurrencias`, gate
`X-Cron-Secret`), que llama a `_cron_scheduler.materializar_recurrencias_job()`.
Según la memoria de la migración a Cloud Run, lo dispara GitHub Actions
(`.github/workflows/cron-materializar-recurrencias.yml`, frecuencia diaria)
contra Cloud Run, no Cloud Scheduler ni el proceso local.

`services/scheduler.py::SchedulerService` también registra
`materializar_recurrencias_job` cuando dispone de un `SharedLedgerStore`, pero
`SchedulerService.start()` no se llama desde ningún lado del checkout actual
-- el único `scheduler.start()` real (`main.py`, dentro de `main()`) es un
`AsyncIOScheduler` aparte que solo registra `mp_watcher.chequear_nuevos` (el
fallback MP legacy), nada de recurrencias. El wiring de `SchedulerService`
sigue vivo únicamente para los tests (`tests/test_cron_endpoints.py`) y como
ruta de vuelta si algún día se necesitara un scheduler local de nuevo -- ante
una recurrencia detenida, revisar el endpoint de cron/GitHub Actions, no el
proceso local.

Ninguno de los dos caminos demuestra:

- Que el job esté activo (el workflow de GitHub Actions de `tu-usuario/tu-repo`
  no deshabilitado; en `tu-usuario/tu-repo` Actions está apagado a propósito).
- Que la revisión desplegada en Cloud Run contenga este wiring.
- Que las migraciones necesarias estén aplicadas.
- Que no existan series atrasadas.

Para diagnosticar materialización real se necesita evidencia específica del proceso, esquema y datos autorizados.

Evidencia:

- `services/shared_ledger_db.py::materializar_proximas_recurrencias`.
- `services/scheduler.py::materializar_recurrencias_job`.
- `tests/test_shared_ledger_db.py::TestMaterializarProximasRecurrencias`.
- `tests/test_scheduler_wiring.py`.

## Edición de ocurrencias

### Alcance `solo`

Edita únicamente el expense seleccionado.

Requiere:

- Identidad válida.
- Participación en el grupo.
- Versión esperada.
- Período no cerrado.
- Gasto no protegido.

Los participantes persistidos se reemplazan dentro de la misma transacción que el expense.

### Alcance `futuras`

Aplica cuando el expense pertenece a una recurrencia.

El store:

- Selecciona la ocurrencia elegida y posteriores.
- Bloquea las filas afectadas.
- Compara todas sus versiones.
- Conserva la separación mensual.
- Desplaza fechas y períodos según el cambio de la ocurrencia elegida.
- Actualiza contenido y splits.
- Sincroniza la plantilla que alimenta materializaciones posteriores.

No actualizar sólo las ocurrencias existentes dejando la plantilla anterior: la próxima materialización reintroduciría datos obsoletos.

Un conflicto en cualquiera de las futuras debe impedir la escritura completa.

### Período cerrado

Si existe un cierre activo aplicable al grupo, período y moneda, editar responde conflicto.

No se debe evitar este control cambiando el período en el frontend antes de que el backend valide la fila original.

**Crear también responde conflicto** (corregido 15-sep-26, auditoría cruzada — antes solo editar/eliminar/restaurar lo chequeaban; un gasto único, una recurrencia completa o el paso de compartir un movimiento aceptado podían insertarse en un período ya cerrado, con la deuda entrando al ledger sin reflejarse nunca en el cierre ya hecho). Una recurrencia valida TODOS los períodos de sus ocurrencias antes de insertar nada — si cualquiera está cerrado, aborta completa.

Evidencia:

- `shared_ledger_pg.py::ledger_editar`.
- `shared_ledger_pg.py::ledger_crear_gasto`, `compartir_movimiento_pendiente`.
- `SharedLedgerStore.editar_gasto`.
- `SharedLedgerStore.editar_gastos_futuros`.
- `TestEditarGasto`, `TestCrearGasto::test_periodo_con_cierre_activo_da_409`, `TestCompartirMovimientoPendiente` en `tests/test_shared_ledger_pg.py`.
- Tests de versión y plantilla en `tests/test_shared_ledger_db.py`.

## Soft-delete y restauración

### Expenses

Eliminar un expense asigna `deleted_at`.

Restaurar revierte ese estado.

### Settlements

Los pagos tienen su propio soft-delete en `shared_settlements`.

Un settlement:

- Puede enviarse a papelera.
- Puede restaurarse.
- No admite alcance `futuras`.

### Ocurrencias futuras

Eliminar `futuras`:

- Marca la ocurrencia seleccionada y posteriores.
- Puede archivar la plantilla para impedir nuevas materializaciones.

Restaurar `futuras`:

- Recupera el lote asociado a la misma operación de borrado.
- Reactiva la serie cuando corresponde.

La restauración por lote depende de la identidad temporal exacta de la operación de soft-delete. No sustituirla por “todas las filas borradas de la serie”.

### Restricciones

No se puede:

- Mutar un saldo inicial protegido.
- Eliminar o restaurar dentro de un período cerrado.
- Aplicar `futuras` a un pago.
- Operar sobre un movimiento de otro grupo.

Evidencia:

- Endpoints de eliminar y restaurar en `shared_ledger_pg.py`.
- Métodos de papelera en `SharedLedgerStore`.
- `TestEliminarRestaurar` en `tests/test_shared_ledger_pg.py`.
- Tests de lotes futuros y settlements en `tests/test_shared_ledger_db.py`.

## Pagos y liquidaciones

### Dirección

Una liquidación expresa:

- Quién paga.
- A quién paga.
- Importe.
- Moneda.
- Fecha.
- Clave de idempotencia.

Pagador y receptor deben ser distintos, integrantes activos y parte de la relación autorizada.

### Distribución FIFO

El router obtiene los períodos abiertos para la misma contraparte y moneda.

`repartir_por_periodo`:

- Ordena desde el período más antiguo.
- Aplica primero a deuda positiva.
- Saltea períodos con saldo negativo.
- Divide una liquidación entre varios períodos si es necesario.
- Conserva centavos.
- Deja un remanente sin período asignado cuando supera la deuda conocida.

Cada parte se persiste como settlement con su período real.

### Excedente

Si el importe supera la deuda abierta:

- Sin confirmación: conflicto.
- Con confirmación: se acepta la intención.
- El remanente genera un crédito económico a favor del pagador.

No presentar ese resultado como error de redondeo ni descartarlo.

### Atomicidad

Las partes de una liquidación se crean en una transacción.

Si falla una parte:

- No debe quedar la primera parte persistida.
- El reintento debe conservar la misma intención idempotente.

Evidencia:

- `finance/split_ledger.py::repartir_por_periodo`.
- `shared_ledger_pg.py::ledger_liquidar`.
- `SharedLedgerStore.crear_settlements`.
- `TestRepartirPorPeriodo`.
- `TestLiquidar`.
- Tests transaccionales de `tests/test_shared_ledger_db.py`.

## Idempotencia de liquidaciones

Toda liquidación requiere `idempotency_key`.

Una intención multiparte conserva:

- Una clave común.
- Un índice de parte.
- Dirección.
- Importe total.
- Moneda.
- Fecha.

Comportamiento:

- Reintentar exactamente el mismo pago devuelve el resultado existente.
- Reutilizar la clave con otro payload produce conflicto.
- El cliente conserva la clave después de un fallo.
- El cliente genera otra clave después de un éxito.

No generar una clave nueva automáticamente ante un resultado incierto: podría duplicar el pago.

El índice y las columnas esperadas se definen en una migración versionada. Antes de confiar en su protección en una base real, comprobar que la migración esté aplicada.

Evidencia:

- `SharedLedgerStore._validar_pago_idempotente`.
- `SharedLedgerStore.obtener_pago_idempotente`.
- `SharedLedgerStore.crear_settlements`.
- `shared_ledger_pg.py::ledger_liquidar`.
- `webapp/frontend/src/lib/api.js::ledgerLiquidar`.
- Tests del store, router y cliente HTTP.

## Cierres y carry

### Precondiciones

Un cierre se identifica por:

- Grupo.
- Par bilateral.
- Período.
- Moneda.

Reglas:

- No se cierra un período futuro.
- Debe existir al menos un gasto del período.
- No es obligatorio liquidar antes.
- No puede existir otro cierre activo para la misma clave.
- El período siguiente (destino del carry) no puede tener ya un cierre activo propio: cerrar fuera de orden cronológico se rechaza con 409 en vez de insertar el carry en un cierre ya persistido (hallazgo de auditoría, 17-sep-26; `CierrePeriodoSiguienteCerrado`).

### Saldo trasladado

El store calcula el saldo neto del período usando el mismo cursor y el
snapshot obtenido después de tomar el lock del grupo.

Si el saldo neto no es cero:

- Determina quién queda como pagador y quién como deudor.
- Crea un expense de carry en el período siguiente.
- Preserva la dirección económica.
- Vincula el carry al cierre.

Carry no es sinónimo universal de “saldo a favor”. Puede representar cualquier saldo neto pendiente trasladado, según su dirección.

### Atomicidad

`crear_cierre_con_carry` persiste carry y cierre en una transacción.

Las altas de gastos, recurrencias con ocurrencias, liquidaciones, cierres y la
reversión de cierres toman primero un lock `FOR UPDATE` sobre el grupo. El
`lock_timeout` evita esperas indefinidas y los endpoints interactivos lo
traducen a HTTP 503. Así, un pago o gasto que esperaba el lock vuelve a validar
el estado ya confirmado por el cierre antes de completar su transacción.

Antes de insertar el carry, valida que su período destino no tenga ya un cierre activo (mismo grupo/moneda) -- si lo tiene, aborta con `CierrePeriodoSiguienteCerrado` sin insertar nada. Antes del 17-sep-26 esta validación no existía: el carry se insertaba directo con `INSERT INTO shared_expenses`, sin pasar por el chequeo que sí tienen los gastos manuales (`_lanzar_si_periodo_cerro_gasto`) -- cerrar meses fuera de orden podía inyectar plata en un período ya cerrado sin que su `net_amount` ya persistido la reflejara, y sin ningún error.

Si el cierre falla:

- El carry no debe quedar suelto.

**Lado del pago (18-sep-26, auditoría cruzada):** `ledger_liquidar` puede repartir un excedente hacia `periodo_actual()` sin que ese período aparezca en `periodos_abiertos` (no tenía deuda registrada). El router conserva el chequeo temprano y `crear_settlements` vuelve a validar cierres dentro de la transacción. El lock de grupo compartido con `crear_cierre_con_carry` cierra la ventana entre esa validación y el commit.

La unicidad del cierre activo se espera del índice definido para grupo, par, período y moneda. Verificar su presencia antes de atribuir esa garantía a una base desplegada.

### Efecto de un cierre

Un cierre activo:

- Marca el período como cerrado en el resumen.
- Impide editar.
- Impide eliminar.
- Impide restaurar.

Los movimientos originales permanecen en su período. El carry representa el saldo trasladado, no una reasignación destructiva de cada concepto.

### Reversión

Revertir un cierre:

- Asigna `reverted_at` y actor.
- Conserva la fila del cierre.
- Manda el carry asociado a papelera.
- Ejecuta ambos cambios en una transacción.
- Libera la clave funcional para un cierre posterior.
- Si el cierre tiene carry y el período siguiente (donde vive el carry) ya tiene un cierre activo, se rechaza con 409 (`CierrePeriodoSiguienteCerrado`) y no cambia nada: hay que reabrir en orden cronológico inverso. Simétrico al chequeo de creación (auditoría 8-nov-26).
- En Hoy ("Gastos recurrentes detenidos", `DashboardParaHoy.jsx`), ese 409 no termina en un toast: el mismo diálogo pasa a ofrecer "Reabrir {mes siguiente}" con su propia confirmación; tras reabrirlo, el usuario reabre el mes original. Nunca en cascada automática (auditoría 9-nov-26). El frontend detecta el caso por status 409 + texto "mes siguiente" del detail.

Evidencia:

- Endpoints de cierre en `shared_ledger_pg.py`.
- Métodos de cierre en `SharedLedgerStore`.
- Migración de atomicidad.
- `TestCierresAtomicos`.
- Tests de rollback en `tests/test_shared_ledger_db.py`.

## Actividad y reversión visible

`GET /api/ledger/actividad` construye una vista desde el estado actual de:

- Expenses.
- Settlements.
- Cierres.

No es un journal inmutable completo.

Consecuencias:

- Una alta activa puede ofrecer papelera.
- Una alta ya eliminada no es revertible.
- Un cierre activo puede ofrecer reversión.
- Un cierre revertido se muestra con su estado actual y no vuelve a ser revertible.
- Editar un gasto no genera necesariamente un evento separado en esta vista.

No presentar “Actividad reciente” como auditoría exhaustiva.

Para cambiar auditoría durable, revisar las migraciones y la skill Postgres aplicable.

## `/deshacer` y `ledger_mov_pg`

El flujo de aceptar un movimiento detectado puede crear:

- La persistencia personal.
- Un expense o recurrencia del ledger.
- Entradas agrupadas en la pila global de cambios.

Cuando se creó efectivamente una nueva entrada de ledger, `webapp/backend/main.py` registra un cambio `ledger_mov_pg`.

`services/undo.py`:

- Envía a papelera el expense único; o
- Envía a papelera las ocurrencias futuras si la acción creó una recurrencia.

Límites:

- No es el undo universal de Compartido.
- No revierte cualquier liquidación o cierre.
- No debe crear una entrada de undo cuando el alta fue un reintento idempotente que no insertó nada nuevo.
- La rama histórica `ledger_mov` no define el comportamiento del ledger Postgres actual.

Evidencia:

- `webapp/backend/main.py`.
- `services/undo.py`.
- `tests/test_deshacer_ledger_pg.py`.
- Casos de aceptación en `tests/test_webapp_backend.py`.

## Recuperación `CARGADO_SIN_LEDGER`

### Problema representado

El flujo de aceptación no es una única transacción entre toda la persistencia personal y el ledger.

Puede ocurrir:

1. La escritura personal se completa.
2. El alta compartida falla.
3. Repetir la aceptación completa duplicaría o alteraría la escritura ya terminada.

El estado `CARGADO_SIN_LEDGER` representa esa situación parcial.

### Regla de recuperación

La recuperación debe:

- No repetir la escritura personal.
- Conservar una identidad estable para el alta compartida.
- Detectar si la entrada ya existe.
- Reintentar sólo la parte faltante.
- Mantener visible el pendiente si vuelve a fallar.
- Ser idempotente entre ejecuciones.

### Implementación vigente

`LedgerPendientesBanner`, definido en
`webapp/frontend/src/personal/Registros.jsx` y renderizado desde
`Dashboard.jsx`, consulta `GET /api/movimientos-pendientes-ledger`.

Para cada pendiente muestra un botón `Reintentar`. Ese botón llama a
`POST /api/movimientos-pendientes/{id_mov}/reintentar-ledger`.

El endpoint:

1. Lee el movimiento y exige estado `CARGADO_SIN_LEDGER`.
2. Valida que el payload de `ledger_pending` esté completo.
3. Llama solamente a `compartir_movimiento_pendiente`, usando el
   `source_ref` guardado como identidad idempotente.
4. Si el alta compartida funciona, cambia el estado a `CARGADO` y limpia el
   pendiente mediante la actualización del movimiento.
5. Si el reintento falla, devuelve el error y deja intactos el estado y el
   payload.

No hay un job automático de reconciliación en el checkout actual.

El repositorio demuestra la existencia del flujo manual. No demuestra:

- Que exista un payload recuperable para cada fallo.
- Que no haya pendientes.
- Que un reintento haya convergido con Postgres en producción.

## Callers frontend

### Compartido

`webapp/frontend/src/compartido/CompartidoCard.jsx` consume:

- Lectura del ledger.
- Relaciones e integrantes.
- Alta y edición.
- Recurrencias.
- Liquidaciones.
- Cierres y reversión.
- Papelera y restauración.
- Actividad.

Las decisiones visuales permanecen en `webapp-frontend`. Esta referencia sólo gobierna el contrato financiero.

### Registros

`webapp/frontend/src/personal/Registros.jsx` usa las relaciones del ledger para permitir compartir un movimiento detectado.

La creación efectiva ocurre en el backend al aceptar el movimiento.

Cambios en este flujo deben revisar:

- Escritura personal.
- Alta del ledger.
- `source_ref`.
- Estado parcial.
- Undo agrupado.
- Reconciliación residual.

### Pagos

`webapp/frontend/src/personal/Pagos.jsx` contiene un caller de `ledgerLiquidar`.

Aunque el componente esté dentro de `personal/`, la operación sigue creando un settlement del ledger. Su lógica de deuda, período, excedente e idempotencia pertenece a esta skill.

Otros nombres residuales de Splitwise en `personal/` son deuda técnica y no contratos a preservar.

## Matriz de verificación

Cambios en splits o saldos:

- `tests/test_split_ledger.py`.
- Casos de lectura en `tests/test_shared_ledger_pg.py`.

Cambios en períodos o cuotas:

- `tests/test_ledger_periodos.py`.
- Casos de recurrencias y liquidaciones.

Cambios en store o transacciones:

- `tests/test_shared_ledger_db.py`.

Cambios en contratos HTTP:

- `tests/test_shared_ledger_pg.py`.
- Caller de `src/lib/api.js`.
- Test frontend aplicable.

Cambios en aceptación desde Registros:

- Casos aplicables de `tests/test_webapp_backend.py`.
- `tests/test_deshacer_ledger_pg.py`.
- Tests Vitest de Registros.

Cambios en materialización:

- `TestMaterializarProximasRecurrencias`.
- `tests/test_scheduler_wiring.py`.

Cambios visuales:

- Tests colocados en `src/compartido/`.
- Casos aplicables de `App.test.jsx`.
- Skill `webapp-frontend`.

Los nombres de tests son rutas de evidencia, no prueba de ejecución en esta auditoría. Registrar por separado:

- Inspección estática.
- Tests ejecutados.
- Esquema comprobado.
- Datos reales verificados.
- Estado de despliegue.
