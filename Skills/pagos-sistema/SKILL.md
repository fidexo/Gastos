---
name: pagos-sistema
description: Tarjeta compartida con adicionales — dato puramente informativo (services/adicionales.py, /api/adicionales de la webapp; los comandos /pagos y /deuda del bot se borraron el 20-oct-26), identificado vía fincheck.card_signatures (Postgres, no hardcodeado) — y "Mis Pagos", el seguimiento de los propios gastos fijos de Martin (Visa/Mastercard/MP/UVA/Expensas, services/mis_pagos.py, /api/mis-pagos). Usar cuando el usuario hable de adicionales, "cuánto le corresponde a Papá/Tomas/Bea", "Mis Pagos", marcar un gasto fijo como pagado, tarjetas sin tagear/pendientes_clasificar al subir un PDF, o compare esto con el sistema de "Compartido" (ledger propio).
---

# Tarjeta compartida (adicionales)

**ago-26, pedido explícito de Martin: "que sea simple y nos muestre cuánto corresponde a cada adicional como dato, pero nada más".** Se borró por completo el viejo sistema de deuda (`PagosService`, `services/pagos.py`) — 4 tipos de pago (`pago_a_mi`/`pago_tc`/`trasladado`/`adelanto_familiar`), wizard de registro, confirmación de excedentes, `/trasladar`, la hoja `PAGOS` — por ser demasiada personalización para un caso de uso muy específico, pensando en sacar la app al mercado. Si buscás cualquiera de esos nombres en el código y no aparecen, es a propósito — no reinventarlos.

## Qué queda

**Actualizado (5-sep-26):** Postgres deduplica una misma transacción
histórica por `external_ref` exacto y después suma todos los lumps distintos
de una persona+red. `obtener_montos_adicionales_postgres` administra el ciclo
completo de `SharedLedgerStore` y `PersonalDataStore` y es la fuente compartida
por Adicionales y el RESUMEN genérico. El bot resuelve la identidad local con
`services.shared_ledger_db.resolver_actor_user_id(None)`, no importándola de
`resumen_db.py`.

Desde la migración `0047`, los lumps de adicionales identifican a la persona
con `transactions.shared_with_user_id` (FK a `fincheck.users.id`). Los nombres
son sólo presentación en la salida de `obtener_montos_adicionales_postgres`;
no deben volver a usarse como clave persistida ni como identidad del cálculo.

`services/adicionales.py` — módulo chico, de solo lectura:
> ⚠️ **Corregido (1-sep-26):** `montos_por_adicional` y su suma de `GASTOS TC` son la variante legacy (`services/adicionales.py:27-71`). Producción usa `montos_por_adicional_postgres` (`services/adicionales.py:74-95`), invocada por `webapp/backend/paneles.py::adicionales` (`GET /api/adicionales`).
- `montos_por_adicional(sheets_service, card_signatures_store, titular_user_id, mes_str)` → `{persona: {tarjeta: monto}}`. Ago-26 (rediseño, ver sección "Identificación de tarjetas" abajo): **ya NO lee `RESUMEN`** ni usa una lista hardcodeada de nombres (`FAMILIA_DEFAULT`, borrada) — `card_signatures_store.listar_adicionales(titular_user_id)` (Postgres, `fincheck.card_signatures`) da la lista de personas conocidas para este titular, y los montos salen de sumar las filas lump-sum del mes en `GASTOS TC` (que ya se escriben solas, ver `_registrar_familia_lump_sum` en `services/pdf_estado_cuenta.py`). Muestra SIEMPRE a todas las personas conocidas, con `{}` si no gastaron nada ese mes (el front decide si ocultarlas). Es `async def` ahora (antes era sync + `asyncio.to_thread`).
- `mes_mas_reciente_en_resumen(sheets_service)` — sin cambios, sigue leyendo `RESUMEN` (mes más nuevo que ya existe como columna, >= jul-26), distinto de `mes_actual()` calendario. Usado por `services/mis_pagos.py` como mes por defecto -- sin relación con adicionales. **Corregido (1-sep-26):** el docstring de `comando_verificar` (bot, `/verificar`) lo mencionaba como su fuente del mes por defecto, pero en realidad ya usaba `mes_mas_reciente_postgres` -- una referencia cruzada que nunca fue cierta, no una migración; de todos modos `/verificar` se borró (sin uso real, ver skill `cargar-resumen-mati-sheets`).
- ⚠️ **Corregido (18-sep-26, auditoría cruzada):** esta skill mencionaba `proximos_cierres(sheets_service, dias_margen=7)`, función borrada junto con el viejo `PagosService`. `/estado` del bot usa `ResumenStore.alertas_tarjetas(user_id, hoy)` (`services/resumen_db.py:309`), que lee `fincheck.card_statements`/`fincheck.cards` en Postgres (±7 días de cierre/vencimiento, más el próximo cierre de cada tarjeta siempre -- `next_closing_date`, 29-oct-26), no la hoja `VENCIMIENTOS`.

