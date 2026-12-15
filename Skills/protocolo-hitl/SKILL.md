---
name: protocolo-hitl
description: Protocolo Human-in-the-Loop para cambios de código y de skills en Fincheck -- etapas, gates de aprobación explícitos y separados (contrato, alcance, comportamiento financiero, migraciones, escrituras reales, skills compartidas, dependencias, commit, push, deploy, backfills), y cuándo aplicar el ciclo completo de evaluación de una skill vs. una edición liviana. Usar cuando el usuario hable de HITL, human-in-the-loop, "antes de aplicar esto revisemos", gates de aprobación, protocolo de cambios, o pida evaluar/mejorar una skill formalmente. También el punto de referencia para no re-litigar si conviene adoptar LangGraph/CrewAI/OpenHands (ver `references/decisiones.md`).
---

# Protocolo Human-in-the-Loop de Fincheck

1-sep-26: formalización de un protocolo que ya se venía siguiendo de facto (memoria de sesión + criterio del agente + `AGENTS.md`), después de que Martin pidiera evaluar si convenía adoptar una plataforma de orquestación (LangGraph/CrewAI/OpenHands) para esto. La decisión de fondo (no adoptar ninguna, formalizar el workflow actual como skill) está en `references/decisiones.md`, con la evidencia que la sustenta -- no repetirla acá.

Esta skill es el protocolo GENERAL (código y skills). Para el proceso específico de mantener las skills al día con el código, ver `actualizar-skills` -- esta skill decide CUÁNTO rigor aplicar a esa tarea, no reemplaza sus pasos mecánicos.

## Las etapas (código o skill, misma forma)

```
idea del usuario
  → investigación (solo lectura -- no se edita nada en esta etapa)
  → diseño/contrato: alcance, archivos afectados, riesgos, criterio de aceptación
  → APROBACIÓN del contrato
  → implementación (UN SOLO editor activo a la vez -- ver "Aislamiento" abajo)
  → tests específicos + suite relevante
  → revisión independiente, en solo lectura, de OTRO agente/modelo
      (nunca el mismo agente que implementó revisándose a sí mismo)
  → corrección de lo que encuentre la revisión
  → APROBACIÓN final del cambio
  → commit          (gate separado, explícito)
  → push            (gate separado, explícito)
  → deploy/aplicar   (gate separado, explícito -- migración, backfill, instalación)
```

Los roles (investigador, diseñador, implementador, revisor, verificador) son lógicos, no personas ni agentes fijos -- puede ser el mismo agente en momentos distintos, pero **revisor y verificador se mantienen conceptualmente separados incluso cuando los hace el mismo agente**: revisor busca errores/regresiones/desvíos del plan mirando el código; verificador corre pruebas y presenta evidencia de que corren. No alcanza con una sola pasada que mezcle las dos cosas.

## Qué queda como evidencia en cada transición

Un gate no está "cumplido" porque el agente diga que lo está -- tiene que quedar un artefacto verificable:

| Transición | Evidencia que debe quedar |
|---|---|
| Diseño → aprobación | El contrato en texto (alcance, archivos, riesgos) visible ANTES de que el usuario apruebe -- no implementar y describir después. |
| Implementación → tests | Output real del test runner (`scripts/test_compacto.py`), no "debería andar". |
| Tests → revisión independiente | El otro agente/modelo corrió sobre el código real (no un resumen de lo que se hizo) y devolvió hallazgos concretos con archivo:línea, no una aprobación genérica. |
| Revisión → corrección | Cada hallazgo con un veredicto explícito (corregido / no aplica / riesgo aceptado con motivo) -- ver ejemplo real abajo. |
| Corrección → aprobación final | Tests vueltos a correr después de corregir, no solo antes. |
| Aprobación → commit/push/deploy | Cada uno es un gate propio -- aprobar el cambio no aprueba automáticamente desplegarlo. Ver caso real: el 1-sep-26 se aplicó una migración a Postgres y recién DESPUÉS, por separado, se hizo el commit+push+deploy del código. |

**Evidencia diferenciada** (no tratarlas como intercambiables al reportar):
- **Inspección de código** (leer el diff, el archivo) -- confirma que el código dice lo que dice, no que funciona.
- **Tests locales** -- confirma que el comportamiento esperado se ejecuta en el entorno de prueba (mocks, fixtures).
- **Validación real** -- correr contra Postgres/Sheets real, un insert+delete de prueba, un curl al servicio deployado. Es la única que confirma producción.

## Gates deterministas (nunca los aprueba el LLM solo)

Estos ya están en `AGENTS.md` de forma implícita -- acá se listan explícitamente como gates del protocolo:

