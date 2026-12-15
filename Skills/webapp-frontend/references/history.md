# Antecedentes de restricciones vigentes

Este documento conserva únicamente antecedentes que explican restricciones todavía materializadas en el frontend actual.

No demuestra que la configuración funcione igual en todos los dispositivos ni que el checkout coincida con la revisión desplegada.

## Viewport y barra de estado de la PWA iOS

Restricción vigente

El checkout no usa `viewport-fit=cover` y conserva el estilo versionado de barra de estado PWA. No cambiar estas opciones como un ajuste visual aislado.

Antecedente mínimo

La combinación de viewport full-bleed, barra de estado y alturas dinámicas produjo una distribución incorrecta del espacio disponible en una PWA iOS instalada. La configuración se simplificó para evitar que el shell intentara ocupar zonas que el navegador reservaba de otra manera.

Consecuencia actual

Un cambio en viewport, status bar o safe areas debe verificarse nuevamente en navegador y PWA instalada. No asumir que agregar `viewport-fit=cover` mejora automáticamente el aprovechamiento de pantalla ni que los safe-area insets tendrán el comportamiento esperado.

Archivos actuales

- `webapp/frontend/index.html`
- `webapp/frontend/src/index.css`
- `webapp/frontend/src/App.jsx`

Estado

Restricción vigente en el checkout. No es una garantía universal ni una decisión irreversible; puede cambiar mediante una tarea explícita con verificación actual en dispositivos relevantes.

## Un único contenedor de scroll

Restricción vigente

El documento permanece sin scroll propio y el área principal del shell controla el desplazamiento.

Antecedente mínimo

Cuando el documento y el shell competían por altura o desplazamiento, la navegación inferior podía quedar desalineada o fuera del área visible después de interacciones y cambios de pantalla.

Consecuencia actual

No introducir simultáneamente scroll en `body` y en el contenido principal. Los cambios de altura, overflow o viewport deben comprobar que:

- El header permanezca estable.
- El contenido pueda desplazarse completo.
- La navegación inferior permanezca visible.
- No aparezcan zonas vacías ni un segundo scroll.
- El teclado móvil no deje el shell en un estado inválido.

Archivos actuales

- `webapp/frontend/src/index.css`
- `webapp/frontend/src/App.jsx`

Estado

Restricción vigente en el checkout. Puede revisarse si cambia el shell, pero requiere validar el comportamiento completo y no sólo una captura estática.

## Toasts, diálogos y overlays

Restricción vigente

Toasts, diálogos y overlays deben permanecer visibles, accesibles y fuera del área ocupada por la navegación inferior.

Antecedente mínimo

Un Toast posicionado contra el borde inferior podía quedar parcial o totalmente cubierto por la navegación fija, ocultando feedback de éxito o error.

Consecuencia actual

Al cambiar la altura o posición de la navegación, revisar también:

- Posición del Toast.
- Diálogos de confirmación.
- Overlays y popovers.
- Interacción con el teclado móvil.
- Lectura y cierre por teclado o tecnologías de asistencia.

La separación visual no debe depender de safe-area variables que la configuración actual del viewport no activa.

Archivos actuales

- `webapp/frontend/src/components/Toast.jsx`
- `webapp/frontend/src/components/ConfirmDialog.jsx`
- `webapp/frontend/src/App.jsx`
- `webapp/frontend/index.html`

Estado

Restricción vigente en el checkout. Los valores concretos de posición pueden cambiar junto con el layout, siempre que se verifiquen nuevamente navegación, overlays y PWA instalada.