**Bot -- BORRADO (20-oct-26, reducción del bot a único avisador de consumos):** `handlers/pagos.py` (`/pagos [mes]`, `/deuda <persona>`, `ALIAS_PAGOS`, `ALIAS_SPLITWISE`) ya no existe -- se borró junto con todo `handlers/`. El dato sigue vivo únicamente vía `/api/adicionales` (webapp, ver abajo); si alguien pregunta "cuánto le corresponde a X" por Telegram, la respuesta es que ya no hay ningún comando para eso, hay que mirarlo en la webapp. `MARTIN_USER_ID`/`montos_por_adicional` siguen existiendo en `services/` y son los que alimentan `/api/adicionales`.

**Limpieza de Splitwise (mismo día, 25-ago-26)**: `/deuda` y `/splitwise` mostraban un saldo "Splitwise" que dependía del sync 3x/día -- al borrar `services/splitwise.py` (ver skill `splitwise-integration`, retirada) ambos comandos se repuntaron a `SharedLedgerStore.saldos_por_relacion(MARTIN_USER_ID)`, el MISMO ledger de Postgres que usa "Gastos Compartidos" (`/compartido`, ver sección de abajo) -- ahora es en vivo, no una foto de hasta 8hs. `ALIAS_SPLITWISE` sigue llamándose así por costumbre pero ya apunta al ledger propio, no a Splitwise.

**Webapp**: `GET /api/adicionales?mes=` resuelve `titular_user_id` de `request.session["user_id"]` (necesita `DATABASE_AUTH_ENABLED`, ya activo en producción) y alimenta `AdicionalesCard` (`webapp/frontend/src/personal/Pagos.jsx`) — selector de mes, lista de personas con su total (siempre todas las conocidas, con $0 si no gastaron), y un toggle "Ocultar $0" (`localStorage`, puramente de UI). `GET /api/mes-activo` sigue igual.

## Identificación de tarjetas propias/adicionales (ago-26, rediseño completo)

Antes de esto, `finance/constants.py` tenía dos diccionarios globales
(`ADICIONALES_VISA_POR_TARJETA` por número de tarjeta,
`ADICIONALES_MASTERCARD_POR_NOMBRE` por nombre truncado) que solo servían
para Martin, y Visa además adivinaba cuáles bloques eran del titular con
una heurística frágil (`es_titular`, nombre repetido en el domicilio
postal del PDF). Martin pidió sacar todo eso: **el parser de cada banco
solo extrae bloques con su identificador crudo; de quién es cada uno es
una pregunta al usuario, no código.**

- **Tabla nueva**: `fincheck.card_signatures` (Postgres, migración
  `db/migrations/0024_card_signatures.sql`) — `(titular_user_id, banco,
  identificador) → persona_user_id`. Sin columna "es propia": si
  `persona_user_id == titular_user_id`, es la tarjeta del propio titular.
  RLS por `titular_user_id`.
- **Reusa la identidad de "Compartido"**: `persona_user_id` apunta a
  `fincheck.users`, el MISMO sistema que ya usa el ledger de gastos
  compartidos (placeholders sin login creados por `crear_persona_bilateral`
  — ver `db/migrations/0019_users_placeholder_claim.sql`). "Tomas" de la
  tarjeta y "Tomas" de Compartido son la misma fila, no dos strings sin
  conexión. Descubierto con una consulta real a producción (25-ago-26):
  Tomas, Bea, Pedro, Oscar ya existían como placeholders creados desde
  "Agregar persona" en `CompartidoCard.jsx`.
