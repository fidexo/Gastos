import { useState } from "react";

// Segmento interno de DashboardTab (FINANZAS_TABS, ver DashboardShared.jsx)
// <-> ruta real. El componente sigue usando "seg"/"setSeg" como si fuera
// useState de siempre (mínimo cambio en el resto del archivo) -- solo que
// ahora "setSeg" navega en vez de guardar estado local, así el segmento
// activo sobrevive a un refresh y se puede linkear directo (ej. /cuotas).
// "/registros" (reorg ago-11) redirige al mismo segmento que "/": ya no es
// una sub-vista propia, su contenido único (subir PDF) se mudó adentro de
// "Hoy" -- el path se mantiene solo para no romper links/bookmarks viejos.
export const SEG_POR_PATH = {
  "/": "para_hoy", "/registros": "para_hoy",
  "/resumen": "resumen", "/pagos": "pagos", "/cuotas": "cuotas", "/categorias": "categorias",
  "/proyeccion": "proyeccion",
};
export const PATH_POR_SEG = {
  para_hoy: "/", resumen: "/resumen", pagos: "/pagos", cuotas: "/cuotas", categorias: "/categorias",
  proyeccion: "/proyeccion",
};

// Persistido en localStorage (no solo en memoria) para que una tarjeta que
// se minimiza se quede así entre visitas -- ver pedido de Martin de que el
// Dashboard no quede todo largo de corrido. Separado en su propio archivo
// (no un .jsx de componentes, ver react-refresh/only-export-components):
// mezclar un hook/constantes con componentes en el mismo archivo rompe el
// Fast Refresh de Vite en desarrollo.
export function useColapsadas() {
  const [set, setSet] = useState(() => {
    try {
      return new Set(JSON.parse(localStorage.getItem("fincheck-dashboard-colapsado") || "[]"));
    } catch {
      return new Set();
    }
  });

  const toggle = (id) => {
    setSet((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id); else next.add(id);
      localStorage.setItem("fincheck-dashboard-colapsado", JSON.stringify([...next]));
      return next;
    });
  };

  return [set, toggle];
}
