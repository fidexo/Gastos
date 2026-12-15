---
name: finance-utils
description: Módulo de utilidades compartidas (finance/utils.py) — MESES, mes_actual, mes_anterior, esc_md, norm, fmt_pesos, parse_fecha, resolver_filas_por_etiqueta, mes_a_serial, limpiar_numero. Usar SIEMPRE antes de escribir una función nueva de fecha/formato/normalización de texto en cualquier archivo del bot, y cuando el usuario hable de código duplicado, "otra copia de _mes_actual/_esc_md/_norm", consolidación de utilidades, o números de fila hardcodeados que se rompen cuando se insertan filas nuevas.
---

# finance/utils.py — fuente única, no crear copias locales

Antes de escribir CUALQUIERA de estas funciones en un archivo nuevo o existente, revisar si ya está acá. **Regla dura: nunca definir una copia local** — importar de `finance.utils`, con alias si el archivo ya usa un nombre con guion bajo (`_mes_actual`, `_esc_md`, etc.) para no tocar los call sites existentes.

## Qué hay

| Función | Qué hace | Firma |
|---|---|---|
| `MESES` | Lista de 12 abreviaturas (`"ene"`...`"dic"`) | constante, no función |
| `mes_actual()` | Mes de hoy en formato `"mmm-aa"` | `() -> str` |
| `mes_anterior(mes_str)` | Mes previo a uno dado, cruza año correctamente (ene-26 → dic-25) | `(str) -> str` |
| `esc_md(texto)` | Escapa Markdown legacy de Telegram (`_ * \` [`). Tolera `None`/vacío, los pasa tal cual | `(Any) -> str \| None` |