- **Servicio**: `services/shared_ledger_db.py::SharedLedgerStore` (el
  mismo store de Compartido, no uno nuevo) suma `resolver_card_signature`,
  `tagear_card_signature`, `listar_adicionales`, `nombre_persona` — mismo
  pool async + `set_request_context` que ya usaba para
  `crear_persona_bilateral`/`listar_relaciones`.
- **Visa** (`finance/bna_visa_pdf_parser.py`): se borró `es_titular` y
  `parsear_bloques_propios` — `detectar_titular` queda (solo para mostrar/
  verificar de quién es el PDF, `titular_coincide`). `parsear_bloques`
  devuelve TODOS los bloques; `services/pdf_estado_cuenta.py::
  procesar_pdf_bna_visa` resuelve cada uno (identificador = número de
  tarjeta) contra `card_signatures` — sin heurística, ni para el propio
  titular.
- **Mastercard** (`finance/bna_master_pdf_parser.py`): SIN cambios en la
  separación titular/adicional — el PDF ya la da gratis con las líneas
  literales "TOTAL TITULAR"/"TOTAL ADICIONAL", nunca fue la parte frágil.
  Solo cambia de dónde sale el nombre de CADA adicional (antes
  `ADICIONALES_MASTERCARD_POR_NOMBRE`, ahora `card_signatures` con
  identificador = nombre truncado normalizado, o un número suelto si
  perdió su tarjeta propia).
