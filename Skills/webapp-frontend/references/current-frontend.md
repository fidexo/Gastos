# Arquitectura actual del frontend

## Alcance

Este documento describe la organización y los contratos transversales verificables en el checkout actual de `webapp/frontend/`.

No demuestra:

- Qué revisión está desplegada.
- Qué configuración no versionada utiliza un entorno.
- Qué migraciones fueron aplicadas.
- Qué datos o comportamiento existen realmente en producción.

Para una tarea concreta, el código y los tests aplicables prevalecen sobre este mapa.

## Fuentes de verdad

Usar estas fuentes según la clase de cambio:

- Montaje y providers: `src/main.jsx`.
- Shell, autenticación y routing: `src/App.jsx`.
- Contratos ejecutables de routing e integración: `src/App.test.jsx`.
- Transporte HTTP y comportamiento del cliente: `src/lib/api.js`.
- Contratos ejecutables del cliente HTTP: `src/lib/api.test.js`.
- Contrato específico de una operación: caller en `api.js`, componente consumidor, handler actual del backend, schema cuando exista y tests aplicables.
- Tokens y layout global: `src/index.css`.
- Configuración PWA versionada: `index.html` y `public/manifest.json`.
- Configuración Vite/Vitest: `vite.config.js`.
- Compatibilidad de jsdom: `src/test/setup.js`.
- Dependencias y comandos disponibles: `package.json`.

No mantener en documentación un inventario paralelo de rutas, métodos API o componentes. Esos catálogos se desactualizan con facilidad.

## Montaje y providers

`src/main.jsx` monta la aplicación con esta infraestructura global:

- `ErrorBoundary`, para contener errores de render.
- `ToastProvider`, para notificaciones.
- `BrowserRouter`, para routing del navegador.
- `App`, como shell de la aplicación.

Los componentes que llaman `useToast()` asumen que existe `ToastProvider`. Las pruebas que montan `App` deben reproducir los providers necesarios.

`src/App.test.jsx` contiene un helper de montaje con:

- `ErrorBoundary`.
- `ToastProvider`.
- `MemoryRouter`.

Usar ese patrón para pruebas de integración de `App`, navegación o pantallas que dependan de contexto global. Un test focal de un componente puede usar un montaje menor si reproduce explícitamente todas sus dependencias.

## Shell y routing

`src/App.jsx` concentra:

- Estado inicial de autenticación.
- Gate de login o activación.
- Header y selector de espacio.
- Navegación principal.
- Definición de rutas.
- Montaje de las superficies personales y compartidas.
- Contenedor principal de scroll.

`App.jsx` y `App.test.jsx` son la autoridad vigente del routing. No inferir la navegación actual a partir de cronologías, capturas, nombres históricos de tabs ni documentación anterior.

Al modificar routing, revisar conjuntamente:

- La entrada o acción que permite navegar.
- La ruta declarada.
- El estado visual activo de la navegación.
- El comportamiento de deep links.
- La redirección de rutas desconocidas.
- Los providers requeridos.
- Las pruebas de acceso directo y navegación.

La webapp distingue conceptualmente:

- El espacio de finanzas personales.
- El espacio de gastos compartidos.
- Rutas secundarias accesibles desde acciones o herramientas internas.

No copiar aquí el número ni la lista completa de destinos. Deben obtenerse directamente de `App.jsx`.

Recargar la página actual (11-dic-26): el botón "Recargar" del header y el gesto de tirar hacia abajo con `<main>` arriba de todo llaman a `recargar()` en `App.jsx`, que hace `limpiarCacheApi()` y cambia el `key` de `<Routes>`. La pantalla se vuelve a montar y cada una pide sus datos de nuevo, sin un `refrescar` por pantalla. Lo que no se guardó en un formulario abierto se pierde, igual que al recargar el navegador. El indicador del gesto es `aria-hidden`; el botón es el camino accesible.

## Dashboard React y dashboard HTML

El dashboard de la webapp React comienza en:

