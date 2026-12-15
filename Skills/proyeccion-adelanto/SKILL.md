---
name: proyeccion-adelanto
description: Feature de proyección de gastos/ingresos/saldo futuro (webapp, `/api/proyeccion`, motor `services/proyeccion_db.py::ProyeccionStore`). Los 10 conceptos fijos (Depto, Expensas, Edenor, Metrogas, ABL, Seguros, Internet, Celular, Gimnasio, Club) usan el monto REAL ya detectado (MAILS_BNA/GASTOS TC/GASTOS BOT) en vez de estimar por inflación, apenas ese gasto existe -- automático, sin carga manual. El mecanismo manual de "Adelanto" (cargar a mano un monto conocido de antemano) se borró el 2-sep-26. Usar cuando el usuario hable de PROYECCIÓN, "cuánto voy a gastar el mes que viene", por qué un fijo no usa el monto real, o encuentre restos de "Adelanto"/"adelantos_pendientes" en código o tests.
---

# PROYECCIÓN

## Contrato actual (5-sep-26)

`ProyeccionStore` acepta cualquier UUID y toma del RESUMEN genérico los
agregados `ingresos`, `gastos_fijos` y `gastos_variable`. Si el resumen es
parcial, devuelve `ProyeccionNoDisponible`; no inventa ceros. En meses futuros
infla los agregados, pero resta las cuotas del mes anterior antes de inflar el
variable y suma las cuotas nominales del mes actual. Las redes de
`cuotas_comprometidas` son dinámicas (incluida Amex). Ya no existen desglose
por concepto, `CategoriasStore`, `_reales_por_concepto` ni gate Martin-only;
`/api/proyeccion` publica `top: []` hasta que exista un desglose genérico real.

Mes de arranque (4-nov-26): `/api/proyeccion` (`webapp/backend/paneles.py`)
ancla el primer mes al mes financiero activo (`mes_mas_reciente_postgres`,
el mismo de Hoy y Mis Pagos), y sólo cae a `date.today()` si el usuario no
tiene ningún período. Antes usaba siempre el calendario: con el PDF del mes
siguiente ya cargado mostraba como real un mes cerrado y estimaba por
inflación uno que ya tenía datos.

La sección siguiente describe el diseño retirado el 5-sep-26 y se conserva
sólo como historia.

## Historia (2-sep-26): de "Adelanto" manual a monto real automático