- **Identificador sin tagear**: en vez de `familia_sin_reconocer` (que no
  se mostraba en ningún lado del frontend, confirmado), ahora
  `pendientes_clasificar: [{banco, identificador, nombre_pdf, monto_texto}]`
  en la respuesta de `POST /api/pdf/resumen`. `Registros.jsx::
  SubirResumenCards` renderiza `TarjetaPendienteRow` por cada uno: botón
  "Es mía" o un selector con las personas ya conocidas
  (`GET /api/ledger/relaciones`) + opción "otra persona" (texto libre).
  Confirma con `POST /api/tarjetas/clasificar` (`{banco, identificador,
  persona_user_id}` o `{..., persona_nombre_nueva}` — este último crea el
  placeholder vía `crear_persona_bilateral`, mismo mecanismo que "Agregar
  persona" en Compartido). Se tagea una vez, después se resuelve solo.
- **GASTOS TC no cambia de formato**: el lump-sum de un adicional sigue
  escribiéndose como `categoria = descripcion = "{nombre} ({TARJETA})"`
  (ej. `"Bea (VISA)"`). **Actualizado (2026-09-05):** la comparación
  Postgres ya no usa `FILAS_ADICIONALES` ni depende de ese string:
  `services/resumen_db.py` obtiene los montos mediante
  `services/adicionales.py::obtener_montos_adicionales_postgres`, que
  resuelve identidad desde `fincheck.card_signatures`. Las fórmulas SUMIF
  nativas de la hoja `RESUMEN` conservan el formato sólo en el espejo legacy. `nombre`
  sale de `SharedLedgerStore.nombre_persona` (display_name de
  `fincheck.users`), no de un parámetro fijo.
- **Sin script de seed** (decisión explícita de Martin, 25-ago-26): se
  descartó un script que precargara `card_signatures` desde los
  diccionarios viejos por ser "el mismo hardcodeo, solo movido a SQL".
  Martin sube un PDF real y tagea cada tarjeta desde la webapp — eso
  puebla los datos Y prueba el flujo nuevo de punta a punta a la vez.
- **Requiere sesión de Postgres**: `titular_user_id` sale de
  `request.session["user_id"]` (necesita `DATABASE_AUTH_ENABLED`). Sin
  eso (auth deshabilitado local, o el path del bot sin sesión HTTP) no
  hay forma de resolver nada — todo Visa cae a `pendientes_clasificar`,
  coherente con "no inventar datos" (no es un bug, ver
  `procesar_pdf_bna_visa`/`_master`).

### `card_aliases` -- tabla DISTINTA de `card_signatures`, ojo con confundirlas

`fincheck.card_aliases` (migración `0031`, 27-ago-26 -- posterior a todo lo
de arriba) resuelve `red canónica → card_id` para que
`personal_data_mirror.py::guardar_gasto_tc_postgres` pueda escribir
`transactions.card_id` al importar un PDF. Es un concepto DISTINTO de
`card_signatures` (que resuelve "de quién es esta tarjeta física", no
"cuál fila de `fincheck.cards` es"). `tagear_card_signature`
(`services/shared_ledger_db.py`) enseña el alias genérico en el mismo
INSERT que tagea la signature -- "sin seed separado" (mismo criterio que
arriba), pero SOLO en el momento del tageo.

**Bug real, 31-ago-26**: las 3 tarjetas Visa de Martin se tagearon el
26-ago-26, un día ANTES de que `card_aliases` existiera -- nunca generaron
su alias, porque el mecanismo que lo hace no existía todavía cuando se
tagearon. Resultado: las 37 transacciones `gastos_tc` de Visa de este
usuario tenían `card_id = NULL` desde siempre (invisibles para la columna
"red" en Cuotas, Y para cualquier query que haga `JOIN` con `cards` --
incluida `existe_instalment_cubierto`, ver skill `bna-mp-pdf-importer`).
Mastercard no tenía este problema porque alguien retageó una MC después
del 27-ago, lo que re-disparó el INSERT del alias por casualidad. Fix:
INSERT manual del alias faltante (mismo INSERT que ya corre
`tagear_card_signature`) + backfill de `card_id` en las transacciones
existentes. **Si se agrega una tabla derivada nueva a partir de un tageo
existente, hay que backfillear explícitamente lo que ya estaba tageado
ANTES de esa migración -- no se puebla solo.**

## Mis Pagos — seguimiento propio (restaurado aparte, ago-26)

**Actualizado (5-sep-26):** el camino Postgres ya no tiene un catálogo fijo.
`ResumenStore.calcular_montos_mis_pagos` devuelve el TOTAL de cada tarjeta
(`tarjetas_pagos`, lo que se le paga al banco; desde 1-oct-26 ya no se le
restan los adicionales, pedido de Martin) y todos los conceptos activos de bucket `fijo` con su
nombre configurado. La lista fija que sigue debajo sólo pertenece a helpers
legacy de Sheets.

**Corregido (15-sep-26, fix de identidad de concepto, auditoría cruzada +
pedido de Martin):** todo lo que matchea montos/pagos usa `concept` (el slug
estable de `fincheck.manual_charge_concepts`, asignado una vez al crear y
que `renombrar()` nunca toca) como clave, NUNCA `label` (el nombre visible,
editable). Antes `fijos_por_concepto`/`calcular_montos_mis_pagos`/
`family_payments.concepto` usaban `label` como identidad -- dos conceptos
activos con el mismo label (nada lo impedía crear) colapsaban en una sola
entrada y uno de los dos montos desaparecía en silencio de
`gastos_fijos`/`total_mio`/saldo, y sus pagos se mezclaban en Mis Pagos.
`calcular_montos_mis_pagos()`/`estado_mes_postgres()` devuelven ahora
`{concept: {label, monto/corresponde, pagado, ...}}` -- el `label` va
adentro solo para mostrar (API, toast del frontend, mensaje de
`/deshacer`), nunca para buscar/agrupar. `vencimientos_del_mes()`
(`services/resumen_db.py`) también indexa los fijos por `mcc.concept`, no por
`v.label`. Migración de compatibilidad: `0059_backfill_family_payments_
concept.sql` traduce `family_payments.concepto` histórico (guardado como
label) al `concept` real cuando se puede resolver sin ambigüedad; lo que no
se puede resolver queda registrado en
`fincheck.family_payment_concept_backfill_review` para revisión manual, sin
tocar el pago. Frontend: `Pagos.jsx::MisPagosCard` cruza por
`catalogoPorConcept` (antes `catalogoPorLabel`).

El corte de arriba borró de más: junto con el modelo de deuda de
adicionales se fue, sin querer, el seguimiento de los propios gastos fijos
de Martin. Se reconstruyó en `services/mis_pagos.py`, deliberadamente
separado de `services/adicionales.py` (no comparten módulo ni hoja de
config) — es un feature distinto que sólo comparte pantalla (`/pagos`).

⚠️ **Corregido (1-sep-26): “Mis Pagos” es Postgres-first.** `GET /api/mis-pagos` llama a `estado_mes_postgres` y el POST confirma primero con `registrar_pago_postgres`; registra `/deshacer` en modo best-effort (`webapp/backend/paneles.py`: `GET`/`POST /api/mis-pagos`). Esos helpers usan `FamilyPaymentsStore` y `ResumenStore` (`services/mis_pagos.py`). Las viñetas siguientes que hablan de leer `RESUMEN` o guardar primariamente en `PAGOS` describen los helpers/espejo legacy.

- Conceptos fijos DE MARTIN: Visa, Master, MP, UVA (= Depto, mismo crédito
  hipotecario, un solo concepto pese al alias), Expensas
  (`MIS_CONCEPTOS_DEFAULT`) — pero eso ya NO es el gate de qué concepto
  acepta el POST en Postgres. **Corregido (5-sep-26, bug real: Dani podía
  VER "Amex" como pendiente en el GET pero el POST se lo rechazaba con 422
  porque validaba contra esta lista fija).** `registrar_pago_postgres`
  (`services/mis_pagos.py:332-360`) valida contra
  `calcular_montos_mis_pagos(user_id, mes_str, periodo)` — la MISMA fuente
  que ya usa el GET — así que cualquier concepto que ese cálculo devuelva
  para ESE usuario/mes (incluida la rama `resumen_parcial` de alguien con
  otras tarjetas, ej. Amex) es válido para registrar un pago, sin lista
  aparte ni override manual. `MIS_CONCEPTOS_DEFAULT` sigue siendo el
  default para `registrar_pago` (Sheets-legacy, espejo de escritura best-
  effort, específica de Martin). **Corregido (8-sep-26)**: `montos_del_mes`
  y `estado_mes` (lectura 100% Sheets, sin equivalente por-usuario) se
  borraron por tener 0 call sites de producción -- el flujo real de lectura
  siempre pasó por `estado_mes_postgres`/`calcular_montos_mis_pagos`
  (`services/resumen_db.py::ResumenStore`), no por acá.
- Pagar un concepto es fecha + **monto real pagado** (no un booleano) —
  permite ver pago parcial o de más. Guarda en la hoja `PAGOS` (la misma
  hoja física de antes del corte, con historial viejo de familia) con
  `tipo="pago_propio"` — nunca se reusa `"pago_tc"` ni otro tipo viejo,
  para no heredar semántica (bolsa/trasladado) que ya no existe.
- Vencimientos: Visa/Master/MP salen de `VENCIMIENTOS` (upsert por
  tarjeta). Los conceptos fijos usan `due_day`/`ajustar_habil`, editables
  por concepto desde Mis Pagos (self-service, migración 0057): `due_day`
  define el día y `ajustar_habil` mueve al lunes siguiente si cae en fin de
  semana (sin librería de feriados AR, es un límite conocido). La versión
  vigente en el período consultado determina el vencimiento, por lo que un
  cambio actual no reescribe los resúmenes de meses anteriores.
  Un concepto vencido y sin cubrir aparece en "Hoy" (`mis_pagos_vencidos`
  en `/api/para-hoy`).
- Tarjetas: `CONCEPTO_A_TARJETA_VENCIMIENTOS` (`services/mis_pagos.py`)
  debe apuntar a la red CANÓNICA de `fincheck.cards.network` (VISA/MC/MP/AMEX,
  ver card_aliases 0055). Bug real hasta el 19-nov-26: Master apuntaba a
  "Mastercard" y nunca matcheaba `MC` -- sin aviso en Hoy.
- "puntual" (si pagó antes o después del vencimiento) se RETIRÓ el 29-nov-26:
  nunca se mostraba ni decidía nada (Martin: "si es inútil, lo sacaría"). No
  confundir con el mes del pago, que lo elige el usuario.
- Deshacer un pago cargado por error usa el `/deshacer` genérico
  (`handlers/deshacer.py`, rama `tipo == "pago_propio"`) — no tiene UI de
  deshacer propia.
- De paso se cerró un hueco real en el parser de Mercado Pago: el PDF
  siempre trajo "Fecha de vencimiento" pero `finance/mp_pdf_parser.py`
  nunca la extraía (a diferencia de Visa/Master, que sí resuelven
  vencimiento desde su propio PDF). Ahora `detectar_vencimiento()` la lee
  y `procesar_pdf_mp` la guarda en `VENCIMIENTOS` — el año usado es
  siempre el año calendario actual al momento de subir el PDF (el
  documento de MP no imprime año en ningún lado, igual que las fechas de
  consumo; confirmado por Martin que no hace falta ninguna heurística de
  "año más cercano").
- Frontend: `MisPagosCard` en `Pagos.jsx`, comparte el selector de mes de
  arriba con `AdicionalesCard` en vez de duplicarlo.
- **Rediseño D (12-dic-26, elegido por Martin entre 4 mockups, artifact
  cb2d352a):** arriba tres números (Pagado, Falta, Vencido = lo impago con
  vencimiento pasado) + barra; "Tarjetas" (conceptos con `tarjeta: true`)
  aparte; "Gastos fijos para pagar" ordenados por `vence`; "Falta cargar el
  monto" (corresponde y pagado en 0); "Fijos pagados" plegado; "Ingresos del
  mes" (`IngresosMes`, bucket `ingreso`, tocar abre Carga manual con ese
  concepto); `AdicionalesCard`; "Agregar gasto fijo o ingreso" despliega
  `CargarManualCard` (abierta sola si llega `?concepto=`); `DeshacerCard` al
  final. Tocar un concepto abre `PanelHoja` (components/, compartido con
  Pendientes): monto del mes (fijo del catálogo: `cargarManual`, accion
  "reemplazar" si ya había monto o pago), pagos del mes (solo lectura; se
  corrigen con Deshacer), vencimiento ("Cambiar" = `EditarConceptoForm`),
  "Sacar del menú" y "Marcar pagado" (`MarcarPagadoForm`, pago parcial o de
  otra fecha). El ✓ de la fila registra lo que falta (redondeado) con fecha
  de hoy. Dato stale o refresh fallido deshabilitan ✓ y "Marcar pagado".
  Mientras un pago está en vuelo, `PanelHoja bloqueado` deshabilita la ✕ (y
  Escape/fondo no cierran); mientras llega el catálogo (`conceptosCargando`),
  el panel de un fijo dice "Cargando el concepto…" en vez de "$0" sin campo.
  `GET /api/mis-pagos` trae `vence` (ISO o null) por concepto desde
  `ResumenStore.vencimientos_del_mes` (una conexión); `alertas_para_hoy_postgres`
  lo reusa en vez de pedirlo por concepto.
