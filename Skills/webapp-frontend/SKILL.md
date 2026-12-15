---
name: webapp-frontend
description: Convenciones y límites del frontend React de Fincheck. Usar para cambios transversales de UI, routing, estado React, cliente HTTP, caché del navegador, PWA, accesibilidad o infraestructura Vitest dentro de webapp/frontend. No activar para un cambio pequeño y aislado cuyo componente y contrato ya estén claros, para lógica financiera de backend, despliegues, Google Sheets ni mantenimiento operativo de Splitwise.
---

# Frontend de Fincheck

## Propósito y límites

Esta skill orienta cambios en `webapp/frontend/` que afecten convenciones compartidas, routing, estado, transporte HTTP, diseño, PWA o pruebas.

Describe la arquitectura verificable del checkout. No demuestra qué revisión está desplegada ni cuál es el comportamiento real de producción.

El frontend presenta y edita datos mediante contratos del backend. No debe recrear en React reglas financieras sobre períodos, signos, monedas, deuda, categorías, identidad o permisos.

## Cuándo activarla

Activar para:

- Cambios de navegación, shell, providers o rutas.
- Convenciones compartidas entre varias pantallas.
- Estado asíncrono, caché, invalidación o reintentos del cliente HTTP.
- Componentes comunes, tokens visuales, accesibilidad o PWA.
- Infraestructura Vitest/jsdom.
- Cambios frontend que requieren revisar simultáneamente callers, backend y tests.

No activar para:

- Un ajuste local cuyo componente, caller y test ya están identificados.
- Lógica financiera o persistencia del backend.
- Migraciones, despliegues o diagnóstico de producción.
- Auditoría de Google Sheets.
- Restaurar funcionalidades históricas de Splitwise.

## Mapa breve

- `src/main.jsx`: montaje y providers globales.
- `src/App.jsx`: autenticación, shell y routing.
- `src/lib/api.js`: transporte HTTP, caché, errores e idempotencia del cliente.
- `src/common/`: utilidades y componentes compartidos entre dominios.
- `src/components/`: infraestructura visual y manejo global de UI.
- `src/components/ui/`: primitives reutilizables.
- `src/personal/`: superficies de finanzas personales.
- `src/compartido/`: interfaz del ledger compartido.
- `src/test/setup.js`: compatibilidad jsdom.
- Tests `*.test.jsx` y `*.test.js`: contratos ejecutables.

Para el mapa técnico y los contratos transversales vigentes, leer [references/current-frontend.md](references/current-frontend.md) sólo cuando la tarea lo requiera.

## Convenciones vigentes

- Reutilizar primitives y componentes existentes antes de crear variantes locales.
- Usar alias `@/` para imports internos cuando corresponda.
- Usar tokens semánticos de `index.css` antes que colores aislados.
- Mantener estados explícitos de carga, vacío, error, éxito y reintento.
- No declarar componentes React dentro del render de otro componente.
- No duplicar utilidades de fechas, meses, formato o categorías sin revisar `src/common/`.
- Mantener nombres accesibles, asociación entre labels y controles, estado expandido y operación por teclado.
- No agregar dependencias si React, CSS o los componentes existentes cubren la interacción.
- Tratar `App.jsx` y sus tests como fuente vigente del routing; no confiar en inventarios históricos de rutas.

## Estado, caché y actualizaciones

`src/lib/api.js` concentra el comportamiento HTTP. No crear `fetch` paralelos en componentes sin una necesidad demostrada.

Reglas transversales:

- Las lecturas GET pueden reutilizar caché y deduplicar solicitudes idénticas concurrentes.
- Una mutación exitosa invalida las lecturas cacheadas.
- `cache: false` se reserva para flujos que necesitan una lectura fresca.
- Las mutaciones no deben reintentarse automáticamente como una lectura idempotente.
- Los errores deben conservar `status`, detalle y el identificador correlacionable del backend.
- Los IDs recibidos del backend son opacos; no convertirlos a números ni inferir que representan filas.
- Una respuesta asíncrona anterior no debe sobrescribir el estado de una ruta, segmento o consulta posterior.
- Después de una mutación, actualizar el estado local o volver a leer mediante el contrato existente; no mantener dos fuentes de verdad visuales divergentes.

No copiar contratos completos de endpoints a esta skill. Para cada cambio verificar:

1. Caller en `src/lib/api.js`.
2. Componente consumidor.
3. Handler actual en `webapp/backend/`.
4. Schema aplicable.
5. Tests del contrato.

## Límites entre UI, API y lógica financiera

- La UI controla presentación, interacción y estado efímero.
- `api.js` controla transporte y comportamiento transversal del cliente.
- El backend valida permisos, contratos y reglas financieras.
- No inferir capacidades por nombre, email, posición visual o tipo aparente de usuario.
- No corregir signos, períodos, monedas o categorías en la UI sin verificar el contrato completo.
- Preservar compatibilidad entre ruta, caller, payload, handler, schema y respuesta.
- El ledger compartido actual se consume mediante `/api/ledger`; revisar `webapp/backend/shared_ledger_pg.py` y la skill funcional aplicable antes de alterar su comportamiento.
- En Compartido, los payloads y el estado funcional usan UUID para personas y
  participantes; `full_name` es sólo presentación y nunca reemplaza al UUID en
  requests, selección, edición o cálculo.
- Los nombres residuales de Splitwise son contexto histórico. Ningún agente debe tratarlos como autorización para restaurar una integración operativa.

## Routing hacia código y skills

- Arquitectura transversal, auth, hosting o límites entre superficies:
  `fincheck-arquitectura`.
- Dashboard, tarjetas, gráficos y secciones de la webapp React:
  permanecen dentro de `webapp-frontend` y deben comenzar por `src/personal/Dashboard.jsx`, los componentes compartidos aplicables y sus tests.
- Dashboard HTML que generaba el bot (RETIRADO 20-oct-26):
  `dashboard-visual`, solo si alguien pregunta por qué ya no existe.
- Proyección:
  `proyeccion-adelanto`.
- Clasificación y diccionario:
  `diccionario-clasificacion`.
- Recurrencias, cierres y ledger compartido:
  `ledger-recurrencias`, verificando sus rutas contra el checkout porque todavía no fue optimizada.
- Watchers o conexiones externas:
  usar la skill específica del watcher; esta skill sólo cubre su presentación frontend.

La existencia de una referencia histórica o de código residual no demuestra que una funcionalidad siga operativa.

## PWA y layout

El documento permanece fijo y el área principal del shell controla el scroll. Evitar introducir un segundo scroll de página.

La configuración de viewport y barra de estado está materializada en el checkout. No modificar `viewport-fit`, `apple-mobile-web-app-status-bar-style`, alturas del shell ni safe areas sin validar nuevamente el efecto en navegador y PWA instalada.

Toasts, diálogos y overlays deben permanecer visibles y no quedar debajo de la navegación inferior.

El antecedente mínimo está en [references/history.md](references/history.md).

## Verificación

1. Identificar el componente, caller y contrato exactos.
2. Revisar el test colocado más cercano.
3. Si cambia routing o providers, revisar `App.test.jsx`.
4. Si cambia transporte o caché, revisar `src/lib/api.test.js`.
5. Ejecutar primero el test focal:
   `python scripts/test_compacto.py frontend <archivo>`
6. Ejecutar después la suite frontend relevante:
   `python scripts/test_compacto.py frontend`
7. Ejecutar lint y build cuando el cambio afecte imports, hooks, configuración, estilos o empaquetado.
8. En fallos, conservar el output diagnóstico completo y distinguir un defecto funcional de un problema del entorno.
