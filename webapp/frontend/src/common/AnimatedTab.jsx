export function AnimatedTab({ children }) {
  // space-y-4 (ago-27): la mayoría de los usos envuelven un solo componente
  // que ya maneja su propio espaciado interno -- ahí este space-y-4 no hace
  // nada (un solo hijo, sin hermanos para separar). Pero cuando se envuelve
  // un Fragment con varios elementos top-level sueltos (ej. Dashboard.jsx
  // segment switch), sin esto quedan pegados: el space-y-4 del contenedor
  // padre ya no llega porque este div se mete en el medio de la cadena.
  return (
    <div className="space-y-4 motion-safe:animate-in motion-safe:fade-in motion-safe:slide-in-from-bottom-1 duration-200">
      {children}
    </div>
  );
}