- **Movido (14-sep-26, pedido de Martin: "unificar todo en Mis Pagos,
  prácticamente no uso carga manual"):** `CargarManualCard` (crear conceptos
  self-service — `fincheck.manual_charge_concepts` — y cargar el monto de un
  mes puntual, ingreso o fijo) vivía en `CargarGasto.jsx` y ahora es parte de
  `Pagos.jsx`, montado dentro de `PagosWorkspace` debajo de
  `MisPagosCard`/`AdicionalesCard`, compartiendo el mismo `mes`/`onMesChange`
  del selector de arriba (pedido explícito de Martin: antes tenía su propio
  `SelectMes` independiente). El link "Cargar" de "Falta cargar este mes" en
  Hoy (`DashboardParaHoy.jsx`) apunta a `/pagos?concepto=X` (antes
  `/cargar?concepto=X`); `CargarGastoTab` en `CargarGasto.jsx` quedó solo con
  el form de "Cargar gasto" (variable) + `DeshacerCard`.
- **Editar/archivar un concepto FIJO vive en su fila de Mis Pagos, no en
  Carga Manual (14-sep-26, mismo pedido: "más lógico y directo").** Cada
  fila de `MisPagosCard` cuyo `concept` (slug estable, no el label — fix
  15-sep-26) coincide con un concepto activo bucket `fijo` del catálogo
  (`api.conceptosCarga()`, ahora levantado una sola vez en `PagosWorkspace`
  y compartido por prop con `MisPagosCard`/`CargarManualCard`) es editable:
  desde el 12-dic-26 "Cambiar" y "Sacar del menú" en su panel (antes ✏️/🗑️ en
  la fila) — `EditarConceptoForm` (mismo archivo). Las tarjetas
  (Visa/Master/MP/Amex, que no viven en `manual_charge_concepts`) nunca
  cruzan por `concept` y por eso no se editan ni se sacan del menú.
  `CargarManualCard` conservó ✏️/🗑️ en su selector SOLO para bucket
  `ingreso` (sueldo, etc. — no aparece en Mis Pagos, no tendría otro lugar
  para editarse).