- `src/personal/Dashboard.jsx`.
- Sus componentes `Dashboard*.jsx`.
- Los componentes compartidos que esos módulos importan.
- Sus tests colocados y los casos aplicables de `App.test.jsx`.

Ese dashboard controla las tarjetas, gráficos, secciones, selección de período y estados de carga de la webapp. Sigue formando parte de `webapp-frontend`.

No confundirlo con el dashboard HTML que generaba el bot (`services/dashboard.py`/`handlers/dashboard.py`, HTML enviado por Telegram) -- se borró entero el 20-oct-26 junto con `/dashboard` y el resto de los comandos del bot. Ver skill `dashboard-visual` solo si alguien pregunta por qué ya no existe. Una similitud de nombres no implica que hayan compartido componentes, contratos o procedimientos.

## Organización del código

### `src/common/`

Contiene utilidades y componentes reutilizados entre dominios, entre ellos:

- Fechas y períodos.
- Formato visual.
- Selección de mes.
- Navegación segmentada.
- Animaciones de transición.
- Presentación de cambios reversibles.

Antes de agregar otra utilidad de fecha, período, moneda, categoría o formato, buscar una implementación vigente en este directorio.

### `src/components/`

Contiene infraestructura visual transversal:

- Manejo global de errores.
- Toasts.
- Diálogos de confirmación.
- Estados vacíos.
- Componentes visuales compartidos.

### `src/components/ui/`

Contiene primitives reutilizables. Las pantallas deben componerlos antes de crear controles locales equivalentes.

Los estilos deberían usar tokens semánticos de `src/index.css`, como los correspondientes a fondo, texto, primary, muted, destructive, success y warning.

### `src/personal/`

Contiene las superficies de finanzas personales. Los archivos están organizados por área funcional, pero una tarea no debe asumir que toda la lógica de una pantalla vive en un único módulo.

Para encontrar un flujo:

1. Localizar la ruta o componente inicial.
2. Seguir sus imports.
3. Identificar el método de `api`.
4. Revisar el handler y los tests relacionados.

### `src/compartido/`

Contiene la interfaz del ledger compartido y sus helpers visuales.

Las reglas financieras y de persistencia no deben reconstruirse desde la UI. Para cambiar un flujo del ledger, revisar también:

- Métodos correspondientes de `src/lib/api.js`.
- `webapp/backend/shared_ledger_pg.py`.
- Schemas aplicables.
- Tests frontend y backend.
- La skill funcional aplicable.

Las personas se identifican por UUID en payloads, selects y mutaciones. El
frontend puede mostrar `full_name`, pero no debe enviarlo ni usarlo como clave
funcional en lugar del `user_id`.

### `src/lib/`

`src/lib/api.js` es la puerta de entrada HTTP del frontend. Los componentes no deberían crear una segunda política de transporte, caché, errores o reintentos mediante llamadas `fetch` independientes.

## Cliente HTTP

Las siguientes reglas están materializadas en `src/lib/api.js` y verificadas por `src/lib/api.test.js`. Deben volver a comprobarse allí antes de modificarlas.

### URL base

La URL base proviene de `VITE_API_URL` cuando la variable está definida. Una cadena vacía es significativa: permite construir requests same-origin.

No reemplazar la resolución actual por una comprobación basada en truthiness sin verificar este caso.

### Caché de lecturas

Las solicitudes GET pueden almacenarse temporalmente en memoria.

El cliente:

- Reutiliza una respuesta GET todavía fresca.
- Deduplica solicitudes GET idénticas que están en curso.
- Permite omitir la caché mediante la opción prevista por el cliente.
- Invalida la caché de lecturas después de una mutación exitosa.

La caché del cliente no convierte al navegador en fuente de verdad. Es una optimización efímera de lectura.

No agregar una segunda caché por componente sin demostrar:

- Qué problema resuelve.
- Cómo se invalida.
- Cómo evita respuestas fuera de orden.
- Qué ocurre después de una mutación.

### Stale fallback

Cuando existe una respuesta GET exitosa reciente, el cliente puede reutilizarla ante estados transitorios específicamente admitidos por la implementación.

Este fallback:

