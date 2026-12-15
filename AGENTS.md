# Fincheck — instrucciones para agentes

## Trabajo seguro

- Revisá `git status --short --branch` y el diff existente antes de editar. Preservá todos los cambios del usuario y evitá mezclar trabajo no relacionado.
- No modifiques comportamiento financiero sin comprender el flujo completo y verificar sus productores, transformaciones, persistencia, consumidores y controles.
- No asumas contratos de datos, nombres o estructuras de hojas, categorías, períodos, signos, monedas ni reglas de deuda. Confirmalos en el código, las skills aplicables y, cuando corresponda, con datos reales autorizados.
- Revisá las skills específicas aplicables antes de cambiar un subsistema. Mantené este archivo como guía breve; los procedimientos y antecedentes operativos pertenecen en skills cargadas bajo demanda.
- No expongas secretos ni los incluyas en comandos mostrados, outputs, commits, tests o documentación.
- No instales herramientas, modifiques configuración global ni ejecutes scripts remotos sin autorización explícita.

## Exploración dirigida

Usá esta secuencia por defecto:

1. `rg` sobre el símbolo, endpoint, error o contrato relevante.
2. `rg -l` para limitar los archivos candidatos.
3. Abrí rangos concretos alrededor de las coincidencias.
4. Ampliá la lectura sólo cuando la evidencia lo requiera.

No recorras ni leas normalmente `.venv`, `node_modules`, logs, backups, caches, dumps, estados runtime, credenciales ni archivos `.env`. Excluí también de las búsquedas generales las copias redundantes de Impeccable bajo `.cursor/skills/impeccable` y `.github/skills/impeccable`; podés leerlas cuando una tarea específica requiera revisar esas integraciones. No excluyas globalmente `.claude`, `.github` ni `.cursor`, porque pueden contener configuración relevante.

## Compatibilidad y verificación

- Preservá la compatibilidad entre backend, webapp, Telegram, Google Sheets, Supabase/Postgres y migraciones cuando el cambio pueda afectar más de una superficie.
- Verificá primero con tests específicos y después con la suite relevante. No sustituyas validaciones necesarias por inspección estática.
- Para ejecución compacta usá `scripts/test_compacto.py`. Backend: `python scripts/test_compacto.py backend [nodo pytest]`. Frontend: `python scripts/test_compacto.py frontend [argumentos Vitest]`.
- Ante un fallo, mantené visibles los tests fallidos, warnings relevantes y tracebacks útiles. Para profundizar un fallo de pytest, relanzá el nodo exacto con `-vv --tb=long`.
- No descartes `stderr`, no uses `--disable-warnings` y no trunques información de diagnóstico de manera irrecuperable.

## Cierre de una tarea

- Si el cambio modifica comportamiento (no solo texto, comentarios o config): antes de darlo por terminado, greppeá `Skills/` por los símbolos/archivos/hojas que el cambio haya borrado, renombrado o vuelto obsoletos — corregí lo que haya quedado desactualizado en vez de dejarlo para "después".
- Si el cambio toca código que corre en producción (bot, webapp, jobs), desplegá (`.\deploy.ps1`) y recién después `git push`. Si es solo documentación/skills/memoria, alcanza con `git push`.

## Cambios en parsers de PDF

- Antes de cambiar `PDF_IMPORT_JOB_VERSION`, identificá qué campos extrae el
  parser y cuáles participan en `external_ref`/`id_fn`. El bump solo fuerza un
  reprocesamiento; no migra identidades existentes por sí mismo.
- Si cambia un campo usado en la identidad, el mismo cambio debe incluir y
  probar una compatibilidad explícita (`external_ref_legado` y migración de la
  fila existente, como en Mastercard) antes de permitir el reprocesamiento.
- No hagas un bump preventivo o mecánico ante cambios que no alteran el
  resultado persistido. Probá doble carga y reprocesamiento del mismo PDF.