- ⚠️ **Bug real corregido (17-oct-26, auditoría diaria):** nada impedía
  crear un concepto self-service con un slug que coincide con los
  pseudo-conceptos de tarjeta que `services/resumen_db.py::conceptos_carga`
  usa para sustituir el bruto de una tarjeta sin resumen ese mes (`visa`,
  `amex`, `american express`, `master`, `mastercard`, `mc`, `mp`,
  `tarjeta mp`). Si el concepto quedaba en bucket `fijo`, el mismo monto
  entraba dos veces a RESUMEN: una como pago de tarjeta, otra como gasto
  fijo. `ManualChargeConceptsStore.crear` ahora rechaza esos slugs
  (`CONCEPTOS_RESERVADOS`). Verificado en producción al momento del fix: 0
  usuarios tenían un concepto con esos nombres.
- **Vencimiento self-service por concepto — `due_day`/`ajustar_habil`
  (14-sep-26, migración 0057, pedido de Martin tras preguntar por qué no
  podía editar Garage/Expensas/Depto): reemplaza el diccionario hardcodeado
  `CONCEPTOS_DIA_10 = {"UVA": True, "Expensas": False}` que tenía
  `services/mis_pagos.py`.** Ahora son dos columnas en
  `fincheck.manual_charge_concepts` (espejo vigente) y
  `fincheck.manual_charge_concept_versions` (versionado por período, mismo
  patrón que label/bucket de la 0054 — cambiar el día no reescribe el
  vencimiento de meses pasados). `due_day` NULL = sin vencimiento asignado
  (ej. Garage hoy, salvo que Martin le asigne uno). `ManualChargeConceptsStore
  .renombrar` usa un sentinel `_SIN_CAMBIO` para `due_day`/`ajustar_habil` —
  a diferencia de label/bucket, `due_day: null` explícito en el PATCH SÍ debe
  limpiar el vencimiento (ver `model_fields_set` en
  `webapp/backend/cargas.py::editar_concepto_carga`). El cálculo de la fecha
  vive en `services/resumen_db.py::ResumenStore.vencimientos_del_mes` (todos los
  conceptos del mes en una conexión; las versiones por concepto se borraron el
  13-dic-26 por quedar sin uso) + `services/mis_pagos.py::_vencimiento_desde_lote`
  (join por `concept`+período desde el fix de identidad del 15-sep-26 —
  antes era por label+período —, no toca `_calcular_resumen_minimo`) +
  `services/mis_pagos.py::_dia_n_o_habil` (clampea al último día real del mes
  si `due_day` no existe ese mes, ej. 31 en febrero).
  ⚠️ **Bug real corregido de paso:** la clave hardcodeada era `"UVA"`, pero
  el concepto sembrado (migración 0042) siempre tuvo `label = "Depto"` —
  nunca coincidía, así que el vencimiento del día 10 (con ajuste a hábil) de
  Depto JAMÁS se calculó en producción desde que existe. La migración 0057
  backfillea `due_day=10, ajustar_habil=true` para "depto" y
  `due_day=10, ajustar_habil=false` para "expensas" (preserva su
  comportamiento actual), en todas sus versiones históricas (es metadata de
  vencimiento, no un monto -- corregir el pasado ahí es una mejora, no un
  riesgo).
