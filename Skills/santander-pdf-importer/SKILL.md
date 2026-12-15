---
name: santander-pdf-importer
description: Importador de resúmenes de tarjeta Visa/Amex de Santander Río subidos como PDF desde la webapp (POST /api/pdf/santander) -- extrae texto con pypdf, parsea consumos con regex (finance/santander_pdf_parser.py, y desde sep-26 también finance/santander_pdf_parser_v2.py, un segundo formato de plantilla) y los deja PENDIENTE en MOVIMIENTOS DETECTADOS para revisar en Registros, mismo circuito que MP/Gmail. Usar cuando el usuario hable de subir un PDF de resumen, del importador de Santander, de finance/santander_pdf_parser.py, de services/pdf_estado_cuenta.py, o cuando el parser de PDF falle/haya que ajustarlo por un cambio de formato del banco.
---

# Importador de PDF de Santander (Visa/Amex)

Ago-3: en vez de cargar los consumos de tarjeta a mano (o pedirle a Claude que lea el PDF en un chat), subir el resumen directo desde Registros. Construido a partir de dos PDFs reales (Visa y Amex de Daniela) -- no es el mismo banco/formato que `bna-gmail-watcher` (esos son mails, este es el PDF completo del resumen).

**⚠️ ACTUALIZADO ago-14: el endpoint `POST /api/pdf/santander` ya NO existe.** Se unificó con `bna-mp-pdf-importer` en un solo `POST /api/pdf/resumen` (auto-detecta Santander/Visa BNA/Mastercard BNA/MP por contenido, pedido de Martin: "un único ingreso para cualquier tipo de resumen"). El parser puro (`finance/santander_pdf_parser.py`) y `procesar_pdf_santander` (`services/pdf_estado_cuenta.py`) siguen intactos -- solo cambió el dispatcher que los llama, ahora `procesar_pdf_resumen`. Un solo botón "Elegir PDF" en `SubirResumenCards` (`Registros.jsx`), no dos. Ver detalle completo en `fincheck-arquitectura` y el commit `e44444a` (incluye un bug real de orden de detección encontrado al unificar). El resto de esta skill (parser, formato del PDF, reconciliación) sigue vigente.

## Arquitectura (3 archivos + lista de formatos)

```
finance/santander_pdf_parser.py     → formato original (ago-26): funciones puras detectar_tipo/titular/ultimos4, parsear_consumos
finance/santander_pdf_parser_v2.py  → formato nuevo (sep-26, ver más abajo): mismo contrato de funciones, texto distinto
services/pdf_estado_cuenta.py       → extraer_texto_pdf (pypdf) + procesar_pdf_santander (prueba _FORMATOS_SANTANDER en
                                        orden -- v1 primero, v2 después -- y usa el primero que reconozca el texto),
                                        llamado por procesar_pdf_resumen (dispatcher único, ver bna-mp-pdf-importer)
webapp/backend/pdf_import.py        → POST /api/pdf/resumen (UploadFile, requiere python-multipart) -- único endpoint, ya no /api/pdf/santander
```

**Por qué dos módulos y no uno que "sepa" los dos formatos**: el banco cambió la plantilla del PDF entre ago-26 y sep-26 sin avisar (mismo número de cuenta y tarjetas de Daniela, layout completamente distinto -- ver diferencias abajo). Ninguno reemplaza al otro: un PDF viejo reprocesado, o el banco volviendo a la plantilla anterior para alguna cuenta, tiene que seguir andando. `_FORMATOS_SANTANDER = (_santander_v1, _santander_v2)` en `pdf_estado_cuenta.py` es la lista completa -- si aparece un tercer formato, se agrega ahí (mismo contrato de 5 funciones: `detectar_tipo/titular/ultimos4/total_consumos`, `parsear_consumos`), no se toca ninguno de los anteriores.

## Formato nuevo (sep-26, `finance/santander_pdf_parser_v2.py`)

Verificado contra un Visa y un Amex reales de Daniela de sep-26 (mismas cuentas que el formato original, plantilla distinta). Diferencias clave:

- Encabezado `"Resumen Visa N° ..."` / `"Resumen American Express N° ..."` (no todo en mayúsculas como el viejo `\bVISA\b` suelto) -- el titular es la línea siguiente ("Castillo Daniela"), no lo que sigue a "IVA: CONSUMIDOR FINAL".
- Cada renglón trae la fecha completa `dd/mm/aa`, pero **se hereda por DÍA** (no por mes como el formato viejo): varios consumos del mismo día solo traen la fecha en el primero.
- La cuota es `"N de M"` (con la palabra "de"), no `"C.N/M"`.
- Cada renglón trae un `Comprobante` de 6 dígitos SIEMPRE presente justo antes del monto -- más confiable que la `referencia` alfanumérica del formato viejo, así que ni siquiera hizo falta el cuidado extra que tuvo el parser original con nombres de comercio con números (ver bug de "DIA TIENDA 366" abajo): el ancla es el comprobante de 6 dígitos pegado al "$", no un monto genérico.
- El corte del detalle es `"Movimientos de {TITULAR}"` ... `"Subtotal de {TITULAR} $ {total}"` (no `"Total Consumos de {TITULAR}"`).

Los dos PDFs reales reconciliaron EXACTO (suma de lo parseado = total declarado, 10/10 y 29/29 consumos). Tests: `tests/test_santander_pdf_parser_v2.py` (fixtures sintéticas, mismo criterio que el original de no commitear el historial real de Dani a git).

**Cierre/vencimiento actual, y la tolerancia de reconciliación (3-sep-26, mismo día que Dani subió el primer PDF real en producción)**: dos bugs reales encontrados apenas el formato nuevo llegó a producción (nunca antes se había visto un resultado exitoso de Santander en la webapp -- todos los intentos previos de Dani chocaban con "banco no reconocido"):

1. `procesar_pdf_santander` comparaba la reconciliación con `< 0.01` (exacto) en vez de `TOLERANCIA_RECONCILIACION` (10 pesos, ya usada por BNA Visa/Mastercard/MP) -- `limpiar_numero` trunca cada línea a entero, así que sumar ~29 líneas puede desviarse ~1 peso del total ya redondeado del PDF. Un PDF bien leído marcaba "no coincide". Fijo comparando con `<= TOLERANCIA_RECONCILIACION`, igual que los otros 3 importadores.
2. El resultado de Santander nunca incluía `fecha_cierre`/`fecha_vencimiento` (el frontend los mostraba como "No detectada", cuando en realidad el importador nunca los calculaba) -- pero el PDF los trae clarísimos en el encabezado ("Cierre actual"/"Vencimiento actual", ver `_RE_CIERRE_ACTUAL`/`_RE_VENCIMIENTO_ACTUAL` en `santander_pdf_parser_v2.py`, funciones `detectar_cierre`/`detectar_vencimiento`). `procesar_pdf_santander` ahora los llama vía `getattr` (el formato viejo no los implementa, sigue devolviendo `None` sin romper) y arma el bucket `"mes"` (ej. "sep-26") a partir del mes de vencimiento con `finance.utils.MESES`, igual formato que el resto del proyecto. **Ojo**: esto es puramente informativo para el resumen que ve el usuario -- a diferencia de BNA, Santander sigue SIN disparar ninguna escritura en `VENCIMIENTOS`/`CARGAS MANUALES` (fuera de alcance a propósito, ver arriba "Alcance actual").

Frontend: botón único "Elegir PDF" en `SubirResumenCards` (`webapp/frontend/src/personal/Registros.jsx`), sube vía `api.importarPdfResumen` (en `lib/api.js`, **no pasa por `request()`** -- un upload multipart no lleva `Content-Type` a mano, y `request()` siempre lo fuerza a `application/json`).

## Extracción de texto: `pypdf`, no `pdfplumber`

