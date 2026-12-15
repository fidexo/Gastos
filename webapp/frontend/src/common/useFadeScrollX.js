// Fade dinámico en los bordes de una tabla con scroll horizontal (13-oct-26,
// hallazgo de auditoría): antes `.fade-scroll-x` difuminaba ambos bordes
// siempre, aunque la tabla entrara completa sin overflow -- atenuaba el
// primer/último carácter sin motivo real. Ref callback (no hook, para poder
// usarse también dentro de un .map()) que mide el scroll real del
// contenedor y sólo difumina el lado donde efectivamente queda contenido
// fuera de vista. React 19: un ref callback puede devolver su propio cleanup.
export function fadeScrollRef(el) {
  if (!el) return;

  const medir = () => {
    const { scrollLeft, scrollWidth, clientWidth } = el;
    const puedeIzq = scrollLeft > 1;
    const puedeDer = scrollLeft < scrollWidth - clientWidth - 1;
    el.style.setProperty("--fade-l", puedeIzq ? "12px" : "0px");
    el.style.setProperty("--fade-r", puedeDer ? "12px" : "0px");
  };

  medir();
  el.addEventListener("scroll", medir, { passive: true });
  window.addEventListener("resize", medir);
  // jsdom (tests) no implementa ResizeObserver -- scroll/resize alcanzan
  // para el caso real, esto solo suma precisión cuando está disponible.
  const observer = typeof ResizeObserver !== "undefined" ? new ResizeObserver(medir) : null;
  observer?.observe(el);

  return () => {
    el.removeEventListener("scroll", medir);
    window.removeEventListener("resize", medir);
    observer?.disconnect();
  };
}
