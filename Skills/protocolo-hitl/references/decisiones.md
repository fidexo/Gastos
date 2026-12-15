# Registro de decisiones del protocolo HITL

Registro compacto, no el informe exhaustivo original -- Codex (1-sep-26): "conviene conservar una versión breve y auditable de la decisión: problema, alternativas descartadas, evidencia, límites y condiciones que obligarían a reevaluar, para evitar repetir esta discusión o convertir la conclusión en tradición oral." Cada entrada nueva se agrega, ninguna reemplaza a la anterior.

## 1-sep-26: no adoptar LangGraph/CrewAI/OpenHands ahora

**Problema evaluado:** si formalizar el proceso de desarrollo de Fincheck (código y skills) con una plataforma de orquestación multiagente, a partir de un prompt largo que Martin armó con Codex el fin de semana (5 roles lógicos, 5 alternativas, 18 ejes de comparación, ciclo de evaluación de skills en 12 pasos).

**Decisión:** no instalar ninguna plataforma. Formalizar el workflow actual (Claude implementa, Codex revisa en solo lectura, gates explícitos separados antes de commit/push/deploy) como skill (`protocolo-hitl`, este archivo vive ahí al lado).

**Evidencia que sustenta la decisión (operacional, del mismo día, no hipotética):**
- Fix real de dedup de `resumen_nro` en el importador de Mastercard (`services/pdf_estado_cuenta.py::procesar_pdf_bna_master`, ver `bna-mp-pdf-importer`): implementado, revisado por Codex en modo solo lectura ANTES de tocar Postgres de producción. Encontró 4 problemas reales, uno bloqueante -- la migración `0038` copiaba `audit_row_change()` desde una versión vieja (0026) del trigger de auditoría en vez de la vigente (0031, que ya sumaba `card_aliases`). De haberse aplicado así, habría roto el tageo de tarjetas en silencio por SEGUNDA vez (mismo incidente real del 26-ago-26). Corregido, retesteado (166 tests), recién ahí aplicado.
- Segundo bug real encontrado el mismo día, mismo patrón (Codex, pedido explícito de "buscar otra mejora"): el importador de Mercado Pago asumía siempre el año calendario actual para fechas sin año impreso -- pisaba en silencio una carga manual real ("Tarjeta MP") de la que depende `/pagos` al procesar un resumen de diciembre con vencimiento en enero. Corregido con `_inferir_anio_cercano`, 6 tests nuevos.
- Los dos ciclos completos (investigar → implementar → revisión independiente → corregir → aprobar → aplicar) funcionaron sin ninguna orquestación nueva, en la misma sesión donde se estaba evaluando si hacía falta una.

**Por qué no LangGraph/CrewAI/OpenHands específicamente (razonamiento, no benchmark exhaustivo):**
- Esos frameworks resuelven problemas de escala que Fincheck no tiene: muchos agentes concurrentes de larga duración, persistencia de estado distribuido, aprobaciones asincrónicas multi-día, múltiples editores simultáneos con aislamiento de workspace real.
- Fincheck es un proyecto personal con un solo aprobador (Martin) y volumen de pocas tareas por sesión. El costo de operar/mantener una de esas plataformas (infra extra, tokens, superficie nueva para bugs propios) no se paga con ese volumen.
- El problema real no era de tooling -- el protocolo ya existía de facto (memoria de sesión + criterio del agente + `AGENTS.md`) pero no estaba escrito en un lugar reusable entre sesiones, ni accesible cuando Martin trabaja con Codex directo sin Claude en el medio.

**Límites de esta decisión (Codex, 1-sep-26, no ejecutados todavía):**
- No se corrió el informe completo de 11 secciones que pedía el prompt original -- se considera innecesario para ESTA conclusión, pero el prompt sigue disponible si en el futuro se quiere el research completo por otro motivo (auditoría externa, decisión de equipo, etc.).
- No se verificó aislamiento real contra ediciones simultáneas más allá de "una sesión activa por worktree" -- suficiente hoy, no probado bajo carga.
- No se midió costo/latencia/variabilidad de forma cuantitativa -- la evidencia es cualitativa (funcionó, encontró bugs reales) no un benchmark.

