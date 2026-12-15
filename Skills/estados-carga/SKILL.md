---
name: estados-carga
description: La máquina de estados de carga (gasto variable y carga manual, paso a paso) — obtener_finance_handler en handlers/messages.py, los 16 estados de handlers/states.py, y el bug real de allow_reentry que rompía cualquier paso de texto libre. Usar cuando el usuario hable de un paso de carga que se traba o repite, "me pide la descripción/el monto de nuevo", ConversationHandler, ALGÚN_ESTADO, ADD un estado nuevo al flujo, o algo del flujo de cargar un gasto/carga manual no avanza como debería.
---

# La máquina de estados — HISTÓRICA, ya no existe (corregido 1-sep-26)

**Toda esta skill describe un subsistema que se borró entero el 25-ago-26** ("bot solo informativo", pedido de Martin: "sacale al bot todo lo que sea referido a CARGAR COSAS"). `handlers/messages.py` (donde vivía `obtener_finance_handler`) ya no existe como archivo. `handlers/states.py` también se borró (15-oct-26, auditoría de código muerto): estuvo huérfano desde el 25-ago-26 (verificado 1-sep-26, ningún archivo lo importaba) hasta que recién se eliminó el archivo mismo. La única forma de cargar un gasto hoy es la webapp (`POST /api/gastos`, `webapp/backend/main.py`), sin ningún `ConversationHandler` ni estados de por medio -- es un formulario normal, no una máquina de estados paso a paso.

Se deja el resto de la skill sin borrar, como contexto histórico de por qué el bot funcionaba así antes y qué bugs reales tuvo esa arquitectura (útil solo si algún día se vuelve a evaluar un flujo conversacional por Telegram) -- pero no describe nada que se pueda disparar hoy. Si esta skill se dispara por error pensando que el flujo de carga está trabado, redirigir a la webapp/`estados-carga` ya no aplica: revisar en cambio los endpoints de `webapp/backend/main.py` o el frontend (`webapp-frontend`).

## (Histórico) El corazón de cómo se cargaba un gasto o una carga manual paso a paso

Vivía en `handlers/messages.py::obtener_finance_handler()`, armaba un `ConversationHandler` con 16 estados (`handlers/states.py`) repartidos en 3 flujos independientes que compartían la misma máquina.

## Los 3 flujos

**Carga manual** (sueldo, ingresos fijos — van a `CARGAS MANUALES`):
`CARGA_ESPERANDO_MONTO` → `CARGA_ESPERANDO_MES` → `CARGA_CONFIRMAR_MES_NUEVO` (si el mes no existe todavía) → `CARGA_REESCRIBIR_O_SUMAR` (si ya había algo cargado ese mes) → `CARGA_CONFIRMACION_FINAL`.

**Gasto variable** (van a `GASTOS BOT`, con clasificación de categoría):
`GASTO_ESPERANDO_DESC` → `GASTO_ESPERANDO_MONTO` → `GASTO_ESPERANDO_CAT` (si no matcheó el diccionario) → `GASTO_CONFIRMAR_PALABRA_CLAVE` (si la palabra es ambigua) → `GASTO_ESPERANDO_DESC_DECISION` → `GASTO_NUEVA_DESC` (opcional) → `GASTO_ESPERANDO_MEDIO` → `GASTO_ESPERANDO_MES` → `GASTO_CONFIRMACION_FINAL`.

**Editar un gasto ya cargado** (botón "✏️ Modificar" en la confirmación):
`GASTO_MOD_ESPERANDO_CAMPO` → `GASTO_MOD_ESPERANDO_VALOR`.

Los handlers de cada paso viven repartidos entre `handlers/messages.py` (los de texto libre: `carga_esperando_monto`, `gasto_esperando_desc`, `gasto_esperando_monto`, `gasto_nueva_desc`) y `handlers/callbacks.py` (los de botón: el resto). Antes de tocar un paso, revisar en cuál de los dos archivos vive — no siguen un patrón consistente de "todo lo de texto en uno, todo lo de botón en otro" al 100%.

## Entry points y fallbacks

- **Entry point de texto libre**: `MessageHandler(texto_libre, router_ingreso_central)` — arranca la conversación cuando el usuario escribe algo en lenguaje natural sin conversación activa (`router_ingreso_central` clasifica la intención vía Haiku y decide a qué estado saltar).
- **Fallbacks**: `CommandHandler("cancelar", comando_cancelar)` y `CommandHandler("deshacer", comando_deshacer)` — disponibles en cualquier punto de la conversación.
- Cada estado de texto libre también registra `cancelar_texto` (un `MessageHandler` que matchea literal "cancelar" sin ser comando) como salida de emergencia.

## Bug real y grave (julio 2026): `allow_reentry=True`

`allow_reentry` estaba en `True`. Comportamiento documentado de `python-telegram-bot` (no config nuestra): **con `allow_reentry=True`, la librería chequea los entry_points ANTES que los handlers del estado actual** ([discusión #4191](https://github.com/python-telegram-bot/python-telegram-bot/discussions/4191)). Como el entry_point `MessageHandler(texto_libre, router_ingreso_central)` matchea CUALQUIER texto libre — el mismo filtro amplio que usan los handlers de estado como `gasto_esperando_desc` — le ganaba siempre. Resultado: cualquier respuesta de texto durante `GASTO_ESPERANDO_DESC`, `GASTO_ESPERANDO_MONTO`, `CARGA_ESPERANDO_MONTO`, etc. reiniciaba el router entero en vez de avanzar la conversación al siguiente paso.

**Síntoma en producción**: "cargar gasto kiosko" → pedía descripción → "kiosko" → volvía a pedir descripción, en loop infinito, sin llegar nunca al monto. Se diagnosticó por el patrón en el log: CADA mensaje (incluidas las respuestas que deberían haber sido puramente locales) disparaba una llamada a `api.anthropic.com` — `gasto_esperando_desc` no llama nunca a la IA, así que esa llamada solo podía venir de `router_ingreso_central` re-disparándose.

**Fix**: se sacó `allow_reentry` (default de la librería: `False`). Esto restaura la prioridad normal — el estado actual se chequea primero, los entry_points solo si no hay conversación activa. `/cancelar` (fallback + `cancelar_texto` en cada estado) ya cubre el caso legítimo de querer abortar y arrancar de nuevo, así que no se perdió funcionalidad real.

**Regla para el futuro: si se agrega otro `ConversationHandler` al proyecto (o un estado nuevo a este), NO ponerle `allow_reentry=True` si tiene (o va a tener) un entry_point de texto libre amplio como `texto_libre`.** Es exactamente esa combinación la que dispara el bug. Si en algún momento hace falta permitir "reiniciar" una conversación a mitad de camino, mejor un comando explícito (tipo `/cancelar` + volver a escribir) que `allow_reentry`.

## Gotcha: números de estado, no reusar

`handlers/states.py` tiene 16 constantes enteras (1 a 16), cada una única. Si se agrega un estado nuevo, usar el siguiente número libre — un choque de números causaría que `ConversationHandler` rutee al handler equivocado sin ningún error visible (silencioso, mismo espíritu que el bug de `allow_reentry`: sintaxis y config válidas, comportamiento roto).