- Se limita a lecturas.
- Depende de que exista una respuesta previa utilizable.
- No debe generalizarse a cualquier error.
- No transforma un fallo de mutación en éxito.
- No autoriza a ocultar indefinidamente un backend caído.

La lista exacta de estados y ventanas temporales debe obtenerse de `api.js` y sus tests, no duplicarse en documentación.

### Reintentos

El cliente contempla un reintento acotado para determinados fallos de red de solicitudes GET.

No aplicar el mismo comportamiento automáticamente a POST, PUT, PATCH o DELETE. Repetir una mutación sin un contrato idempotente puede duplicar efectos.

Si un flujo necesita reintentar una escritura:

- Verificar si existe una clave de idempotencia.
- Verificar cómo la procesa el backend.
- Preservar la misma clave después de un resultado incierto o fallido cuando el contrato así lo requiera.
- Generar una nueva clave sólo después de completar exitosamente la operación anterior.

### Errores

Los errores construidos por el cliente conservan información útil para diagnóstico, incluyendo cuando está disponible:

- Código HTTP.
- Texto o detalle operativo.
- Identificador correlacionable entregado por el backend o por headers.

Los componentes pueden presentar un mensaje comprensible, pero no deben descartar la información necesaria para correlacionar el fallo.

No reemplazar un error estructurado por un mensaje genérico antes de que el flujo haya preservado sus campos útiles.

### Identificadores opacos

Propiedades históricamente llamadas `fila` pueden contener identificadores de Postgres.

El frontend debe:

- Tratarlas como valores opacos.
- Preservarlas sin conversión numérica.
- Usarlas exactamente en la ruta o payload previstos.
- Evitar aritmética, orden implícito o inferencias de posición física.

`src/lib/api.test.js` contiene cobertura específica para edición, eliminación y restauración con UUID.

### Liquidaciones idempotentes

La liquidación del ledger usa una clave de idempotencia generada en el cliente.

La implementación actual conserva la clave si la operación falla y crea una nueva después del éxito. Esto permite reintentar una operación incierta sin representar una nueva intención del usuario.

Cualquier modificación debe revisarse conjuntamente en:

- `src/lib/api.js`.
- `src/lib/api.test.js`.
- El caller de la UI.
- El handler de liquidación en `shared_ledger_pg.py`.
- Sus pruebas de backend.

### Importación durable de PDF

La carga de resúmenes no termina necesariamente con la respuesta inicial del upload. El cliente implementa un flujo de job durable:

- Envía el archivo.
- Recibe o recupera un identificador de job.
- Consulta su progreso.
- Conserva el job fallido cuando puede reintentarse.
- Permite reanudar desde información local o desde el servidor.
- Evita exigir otra subida cuando el backend ya conserva el trabajo.
- Aplica un límite al upload inicial que no llegó a encolarse.

Si el cliente abandona el polling por su límite de tiempo o por cinco errores transitorios consecutivos, el job no se considera fallido: `api.js` conserva su ID y marca el error con `pdfJobPending`. La UI debe mostrar un estado persistente e informativo que desaliente volver a subir el mismo PDF; sólo `pdfJobFailed` habilita el reintento del job fallido.

Los contratos exactos de estados, polling y retry viven en `api.js`, los handlers de PDF y sus tests. No copiarlos como una máquina de estados paralela en esta referencia.

## Estado React y concurrencia

Las pantallas deben representar por separado:

- Carga inicial.
- Datos disponibles.
- Resultado vacío.
- Error.
- Reintento.
- Mutación en curso.

No usar un valor vacío engañoso para representar un request que falló.

Cuando una pantalla cambia de ruta, segmento, período, fuente o consulta mientras existe un request pendiente, la respuesta anterior no debe sobrescribir el estado de la selección nueva.

Los patrones vigentes incluyen:

- Identificar la solicitud o selección a la que pertenece una respuesta.
- Actualizar cachés internos sin reemplazar el estado visible de otra sección.
- Deshabilitar acciones durante una mutación cuando repetirlas podría duplicar efectos.
- Actualizar localmente una fila cuando el backend devuelve el resultado suficiente.
- Volver a leer cuando el resultado local no alcanza para reconstruir el estado autorizado.