⚠️ **`esc_md` no es solo para datos dinámicos (comercios, descripciones libres) — cualquier STRING FIJO que se escriba en el código y contenga `_`/`*`/`` ` ``/`[` también lo necesita** si va en un mensaje con `parse_mode="Markdown"`. Confundir "esto es texto mío, no dato externo" con "no hace falta escapar" causó bugs reales el mismo día (jul-26) en 3 archivos distintos: `/ayuda` mencionando `/resumen_anual` sin escapar (`handlers/commands.py`), `MAILS_BNA` sin escapar en `handlers/deshacer.py`, y en el propio `bna_callbacks.py` (nombres de comercio tipo `MERPAGO*X`). Ver detalle de cada caso en `bna-gmail-watcher` (gotcha #1) y `deshacer-sistema`. Antes de agregar un mensaje nuevo con `parse_mode="Markdown"`, revisar CADA string fijo interpolado (no solo las variables) por estos 4 caracteres.
| `norm(s)` | minúsculas + sin tildes (vía NFD), para matching de texto libre | `(str) -> str` |
| `fmt_pesos(v)` | `$1.234.567` (separador de miles con punto) | `(float) -> str` |
| `parse_fecha(v)` | Fecha desde lo que devuelva gspread: texto `"jul-26"`, ISO, `dd/mm/aaaa`, o serial de Sheets | `(Any) -> date \| None` |
| `resolver_filas_por_etiqueta(columna_a, etiquetas)` | Busca cada etiqueta (texto exacto, insensible a mayúsculas) en una columna y devuelve `{clave: fila}` — reemplaza números de fila hardcodeados | `(list, dict) -> dict` |
| `mes_a_serial(mes_str)` | Serial de Excel/Sheets (días desde 30-dic-1899) del 1° del mes dado, ej. `"jul-26"` | `(str) -> int` |
| `limpiar_numero(texto)` | Limpia un monto en texto libre (miles con punto/coma, decimales, `"25k"`/`"2mil"`, negativos con `-`/paréntesis) a `int` | `(str) -> int` |

⚠️ **`mes_a_serial`/`limpiar_numero` vivían en `SheetsService` (9-sep-26, onboarding Fase 1, lote 2, tajada B1) -- se movieron acá porque eran cálculo puro (`mes_a_serial` ya era `@staticmethod`; `limpiar_numero` no usaba `self`), sin ninguna dependencia de gspread. `SheetsService.mes_a_serial`/`SheetsService().limpiar_numero(...)` siguen existiendo como wrapper de compatibilidad para sus ~80 callers legacy (bot, scripts) -- no hace falta migrarlos, pero código NUEVO en `webapp/backend/` debe importar de acá directo, no instanciar/pasar un `SheetsService` solo para esto (era, de hecho, lo único que forzaba `Depends(servicios)`/`USUARIOS_WEBAPP` en varios endpoints -- ver memoria `plan_onboarding_postgres_only_sin_sheets`).

⚠️ **Bug real (jul-29): `parse_fecha` descartaba en silencio cualquier columna de septiembre.** El regex exigía exactamente 3 letras para la abreviatura del mes (`ene`, `feb`, ..., `dic` — todos naturalmente de 3), pero Google Sheets con locale `es_AR`/`es_MX` formatea septiembre como **"sept"** (4 letras) en headers tipo `mmm-yy`. Con el regex viejo, `parse_fecha("sept-26")` devolvía `None` — cualquier código que arme `meses`/`cols` iterando el header de una hoja simplemente SALTEABA esa columna sin ningún error ni warning, como si no existiera (los dos ejemplos originales de este bug, `DashboardService._leer_todo` y `SheetsService._sync_leer_resumen_proyectado`, ya no existen -- ambos se retiraron en sesiones posteriores al migrar a Postgres, el bug de fondo en `parse_fecha` sigue siendo la lección real). Detectado al armar `RESUMEN_PROYECTADO` (ver skill `bna-gmail-watcher`) contra el Sheet real de Dani, que tenía una columna "sept-26". Fix: el regex acepta `{3,4}` letras, y si el resultado de 4 letras no matchea `MESES` (todos de 3), se trunca a las primeras 3 antes de reintentar. La salida normalizada siempre queda en 3 letras (`"sep-26"`), no reproduce el "sept" del header crudo.

## `resolver_filas_por_etiqueta` — por qué existe (julio 2026)

`RESUMEN_FILAS` (en `finance/constants.py`) tenía números de fila fijos (`"ingresos": 47`, `"saldo": 48`, etc.) que se rompieron cuando alguien insertó filas nuevas ("Reintegro Papá (Visa)", "Reintegro Tomas (Visa)") arriba de INGRESOS/SALDO en la hoja real — el código siguió leyendo esas filas viejas sin darse cuenta, mostrando el valor de OTRO concepto (`Papá (Financiación Visa)` = $300.000) como si fuera "Ingresos". El bug afectaba `/resumen`, el botón "Ver Resumen", y `/dashboard` por igual, porque los tres leían de la misma constante — y encima daba un número que **parecía plausible** (Saldo mostraba $250.000, que coincidía por casualidad con la cuota de Tomas), así que costó notarlo.

Se reemplazó `RESUMEN_FILAS` por `RESUMEN_ETIQUETAS` (el texto real de columna A: `"INGRESOS"`, `"SALDO"`, `"TOTAL MÍO"`, etc., en `finance/constants.py`) + esta función, que busca cada etiqueta EN VIVO cada vez que se lee el resumen. Inmune a que se inserten filas arriba en el futuro. Si una etiqueta no se encuentra, esa clave queda afuera del resultado (el caller decide cómo manejarlo — los callers actuales, `services/dashboard.py` y `handlers/consultas.py`, la loguean como warning y devuelven 0 en vez de romper).

`PROYECCION_FILAS` (números de fila fijos para la lectura Sheets de PROYECCIÓN) se borró el 2-sep-26 junto con el mecanismo manual de "Adelanto" que lo usaba — ver skill `proyeccion-adelanto`. El motor productivo de PROYECCIÓN (`services/proyeccion_db.py`, usado por la webapp) es Postgres, no lee esa constante. Si en el futuro se necesita leer filas fijas de una hoja de Sheets de nuevo, aplicar directamente el patrón por etiqueta de arriba en vez de repetir el error de `RESUMEN_FILAS`.

## Patrón de import (con o sin alias)

```python
# Si el archivo NO tenía copia local antes (nombre limpio):
from finance.utils import mes_actual, esc_md, norm

# Si el archivo YA llamaba a su propia versión con guion bajo (caso más común
# en este proyecto — la mayoría de los archivos históricos usan _mes_actual,
# _esc_md, etc.) — usar alias para no tocar ningún call site:
from finance.utils import mes_actual as _mes_actual, esc_md as _esc_md
```

## Gotcha real (pasó, cuesta tiempo si se repite)

Antes de borrar el import de `datetime` (u otro) al migrar una función local a `finance.utils`, **revisar si el archivo tiene OTRA función que también lo necesita**. Pasó dos veces en la migración de julio-2026: `bna_callbacks.py` y `mp_callbacks.py` tenían cada uno una función `_meses_recientes()` (o similar, con nombre distinto a `_mes_actual` así que no se detecta buscando por nombre) que también usa `datetime.now()` y su propia lista de meses — al sacar `_mes_actual` casi se rompe el import de `datetime` sin darse cuenta. Antes de tocar imports: `grep -n "datetime\." archivo.py` (o el módulo que corresponda) para ver **todos** los usos, no solo los de la función que se está migrando.

## Cómo detectar una copia local que se escapó

```bash
grep -rn "^def _esc_md\b\|^def _esc\b\|^def escape_md\b\|^def _mes_actual\b\|^def _mes_anterior\b\|^def _norm\b\|^def _f\b\|^def _parse_fecha\b" . --include="*.py" | grep -v "finance/utils.py"
```
Vacío = OK. Cualquier resultado es una copia que debería migrarse. Ver skill `auditoria-codigo` para el análisis completo (esto es solo el caso puntual de estas funciones).

## Historial (por qué existe este módulo)

Se creó hace varias sesiones con la intención de consolidar, pero la migración quedó a mitad de camino durante mucho tiempo: el módulo existía con las funciones ya escritas, pero **ningún archivo las importaba** — cada archivo seguía con su propia copia. La migración completa (11 archivos: `messages.py`, `callbacks.py`, `pagos.py` ×2, `bna_callbacks.py`, `mp_callbacks.py`, `bna_parser.py`, `gmail_watcher.py`, `proyeccion.py` ×2, `keyboards.py`) se terminó en julio 2026, eliminando ~15 definiciones redundantes. `mes_anterior` fue el último caso: quedó sin usar hasta que se conectó a `ejecutar_comparacion` (`handlers/messages.py`, julio 2026), que hasta entonces tenía su propia copia bajo el nombre `_mes_anterior` sin que la búsqueda por nombre exacto la detectara en la primera pasada de auditoría (mismo problema del gotcha de arriba, pero a nivel de nombre de función en vez de nombre de import). **`handlers/messages.py` ya no existe** (borrado el 25-ago-26, "bot solo informativo") -- esto queda como historia de por qué `mes_anterior` vive en este módulo, no como un consumidor vigente a verificar.