- **Comportamiento financiero**: no se toca sin entender el flujo completo (productores, transformaciones, persistencia, consumidores, controles) -- `AGENTS.md`.
- **Migraciones/esquema**: revisión independiente ANTES de aplicar a producción. Caso real que lo justifica: la migración `0038` (1-sep-26) copiaba `audit_row_change()` desde una versión vieja del trigger de auditoría -- de aplicarse así habría roto el tageo de tarjetas en silencio por SEGUNDA vez (mismo incidente que ya pasó el 26-ago-26). La revisión independiente lo encontró antes de tocar Postgres real.
- **Escrituras sobre datos reales** (Sheets, Postgres de producción): confirmación explícita del usuario, no implícita en "aprobá el plan".
- **Skills compartidas**: un cambio a una skill que otras referencian (ej. `finance-utils`, `fincheck-arquitectura`) necesita releer el archivo completo después de editar, no solo el diff (ver `actualizar-skills`, Paso 4).
- **Dependencias/instalaciones nuevas**: gate propio, nunca implícito en "implementá esto".
- **Backfills, reconciliaciones, tareas productivas** (escribir/corregir datos ya persistidos, no solo agregar código nuevo): gate propio, más estricto que un fix de código -- un backfill mal alcanzado puede pisar una decisión manual del usuario (ver memoria `feedback_no_seed_scripts_para_evitar_hardcodeo` para el motivo original de esta cautela).
- **Commit / push / deploy**: tres gates separados, no uno. Aprobar el código no aprueba desplegarlo.
- **Reanudación tras una interrupción** (una tarea que quedó a mitad de camino en una sesión anterior): no asumir que el estado documentado en memoria/skill sigue siendo el estado real -- releer el checkout antes de continuar (mismo criterio que "verificar contra un PDF real antes de tocar un regex" en `bna-mp-pdf-importer`, aplicado acá a cualquier estado persistido).

## Aislamiento: un solo editor activo

En la práctica de este proyecto (Claude Code, sesión por worktree, permisos por tool-call) esto ya está bastante cubierto sin necesidad de infraestructura extra: una sesión activa edita, otra (Codex u otro agente) audita en paralelo en modo lectura. La regla explícita para no perderla si el flujo de trabajo cambia: **nunca dos agentes editando el mismo archivo a la vez**; investigación y revisión sí pueden correr en paralelo entre sí y con la implementación, siempre que no escriban.

## Nivel de rigor para una skill: dos niveles, no uno

No todo cambio a una skill necesita el ciclo de evaluación completo (inventario, ejemplos positivos/negativos reales, medición antes/después, comparación explícita). Calibrar por lo que cambia, no aplicar el mismo proceso siempre (Codex, revisando esta misma skill el 1-sep-26: "'liviano' no debería significar ausencia total de evidencia" -- el nivel liviano sigue necesitando alguna comprobación proporcional, no ninguna).

**Nivel liviano** -- leer, editar, confirmar que no contradice una sección existente, commitear. Aplica cuando el cambio:
- Agrega un hallazgo/bug ya confirmado (un "Gotcha real (fecha)" nuevo).
- Actualiza una referencia, columna de hoja, o nombre de archivo que cambió.
- Es una corrección inequívoca (un dato que quedó mal, un typo).

No cambia CUÁNDO se dispara la skill ni QUÉ recursos carga -- solo agrega o corrige contenido dentro de una estructura que ya funciona.

**Nivel completo** -- inventario de la skill y sus recursos, ejemplos reales positivos Y contraejemplos donde NO debería activarse, medición de la versión actual, comparación explícita antes/después con los MISMOS casos, diff conceptual presentado para aprobación antes de aplicar. Reservado para:
- Skills que Claude **elige entre varias** por disparo semántico (el frontmatter `description` decide si se activa) -- ahí un falso disparo o un no-disparo es un costo real, no cosmético.
- Cambios que tocan el disparo/routing, no solo el contenido.
- Rediseños de fondo (progressive disclosure, reestructurar en `references/`) -- ver `Skills/ledger-recurrencias/` como precedente ya ejecutado (17.026 → 2.053 tokens, ~88% menos, sin perder reglas operativas).

Precedente de nivel liviano ya ejecutado el mismo día: las 3 ediciones a `bna-mp-pdf-importer`/`fincheck-arquitectura` del 1-sep-26 (agregar hallazgos de bugs reales ya confirmados y probados con tests, sin tocar el frontmatter ni cuándo se dispara la skill).

## Piloto de nivel completo (pendiente de elegir)

Martin pidió no reusar `ledger-recurrencias` (ya optimizada, sesgaría el resultado). Candidatas discutidas con Codex el 1-sep-26, ninguna confirmada todavía contra el checkout real:
- `fincheck-arquitectura` -- es la skill router hacia varias otras, permite medir activación correcta/omisiones/sobrecarga de contexto sin tocar nada financiero.
- `diccionario-clasificacion` -- límites semánticos con carga/estados/pagos, errores potencialmente más observables.

Antes de elegir: confirmar con evidencia real de activaciones (no solo razonamiento) cuál es mejor candidata -- ver `references/decisiones.md` para el registro de esta discusión pendiente.