- ⚠️ **Bug real corregido (14-sep-26, migración 0058, encontrado al
  preguntar Martin por qué no podía editar "garage"):** el backfill de la
  0054 (`INSERT ... SELECT id, label, bucket, DATE '2026-08-01', NULL FROM
  manual_charge_concepts`) le abrió una versión "vigente" a TODO concepto
  existente en ese momento, sin filtrar `archived_at`. Un concepto
  archivado ANTES de la 0054 (garage: archivado 3-sep-26, la 0054 corrió el
  13-sep-26) quedó con esa versión abierta para siempre — como
  `_calcular_resumen_minimo` confía en la vigencia de la versión, no en
  `archived_at` (ver arriba), seguía sumando a RESUMEN/Mis Pagos como fila
  fantasma "$0/$0" pese a estar archivado, sin poder tocarse (el catálogo
  self-service sí filtra `archived_at IS NULL`). La 0058 cierra esas
  versiones con el mismo criterio que
  `ManualChargeConceptsStore._cerrar_version_vigente` — si algún concepto
  archivado vuelve a aparecer así, ese es el patrón a repetir.
- **No volvió**: tipos de pago, quién de la familia pagó, traslados de
  deuda, adelantos — eso sigue muerto, ver sección de arriba. Solo
  webapp, el bot no lo necesita.