**Condiciones que forzarían reevaluar esta decisión (no hipotéticas -- si aparece UNA de estas, retomar el prompt original):**
1. Necesidad real (no anticipada) de varios agentes editando en paralelo con aislamiento de workspace verificable -- hoy "un solo editor a la vez" es una regla de disciplina, no una restricción técnica impuesta.
2. Aprobaciones que necesiten persistir y reanudarse across días/sesiones de forma confiable (hoy dependen de la memoria de sesión y de que Martin esté presente).
3. Volumen de cambios que vuelva inviable coordinar manualmente los gates (hoy es sostenible con memoria + esta skill).
4. Alguien más (no Martin) empieza a aprobar cambios -- ahí "el LLM nunca autoaprueba" necesita reforzarse con algo más que confianza en el protocolo escrito.

## 1-sep-26: piloto de nivel completo elegido -- `diccionario-clasificacion`

**No existe telemetría real de qué skill se dispara con qué frecuencia en este proyecto** -- se buscó (referencias cruzadas en `Skills/*/SKILL.md`, `CLAUDE.md`, `AGENTS.md`) y no hay ningún log de activaciones reales, así que "evidencia real de activaciones" (lo que pedía Codex) no es obtenible tal cual hoy. Decisión tomada por razonamiento explícito en su lugar, no por default:

- `fincheck-arquitectura` está diseñada a propósito para dispararse POCO -- su propia `description` dice "No activar para cambios pequeños y localizados... usar SOLO para cambios transversales". Es un router deliberadamente angosto, con menos superficie real de ambigüedad para medir.
- `diccionario-clasificacion` cubre una operación cotidiana real (clasificar cada gasto) con un límite semántico genuinamente compartido con áreas adyacentes (carga de gastos, estados de conversación, pagos) -- exactamente el tipo de ambigüedad donde un ciclo de evaluación con contraejemplos aporta señal real, no solo formalidad.

Un caso con más ambigüedad real es mejor piloto para validar el MÉTODO (si el ciclo de evaluación completo efectivamente distingue disparo correcto de falso disparo) que un caso ya angosto por diseño, donde probablemente no haya nada que corregir.

**Estado:** superada por una decisión mejor. Empecé la investigación del ciclo completo (leí `diccionario-clasificacion` entera, armé casos de frontera con `mp-watcher`/`bna-gmail-watcher`) y Martin, leyendo el resultado, reaccionó con algo que el ciclo de precisión de disparo no estaba diseñado para atrapar: "¿qué bot? no uso el bot para cargar nada" -- la skill describía `interpretar_mensaje` (router de texto libre en Telegram) como vivo, cuando llevaba una semana muerto sin que nadie lo notara (ver `Skills/bna-gmail-watcher/SKILL.md`, sección "Corregido", y memoria `auditoria_skills_desactualizadas_1sep26`).

Martin pidió pivotar: en vez de terminar el ciclo de precisión de disparo sobre una sola skill, una pasada más barata sobre TODAS las skills que tocan los 3 cambios de arquitectura de agosto (bot informativo, migración Postgres, adicionales simplificado), buscando afirmaciones falsas -- no afinando cuándo se disparan. Resultado: 15 afirmaciones desactualizadas confirmadas en 12 skills (no solo `diccionario-clasificacion`), más 2 piezas de código muerto encontradas de paso (`services/claude.py::interpretar_mensaje`, `services/gmail_watcher.py::GmailBNAWatcher`).

**Lección para el protocolo mismo**: "precisión de disparo" (¿esta skill se activa cuándo debería?) y "veracidad de contenido" (¿lo que dice esta skill sigue siendo cierto?) son ejes DISTINTOS de calidad de skill, y el segundo encontró más valor real hoy que el primero. Para un proyecto con cambios de arquitectura frecuentes y grandes (como Fincheck este mes), priorizar una auditoría de veracidad después de cada cambio grande, antes de invertir en afinar disparo -- una skill que dispara perfecto pero miente sobre el código es peor que una que a veces no dispara.