Hasta el 2-sep-26 existía un mecanismo de "Adelanto": el usuario tipeaba a mano
el monto ya conocido de un fijo (ej. "ya pagué Edenor, va a venir $60.000")
para que la proyección de ESE mes usara ese valor en vez de estimar por
inflación. Martin lo cuestionó ("¿esto sirve de algo si ya leemos los gastos
reales?") y, al verificar contra Postgres, se confirmó que los últimos 4
adelantos que había cargado (Edenor/Metrogas/ABL/Club para oct-26) eran
EXACTAMENTE los montos que `MAILS_BNA` ya había detectado solo -- el click de
"Guardar" no aportaba información nueva, solo confirmaba un dato que Fincheck
ya tenía.

**Se borró todo el mecanismo manual** (bot y webapp) y se reemplazó por
lectura automática: `ProyeccionStore._reales_por_concepto`
(`services/proyeccion_db.py`) busca, para cada concepto fijo y cada mes
futuro, si ya existe una transacción real en `fincheck.transactions` (fuentes
`gastos_bot`, `sheets_gastos_bot`, `gastos_tc`, `sheets_gastos_tc`,
`mails_bna`, `mails_santander`) cuya descripción contenga el concepto --
mismo criterio "*concepto*" que ya usaba la sugerencia de Adelanto y que usa
`RESUMEN` (`SUMIFS`) para el mes actual. Si lo encuentra, ese es el valor de
la proyección para ese concepto+mes, sin que nadie toque nada. Si no,
sigue la fórmula de siempre (inflación neta de cuotas).

**Lo que se borró** (no restaurar sin que Martin lo pida de nuevo):
- Backend: `_sugerir_montos_adelanto`, `/api/adelantos`, `/api/adelantos/existente`,
  el bloque `adelantos_pendientes`/`adelantos_sugeridos`/`adelantos_mes` de
  `/api/para-hoy`, `guardar_override_proyeccion`/`eliminar_override_proyeccion`
  (`services/personal_data_mirror.py`), los métodos homónimos de
  `PersonalDataStore` y de `SheetsService` (`_sync_guardar_override_proyeccion`,
  `_sync_leer_override_proyeccion`, `_sync_leer_conceptos_con_adelanto`,
  `_sync_leer_todos_los_adelantos`, `_sync_eliminar_fila_proyeccion`,
  `_sync_abrir_proyeccion`, `_verificar_header_overrides_proyeccion`), el
  módulo entero `handlers/proyeccion.py` (bot, ya inalcanzable desde el corte
  a "bot solo informativo" del 25-ago-26), la rama `"adelanto"` de
  `handlers/deshacer.py`, el schema `AdelantoNuevo`.
- Frontend: `CargarAdelantoCard` (`Proyeccion.jsx`), `AdelantoRapidoRow` y la
  card "Adelantos para \<mes\>" (`DashboardParaHoy.jsx`), `api.adelantos`/
  `api.adelantoExistente`/`api.crearAdelanto`.
- `finance/constants.py::PROYECCION_FILAS` (solo tenía `tabla_overrides_header`,
  sin más lectores).

**Tabla `fincheck.proyeccion_overrides`**: se dejó de leer/escribir y al
principio se conservó para auditar lo cargado a mano. Con 0 filas en
producción, se borró el 4-dic-26 (migración `0070`, auditoría de migraciones). **Actualizado (2026-09-05):**
`PROYECCION_CONCEPTOS_FIJOS` fue eliminada; `ProyeccionStore` ya no resuelve
conceptos individuales y trabaja con los agregados `ingresos_total`,
`fijos_total` y `variable_total` de `services/proyeccion_db.py`.

**Actualizado (2026-09-05):** el gap entre Telegram y webapp fue cerrado.
`/proyeccion` (`ejecutar_proyeccion` en `handlers/consultas.py`) y la webapp
usan `ProyeccionStore`; ninguno depende de la vieja tabla de overrides ni de
las fórmulas de la hoja `PROYECCIÓN` como fuente productiva.

## Leer la proyección (webapp) — `ProyeccionStore.calcular_proyeccion` (`services/proyeccion_db.py`)

- `GET /api/proyeccion` (`webapp/backend/main.py`) es Postgres-first, Martin-only
  (`ProyeccionStore` valida `user_id == MARTIN_USER_ID`). Devuelve `{meses, datos}`
  -- ya NO devuelve `conceptos_adelanto` (borrado junto con el mecanismo manual).
- Columna B (mes actual) = `ResumenStore.calcular_resumen` (dato real, nunca
  fórmula ni monto real "detectado hacia adelante" -- esa sustitución solo
  aplica a los meses futuros, ver arriba).
- Fijos y variable: mismo patrón `MAX(0; ROUND((valor_mes_anterior -
  cuota_mes_anterior)*(1+inflación) + cuota_mes))`, separando cuotas
  (`transaction_installments` por categoría+`due_period`) del resto. Los
  fijos, antes de aplicar esa fórmula, chequean `_reales_por_concepto`.
- Cuotas comprometidas (Visa/MC/MP): lookup directo a `transaction_installments`
  por red de tarjeta y mes, sin inflación ni cadena.
- Saldo acumulado arranca en el primer mes proyectado (columna B queda `None`).
- "Inflación estimada" es un supuesto tipeado a mano por Martin (parámetro
  `inflacion`, default 0.02), no hay tabla propia en Postgres para eso.

Tests: `tests/test_proyeccion_db.py` (motor, con `ResumenStore`/
`CategoriasStore`/`_cuota_por_categoria`/`_cuota_por_red`/`_reales_por_concepto`
monkeypatcheados) y `tests/test_webapp_backend.py::TestProyeccion` (endpoint).

## "Proyectado vs Real" — BORRADO (28-nov-26)

Martin decidió eliminarlo: se había congelado en ago-26 (solo lo alimentaba el backfill único `scripts/backfill_proy_vs_real.py` desde la hoja `PROY vs REAL`). Se borraron `/api/proyectado-vs-real`, `services/proy_vs_real_db.py`, `SheetsService.leer_proy_vs_real`, el script, la card de Proyección y sus tests. La tabla `fincheck.projection_actual_snapshots` (0033) se borró con la migración 0068 (28-nov-26). No restaurar sin pedido.

## `ProyeccionVisualService` -- borrado (21-sep-26)

Existía en `services/proyeccion_visual.py`, wireado en `main.py` como
`bot_data["proyeccion_visual_service"]`, para generar un gráfico HTML de
`/proyeccion` (Chart.js, mismo patrón que `services/dashboard.py`, ver skill
`dashboard-visual`). Auditoría de código muerto (21-sep-26) confirmó que
nada lo llamaba: `/proyeccion` como comando de Telegram nunca se registró
(`handlers/consultas.py::ejecutar_proyeccion` responde la consulta de texto
libre "proyección", sin gráfico ni `CommandHandler` propio), y ningún otro
código leía `bot_data["proyeccion_visual_service"]`. Se borró el archivo
entero y su wiring en `main.py`. Su lector gspread original
(`_leer_todo`/`_leer_todo_sheets`, con cache propia y el fix del bug de
"sept" de 4 letras) ya se había borrado antes, el 3-sep-26, al migrar
`/proyeccion` a `ProyeccionStore` (Postgres) -- ver
`Skills/fincheck-supabase-migration/SKILL.md`.

## Patrón BUSCARX / ARRAY_CONSTRAIN (Sheets)

En las fórmulas del libro de Martin, cualquier lookup multi-condición necesita
envolverse en `ARRAY_CONSTRAIN(ARRAYFORMULA(...), 1, 1)` para evaluar bien --
si una fórmula BUSCARX nueva en PROYECCIÓN devuelve error o array en vez de
un valor, esto es lo primero a chequear.

## Gotchas

- El comando de Telegram `/proyeccion` y la webapp usan el mismo motor
  Postgres (`services/proyeccion_db.py`); mantener alineado el contrato de
  agregados que ambos consumen.
- **Histórico (2026-09-05):** la obligación de mantener
  `PROYECCION_CONCEPTOS_FIJOS` alineada con etiquetas de la hoja dejó de
  existir al borrarse esa constante. El contrato vigente de
  `services/proyeccion_db.py` son los agregados `ingresos_total`,
  `fijos_total` y `variable_total` producidos por el RESUMEN genérico.