`pypdf>=6.14.2` ya era dependencia del proyecto (estaba en `requirements.txt` sin usarse en ningún lado) y su `page.extract_text()` preserva el layout tabular del resumen razonablemente bien -- no hizo falta sumar `pdfplumber` ni ninguna otra librería nueva. Se probaron las dos contra los PDFs reales antes de decidir; ambas dan un resultado utilizable, pypdf ganó por no ser una dependencia nueva.

## Formato real del PDF (verificado, no inventado)

Visa y Amex comparten la MISMA plantilla de Santander Río -- solo cambia el encabezado con la marca. Cada renglón de consumo:

```
{dia} {referencia} {*|K} {comercio} [C.{n}/{total}] {monto}[ {monto_usd}]
```

- **El año+mes aparece solo en el primer renglón de cada mes** ("25 Noviem.", "26 Mayo") -- las líneas siguientes lo heredan hasta el próximo encabezado. Se distingue porque el token después del día es alfabético (nombre de mes) vs numérico (número de comprobante) -- una continuación nunca puede matchear por accidente el patrón de encabezado.
- **El monto de una cuota (`C.n/total`) YA es el importe de ESA cuota**, no el total de la compra -- a diferencia del mail de Santander (`finance/santander_parser.py`, notificación por Gmail), acá NO hay que dividir por nada, el PDF ya lo hace.
- **Todo lo que sigue a `"Total Consumos de {TITULAR}"` es intereses/Plan V/legales**, nunca un consumo nuevo -- `parsear_consumos` corta ahí ANTES de iterar líneas, así el texto legal de las páginas siguientes (varias, largo) no tiene ninguna chance de matchear el patrón de línea por coincidencia.
- El bloque de detalle puede **partirse entre páginas** sin repetir el separador `___` -- concatenar el texto de TODAS las páginas antes de parsear (no por página).

## Dos bugs reales encontrados al validar contra el PDF real (fijos, con test de regresión)

1. **Un monto genérico (`[\d.,]+`) matcheaba de más un número dentro del propio nombre del comercio** -- "DIA TIENDA 366" (una sucursal con número) hacía que la descripción no-greedy cortara en "366" tomándolo como importe, dejando el importe REAL como un "monto_usd" descartado. Fix: `_RE_MONTO` exige el patrón completo de plata argentina (miles con punto, coma y dos decimales exactos: `\d{1,3}(?:\.\d{3})*,\d{2}`) -- un número sin coma de centavos nunca puede ser el monto.
2. **`pypdf` extrae "AMERICAN  EXPRESS" con doble espacio** (letter-spacing del PDF original) -- un espacio literal en el regex de detección de tipo no matcheaba, `detectar_tipo` devolvía `None` para todos los Amex. Fix: `AMERICAN\s+EXPRESS` en vez de un espacio fijo, y comparación por prefijo (`startswith("AMERICAN")`) en vez de igualdad exacta al decidir "AMEX".

Si el banco cambia el formato del PDF, revisar esto primero con un PDF real nuevo -- no adivinar el patrón.

## Reglas de negocio