No imponer un único patrón de estado a todas las pantallas. Elegirlo según el contrato y cubrir la transición en tests.

## Perfil y autenticación

El frontend obtiene del backend el estado de autenticación y el perfil autorizado.

No inferir permisos o comportamiento financiero a partir de:

- Nombre visible.
- Email hardcodeado en el componente.
- Orden de usuarios.
- Tipo de tarjeta.
- Ruta visitada.
- Existencia de un control en la UI.

Al cambiar el perfil o el gate de acceso, revisar:

- `src/App.jsx`.
- Métodos de auth en `src/lib/api.js`.
- `webapp/backend/auth.py`.
- Configuración versionada aplicable.
- Casos de autenticación y activación en `src/App.test.jsx`.

El código presente en el checkout no demuestra qué proveedor, dominio o revisión está operando en producción.

## Diseño y accesibilidad

Usar los componentes existentes y tokens semánticos antes de crear estilos paralelos.

Reglas transversales:

- Mantener contraste y significado en modo claro y oscuro.
- No usar color como único indicador de estado.
- Asociar labels y controles.
- Proveer nombres accesibles para botones con sólo icono.
- Exponer estados de expansión cuando corresponda.
- Mantener operación por teclado en controles interactivos.
- Conservar feedback visible durante carga, éxito y fallo.
- Mantener diálogos destructivos explícitos.
- No declarar componentes dentro del render de otro componente.

Los detalles visuales propios de una feature deben permanecer junto al componente y sus tests, no incorporarse automáticamente a esta referencia.

## PWA y layout

El checkout actual materializa estas decisiones:

- `html`, `body` y `#root` ocupan la altura disponible.
- El documento no actúa como contenedor principal de scroll.
- El área principal de `App.jsx` controla el desplazamiento.
- El viewport no usa actualmente `viewport-fit=cover`.
- La barra de estado PWA usa el estilo versionado en `index.html`.
- El Toast se posiciona por encima de la navegación inferior.

No interpretar estas decisiones como garantía universal para todos los navegadores o versiones de iOS. Cualquier cambio debe verificarse nuevamente en:

- Navegador móvil.
- PWA instalada.
- Navegación entre pantallas.
- Apertura y cierre del teclado.
- Toasts, diálogos y overlays.
- Modo claro y oscuro cuando corresponda.

El antecedente mínimo que explica estas restricciones está en `history.md`.

## Tests y herramientas

La configuración Vitest usa jsdom y un origin HTTP explícito.

`src/test/setup.js` completa APIs que jsdom no implementa y que usan componentes actuales:

- `matchMedia`.
- Pointer capture.
- `scrollIntoView`.

No eliminar esos stubs por parecer innecesarios sin ejecutar los tests que abren selects, montan `App` o inicializan el tema.

Fuentes de verificación:

- Test colocado del componente: comportamiento local.
- `src/App.test.jsx`: routing, providers e integración entre superficies.
- `src/lib/api.test.js`: caché, invalidación, stale fallback, errores, IDs, idempotencia y jobs PDF.
- Tests backend: contrato y efectos del handler.

Ejecución compacta:

- Test focal:
  `python scripts/test_compacto.py frontend <archivo>`
- Suite frontend relevante:
  `python scripts/test_compacto.py frontend`

Ejecutar también lint o build cuando el cambio afecte hooks, imports, configuración, CSS, routing o empaquetado.

## Residuos históricos de Splitwise

El checkout todavía contiene nombres, callers, endpoints, pruebas y tokens visuales relacionados con Splitwise.

Estos elementos son residuos históricos y deuda técnica. No constituyen:

- Un subsistema operativo aprobado.
- Un contrato que la skill deba preservar.
- Un destino al cual dirigir nuevas implementaciones.
- Autorización para restaurar sincronización, escritura o interacción.

Una futura limpieza debe comenzar por callers productivos, tests y handlers residuales, pero requiere una tarea explícita separada. Esta referencia no define su alcance ni modifica ese código.