## Lo que NO se toca — "Compartido" / Gastos Compartidos (ledger propio)

⚠️ **Reescrito (9-sep-26):** `services/splitwise.py` ya no existe (ver
skill `splitwise-integration`, retirada). `GET /api/mi-splitwise` y `GET
/api/splitwise-familia` **se borraron del todo** ese mismo día -- Pagos.jsx
dejó de bifurcar por `perfil.tiene_familia`: antes un perfil sin familia
(Dani) veía SOLO `EstadoCard`("Compartido")/`RegistrarPagoCard` (ambos
sobre esos dos endpoints, hoy borrados) y nunca `MisPagosCard`/
`AdicionalesCard`. Hoy **todo perfil ve exactamente lo mismo en Pagos**:
`MisPagosCard` + `AdicionalesCard`, lo descripto arriba.

Sistema completamente aparte, con su propio ledger — **no confundir con lo
de arriba, y ya no vive en Pagos.jsx**:
- `SharedLedgerStore.saldos_por_relacion` se borró el 28-oct-26 (sin
  callers desde que el bot perdió `/deuda`/`/splitwise` el 20-oct-26). Los
  saldos se calculan en `services/shared_ledger_db.py` con
  `finance.split_ledger.calc_balances_persona`.
- Compartido NO afecta el saldo de RESUMEN/Mis Finanzas (28-oct-26, pedido
  de Martin): los pagos de `shared_settlements` ya no suman como ingreso.
- Pantalla dedicada: `/compartido` (`CompartidoCard.jsx`), con su propio
  "Liquidar" por relación -- ahí vive todo lo bilateral (Bea/Daniela/Tomas/
  Pedro/Oscar/etc.), no hay ningún resumen de esto en Pagos ni en Resumen.

`comando_deuda`/`/api/adicionales`'s vecino `/api/deuda` **se borró** (no solo se simplificó): estaba orientado a mostrar tarjeta+Splitwise de una persona, pero `DeudaCard` (el único componente que lo llamaba) nunca se llegó a montar en ninguna pantalla real — código muerto descubierto al hacer este corte, eliminado junto con el resto en vez de mantenerlo "por las dudas".

`ALIAS_PAGOS`/`ALIAS_SPLITWISE` (mapeaban nombre de texto libre → persona para `/pagos`/`/deuda`/`/splitwise` del bot) ya no existen -- vivían solo en `handlers/pagos.py`, borrado el 20-oct-26. Sin equivalente hoy: la webapp no toma nombres de texto libre, usa los IDs/nombres reales directo.

## Historia (para no reinventar el análisis si se vuelve a tocar esto)

Antes de ago-26 este sistema trackeaba activamente quién pagó qué, con traslados de deuda mes a mes y adelantos familiares — funcionaba, pero Martin lo consideró demasiado específico a su propio arreglo casero con Papá/Tomas para un producto que pensaba llevar a más usuarios. La decisión fue borrar el modelo de deuda entero (no simplificar la UI encima del mismo modelo) y quedarse solo con el dato crudo que ya se calculaba de todos modos (la suma SUMIF de `RESUMEN` que ya existía para llegar a `restante_a_mi`). Si en el futuro Martin pide "algo más" que el monto (ej. marcar manualmente pendiente/pagado), la base de datos para eso ya no existe — sería una feature nueva, no una restauración.