- **Dedup sin "vistos"**: a diferencia de MP/Gmail (polling recurrente, necesitan recordar qué ya vieron), acá cada subida es una acción puntual del usuario. `registrar_movimiento_detectado` hace upsert por id y `_clasificar_y_registrar` consulta además si ese id ya existe como `transactions.external_ref` activo con `source='gastos_tc'`; esto cubre resoluciones directas que nunca tuvieron una fila RESUELTO en `detected_movements`. El id es `pdf-santander-{ultimos4}-{referencia}` (el número de comprobante del banco, único por tarjeta).
- **Aviso de titular, no bloqueo**: si el nombre extraído del PDF (`"CASTILLO DANIELA"`) no se parece al `nombre` configurado de la cuenta logueada (`USUARIOS_WEBAPP[email].nombre`), el backend devuelve `titular_coincide: false` pero **igual deja los consumos pendientes** -- la persona decide en Registros si sigue. No se rechaza de plano porque el nombre configurado puede no coincidir textualmente con el del banco (apodos, orden nombre/apellido).
- **Categorización**: mismo mecanismo que MP/mails de banco -- `DICCIONARIO BOT` primero, `ClaudeService.clasificar_gasto` como fallback. Cero código nuevo de clasificación.
- **Reconciliación, no bloqueante**: la skill hermana `cargar-resumen-dani-sheets` exige que la suma de los consumos itemizados dé EXACTAMENTE el `"Total Consumos de {TITULAR}"` que el propio PDF declara -- mismo criterio acá (`detectar_total_consumos` + comparación en `procesar_pdf_santander`), pero como acá no hay una conversación para "frenar y preguntar", si no cierra se avisa en el toast (`reconciliado: false`, con `total_declarado`/`total_parseado`) y los consumos IGUAL quedan pendientes -- la persona decide en Registros si falta algo antes de aceptar todo.
- **Alcance actualizado (3-sep-26, solo formato nuevo)**: itemiza consumos (deja pendiente en MOVIMIENTOS DETECTADOS) Y, en paridad con BNA Visa/Mastercard, actualiza sola el bruto de tarjeta (`actualizar_bruto_tarjeta`, "Total a pagar" del encabezado → `fincheck.manual_charges`) y VENCIMIENTOS (`upsert_vencimiento`, "Vencimiento actual" → `card_statements`, alimenta el aviso de "vence pronto" en Hoy; desde el 29-oct-26 también "Próximo cierre"/"Próximo vencimiento" → `next_closing_date`/`next_due_date`, vía `detectar_proximo_cierre`/`detectar_proximo_vencimiento`, ver `bna-mp-pdf-importer`). Ninguno de los dos bloquea el import si falla -- los consumos igual quedan pendientes. Sigue SIN automatizar CATEGORÍAS/CUOTAS real/PROY vs REAL/neteo de impuestos (eso quedó para el circuito de Martin, `cargar-resumen-mati-sheets`, tarjetas y formato de PDF distintos). El formato viejo (`santander_pdf_parser.py`, ver arriba) no expone ni "Total a pagar" ni "Vencimiento actual" en ese layout -- para un PDF con esa plantilla, ninguna de las dos automatizaciones corre (getattr con fallback, no rompe).

## Ojo: el consumo en USD (ej. OpenAI) SÍ queda como pendiente acá

`cargar-resumen-dani-sheets` (regla 3) dice explícitamente que el consumo en dólares de Dani (suscripción OpenAI ChatGPT) NO se itemiza en pesos -- se paga en USD, fuera del circuito de GASTOS TC. Este importador no replica ese filtro: como TODO queda pendiente para revisión humana en Registros (nunca escribe nada solo), la línea de OpenAI también aparece como candidato -- quien revisa simplemente la ignora, igual que ya hace a mano hoy. No es un bug, es la diferencia entre "escritura automática filtrada" (la skill) y "bandeja de pendientes sin filtrar, decide la persona" (este importador).

## Ojo: no es lo mismo que el Visa/Master de `cargar-resumen-mati-sheets`

Los PDFs reales usados para construir esto (Visa + Amex de **Daniela**, Santander Río) tienen un formato de texto distinto al que describe `cargar-resumen-mati-sheets` para el Visa/Mastercard de **Martin** ("fecha dd.mm.aa" ahí vs "26 Mayo 28..." acá) -- son bancos/tarjetas distintas, no el mismo parser sirve para los dos. **Actualización (ago-4): el importador equivalente para las tarjetas propias de Martin (Visa/Mastercard BNA + Mercado Pago) ya está construido** -- ver skill `bna-mp-pdf-importer`, mismo patrón de itemizar-a-pendiente pero endpoint y parsers separados (formato de PDF totalmente distinto).

Tests: `tests/test_santander_pdf_parser.py` (parser puro, fixtures sintéticas -- mismo formato real pero sin los montos/comercios reales de Dani, para no commitear su historial de gastos a git), `tests/test_pdf_estado_cuenta.py` (orquestación), `tests/test_webapp_backend.py::TestImportarPdfSantander` (endpoint).
