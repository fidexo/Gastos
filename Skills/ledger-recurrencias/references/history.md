# Antecedentes de restricciones vigentes

Este documento conserva únicamente antecedentes que explican límites todavía vigentes del ledger compartido.

No demuestra que una migración esté aplicada, que un job esté activo ni que el checkout coincida con la revisión desplegada.

## Corte al router Postgres

### Restricción vigente

El router operativo de `/api/ledger` es `webapp/backend/shared_ledger_pg.py` y su persistencia principal se delega a `SharedLedgerStore`.

Las implementaciones anteriores no deben convertirse en fallback silencioso.

### Antecedente mínimo

El ledger atravesó una transición desde una persistencia anterior hacia las tablas Postgres. Durante esa transición coexistieron routers, mirrors, reconciliadores y nombres de compatibilidad.

Parte de ese código permanece para recuperación o lectura histórica, pero el router registrado actualmente en `webapp/backend/main.py` es el router Postgres.

### Consecuencia actual

Para cambiar el ledger:

- Empezar por `shared_ledger_pg.py`.
- Seguir la operación hasta `SharedLedgerStore`.
- Mantener los cálculos en `finance/`.
- Clasificar por separado compatibilidad y recuperación residual.
- No restaurar endpoints retirados.
- No usar Splitwise ni componentes legacy como fuente o fallback.
- No afirmar que el esquema esperado está aplicado sin comprobarlo.

### Archivos actuales

- `webapp/backend/main.py`
- `webapp/backend/shared_ledger_pg.py`
- `services/shared_ledger_db.py`
- `finance/split_ledger.py`
- `finance/ledger_periodos.py`
- `db/migrations/`

### Estado

Restricción vigente en el checkout.

`services/ledger.py` fue retirado del checkout (commit `37ab1c4`) y no tiene caller operativo actual — ver "Recuperación idempotente de `CARGADO_SIN_LEDGER`" más abajo para el mecanismo real vigente.

## UUID, `source_ref` y ocurrencias

### Restricción vigente

UUID, `source_ref` y la pareja `recurrence_id`/`occurrence_n` cumplen funciones distintas y no deben intercambiarse.

### Antecedente mínimo

La transición necesitó correlacionar escrituras externas y reintentos con filas Postgres sin depender de posiciones físicas ni generar una deuda nueva en cada intento.

Las recurrencias agregaron otro problema: cada occurrence necesita UUID propio, pero también una identidad estable dentro de la serie.

### Consecuencia actual

- El UUID identifica el registro de API.
- `source_ref` identifica una intención o registro externo estable dentro del grupo.
- `recurrence_id` identifica la plantilla.
- `occurrence_n` identifica la posición dentro de la serie.
- Reintentar la misma `source_ref` no debe duplicar.
- Materializar la misma ocurrencia no debe duplicar.
- Una fila, índice o posición legacy no debe exponerse como identidad durable.
- El texto de descripción no debe utilizarse como clave.

Las restricciones de unicidad esperadas por el checkout deben verificarse en el esquema real antes de atribuirles protección en un entorno.

### Archivos actuales

- `services/shared_ledger_db.py`
- `webapp/backend/shared_ledger_pg.py`
- `finance/ledger_periodos.py`
- `db/migrations/0010_shared_ledger_source_ref.sql`
- `db/migrations/0018_shared_recurrence_materialization.sql`
- `tests/test_shared_ledger_db.py`
- `tests/test_shared_ledger_pg.py`

### Estado

Contrato vigente.

Los nombres históricos asociados a Splitwise no forman parte de esta identidad operativa.

## Recuperación idempotente de `CARGADO_SIN_LEDGER`

### Restricción vigente

Una escritura personal completada no debe repetirse porque el alta posterior del ledger haya fallado.

El estado parcial debe permanecer representado y ser recuperable de forma idempotente.

### Antecedente mínimo

El flujo de aceptar un movimiento realiza más de una persistencia. Puede completar el registro personal y fallar después al crear la deuda compartida.

Volver a ejecutar toda la aceptación podría duplicar la parte personal. Marcarla simplemente como completada ocultaría la falta del ledger.

`CARGADO_SIN_LEDGER` se introdujo para distinguir ese resultado parcial.

### Consecuencia actual

- La persistencia personal completada se conserva.
- El movimiento no vuelve a presentarse como una aceptación nueva.
- La parte faltante del ledger mantiene una identidad estable (`source_ref`).
- El reintento sólo repite `compartir_movimiento_pendiente`, nunca la escritura personal.
- Un nuevo fallo conserva el pendiente y su payload.
- No hay job automático que reintente por sí solo: la recuperación es manual, disparada por el usuario.

Este mecanismo no puede retirarse por el solo hecho de que no haya pendientes históricos. También protege fallos futuros.

Sólo puede retirarse si otra tarea demuestra que:

- El alta completa pasó a ser atómica; o
- Existe un reemplazo durable e idempotente que recupera la parte faltante sin repetir la escritura personal.

### Archivos actuales

- `webapp/backend/main.py` (`GET /api/movimientos-pendientes-ledger`, `POST /api/movimientos-pendientes/{id_mov}/reintentar-ledger`)
- `webapp/frontend/src/personal/Registros.jsx` (`LedgerPendientesBanner`)
- `services/undo.py`
- `tests/test_webapp_backend.py`
- `tests/test_deshacer_ledger_pg.py`

### Estado

Mecanismo de reintento manual vigente (16-sep-26: corregido tras confirmar que
`services/ledger.py` y `reconciliar_ledger_pendiente_job` ya no existen en el
checkout — fueron retirados por el commit `37ab1c4`, no hay job automático).

No es el motor principal del ledger ni debe ampliarse como arquitectura paralela.

## Atomicidad y reversibilidad de cierre y carry

### Restricción vigente

Un cierre y el movimiento de carry que produce deben confirmarse o revertirse como una unidad coherente.

Carry representa cualquier saldo neto no nulo trasladado, preservando su dirección económica. No es sinónimo universal de saldo a favor.

### Antecedente mínimo

Crear el movimiento trasladado y registrar el cierre mediante operaciones independientes podía dejar:

- Un carry sin cierre.
- Un cierre sin el carry esperado.
- Un período oculto sin una reversión coherente.

Borrar un cierre habría eliminado además la evidencia de que existió.

### Consecuencia actual

- Carry y cierre se crean en una transacción.
- Sólo puede existir un cierre activo para la misma relación, período y moneda.
- Un cierre activo bloquea mutaciones del período.
- Revertir asigna estado de reversión al cierre.
- El carry asociado se envía a papelera en la misma transacción.
- La fila del cierre se conserva.
- Un cierre revertido deja de ocupar la clave activa y permite volver a cerrar.
- Una falla intermedia no debe dejar sólo una mitad de la operación.

Estas garantías dependen del store y del esquema esperado. Antes de atribuirlas a una base desplegada, verificar migraciones aplicadas e índices existentes.

### Archivos actuales

- `webapp/backend/shared_ledger_pg.py`
- `services/shared_ledger_db.py`
- `finance/ledger_periodos.py`
- `db/migrations/0009_shared_ledger_recurrences_and_closures.sql`
- `db/migrations/0015_shared_ledger_settlement_atomicity.sql`
- `tests/test_shared_ledger_pg.py`
- `tests/test_shared_ledger_db.py`

### Estado

Contrato vigente en el checkout.

Los tests existentes respaldan el diseño esperado, pero deben ejecutarse en la tarea que modifique este flujo antes de afirmar que el comportamiento fue verificado.
