import { useEffect, useRef } from "react";
import { useMotionValue, useSpring } from "motion/react";

// Basado en AnimatedNumber de cult-ui.com, adaptado a JS (sin tipos) y sin
// useInView (los totales ya están montados cuando cambian, no on-scroll).
// Arranca siempre en 0 (pedido de Martin: "que anime siempre, en cada
// cambio de pantalla") -- todo mount nuevo (cambiar de persona, volver a
// una pestaña, etc.) sube desde 0 en vez de aparecer directo en el valor
// final. Los valores que recibe este componente en Fincheck son siempre
// >= 0 (ya vienen con Math.abs aplicado), así que 0 es un punto de partida
// natural, no un salto raro de signo.
// Respeta prefers-reduced-motion: arranca directo en el valor final (spring
// sin recorrido) en vez de forzar la animación a quien la desactivó a
// propósito. De paso, en tests (jsdom stub en test/setup.js) queda en
// "reduced" siempre, así los asserts no dependen de que corran los frames
// de la animación.
export function AnimatedNumber({ value, mass = 0.8, stiffness = 75, damping = 15, precision = 0, format = (n) => String(n) }) {
  const ref = useRef(null);
  const reducedMotion = typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  const motionValue = useMotionValue(reducedMotion ? value : 0);
  const springValue = useSpring(motionValue, { mass, stiffness, damping });

  useEffect(() => { motionValue.set(value); }, [motionValue, value]);

  useEffect(() => {
    const unsubscribe = springValue.on("change", (latest) => {
      if (ref.current) ref.current.textContent = format(Number(latest.toFixed(precision)));
    });
    return unsubscribe;
  }, [springValue, precision, format]);

  return <span ref={ref}>{format(reducedMotion ? value : 0)}</span>;
}
