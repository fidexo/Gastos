---
name: actualizar-skills
description: Mantiene el set de skills del proyecto (carpeta Skills/) al día con el código real — al cerrar una sesión de cambios, revisa qué skills quedaron desactualizadas (reglas de negocio que cambiaron, bugs reales nuevos, archivos movidos/creados) y las actualiza; si aparece una feature o archivo que no encaja en ninguna skill existente, crea una nueva siguiendo el formato del proyecto. Usar cuando el usuario pida "actualizá las skills", "revisá que las skills estén al día", "hace falta una skill nueva para esto", o al terminar una sesión grande de trabajo antes de cerrar.
---

# Mantenimiento de las skills del proyecto

Esta skill es sobre las skills MISMAS (los archivos `Skills/*/SKILL.md` de este repo) — no sobre la memoria de Claude entre conversaciones (`memory/`, gestionada por el sistema de auto-memoria), que es un sistema totalmente distinto y esta skill no la toca.

## Cuándo correr esto

- El usuario lo pide explícito ("actualizá las skills", "¿hace falta una skill nueva?").
- Al cerrar una sesión que tocó código real (no aplica a sesiones de solo lectura/consulta) — mismo espíritu que correr `auditoria-codigo` antes de dar algo por terminado, pero para la documentación en vez del código.
- Justo después de resolver un bug real no trivial (algo que costó tiempo encontrar) — esos son exactamente los que valen la pena dejar como "Gotcha" para no repetirlos.

## Paso 1 — Mapear qué cambió contra qué skill lo cubre

No hay que adivinar: `fincheck-arquitectura` ya tiene una tabla ("Cuándo usar cada skill del proyecto") que mapea temas → skill. Para cada archivo que se tocó en la sesión:

1. `grep -rln "nombre_del_archivo\.py\|NombreDeLaClase\|nombre_de_la_hoja" Skills/*/SKILL.md` — si aparece en alguna skill, esa skill es candidata a revisión.
2. Si el archivo/feature NO aparece en ninguna skill, es candidato a (a) sumarse a una skill existente que cubra el área adyacente, o (b) una skill nueva — ver Paso 3 para el criterio.

Chequeo rápido de cobertura (todo archivo de código debería aparecer en al menos una skill, salvo los genéricamente transversales como `finance/utils.py` que ya tiene la suya):

```bash
for f in handlers/*.py services/*.py finance/*.py ui/*.py; do
  nombre=$(basename "$f")
  if ! grep -rlq "$nombre" Skills/*/SKILL.md 2>/dev/null; then
    echo "SIN COBERTURA: $f"
  fi
done
```

Un resultado no vacío no es automáticamente un problema (puede ser un archivo chico, de soporte, sin lógica propia) — pero cada uno vale una mirada: ¿este archivo tiene su propia lógica de negocio o bugs reales que documentar, o genuinamente no necesita skill?

## Paso 2 — Qué actualizar en una skill existente

Edición quirúrgica, no reescritura completa (mismo criterio que el resto del proyecto):

- **Frontmatter `description`**: ¿el área ganó un comando, columna de hoja, o archivo nuevo que un usuario futuro nombraría al pedir ayuda? Si no está en la `description`, la skill no se va a activar cuando haga falta — agregar el término nuevo ahí, no solo en el cuerpo.
- **Secciones de estructura de datos** (columnas de una hoja, nombres de campo, flujo de botones): si cambiaron, actualizar in-place. Estas quedan obsoletas rápido porque describen el estado de una hoja de Sheets que sigue mutando.
- **Gotchas**: un bug real nuevo se AGREGA como entrada nueva ("Gotcha real (fecha)"), nunca reemplaza uno viejo — documentan incidentes distintos aunque sean del mismo estilo de bug (ver ejemplo real: el bug de Markdown sin escapar aparece documentado por separado en `bna-gmail-watcher`, `deshacer-sistema` y `finance-utils`, cada uno con su propio caso concreto, en vez de un solo lugar genérico).
- **Diagramas de arquitectura de archivos**: si se agregó un archivo nuevo al área (ej. un handler nuevo), sumarlo al diagrama ASCII de la skill correspondiente.

## Paso 3 — Skill nueva vs. extender una existente

- **Vive en el mismo archivo, o en un archivo directamente acoplado (mismo sheet, mismo handler padre) a una skill existente** → extender esa skill. Ejemplo real: el flujo "¿es compartido?" de consumos BNA (`handlers/revision_compartidos.py`, columnas nuevas de `MAILS_BNA`) se sumó a `bna-gmail-watcher` en vez de crear una skill aparte, porque comparte hoja y archivo padre (`bna_callbacks.py`) con lo que esa skill ya cubría.
- **Es un área genuinamente nueva, sin hogar natural, con su propia lógica de negocio o ya acumuló un bug real** → skill nueva. Estructura a seguir (copiar el patrón de cualquier skill existente, ej. `pagos-sistema` o `bna-gmail-watcher`):
  ```
  ---
  name: nombre-kebab-case
  description: Qué hace (1-2 oraciones) + "Usar cuando el usuario hable de X, Y, Z" con los términos EXACTOS que un usuario diría (comandos, nombres de hoja, nombres de función clave).
  ---

  # Título

  Contexto breve de qué es y por qué existe.

  ## Arquitectura / archivos involucrados
  ## Reglas de negocio (el "por qué" de las decisiones no obvias)
  ## Gotchas ya resueltos (bugs reales, uno por entrada, con fecha)
  ```
- **Después de crear una skill nueva, dos pasos obligatorios en `fincheck-arquitectura`** (ya es una regla ahí — repetida acá para que no se pierda si se llega a esta skill directo sin pasar por esa): agregar una fila a la tabla de ruteo, Y agregar el nombre a la lista de skills del propio frontmatter de `fincheck-arquitectura`.

## Paso 4 — Verificación antes de dar por terminado

1. Releer el archivo COMPLETO de cada skill tocada (no solo el diff) — confirmar que no quedó una sección vieja contradiciendo la nueva (ej. un gotcha que describe un comportamiento que la actualización de arriba acaba de cambiar).
2. Confirmar que el frontmatter (`description`) sigue siendo coherente con el cuerpo — es lo primero (a veces lo único) que se lee para decidir si activar la skill.
3. Si se creó una skill nueva, correr el chequeo de cobertura del Paso 1 de nuevo — el archivo que la motivó ya no debería aparecer como "SIN COBERTURA".
4. No hace falta correr tests ni `pyflakes` acá (esto es documentación en Markdown, no código) — pero si algún gotcha nuevo describe un bug de código que todavía no tiene test de regresión, considerar avisar/sugerir uno (no es obligación de esta skill escribirlo, es de `auditoria-codigo`/el trabajo de código en sí).
