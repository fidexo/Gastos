import { useEffect, useRef } from "react";
import { X } from "lucide-react";
import { Button } from "@/components/ui/button";

// Hoja desde abajo en el celular, diálogo centrado en escritorio (mismo
// contenedor que EditarMovimiento.jsx). Movida desde Registros.jsx el 12-dic-26
// para usarla también en Mis Pagos.
// `bloqueado` (auditoría UX 13-dic-26): mientras se guarda algo que no se puede
// cortar a la mitad, ✕/Escape/fondo no cierran y la ✕ se ve deshabilitada, en
// vez de ignorar el toque sin explicar por qué.
export function PanelHoja({ tituloId, onCerrar, pie, children, bloqueado = false }) {
  const panelRef = useRef(null);
  useEffect(() => {
    const previo = document.activeElement;
    panelRef.current?.focus();
    return () => { if (previo?.isConnected) previo.focus(); };
  }, []);
  // Escape en el documento, no solo dentro del panel (12-dic-26): si lo que
  // tenía el foco desaparece (ej. un formulario que se cierra al guardar), el
  // foco vuelve al body y el panel dejaba de cerrarse con Escape.
  const cerrar = () => { if (!bloqueado) onCerrar(); };
  const cerrarRef = useRef(cerrar);
  useEffect(() => { cerrarRef.current = cerrar; });
  useEffect(() => {
    const alTeclear = (e) => { if (e.key === "Escape") cerrarRef.current(); };
    document.addEventListener("keydown", alTeclear);
    return () => document.removeEventListener("keydown", alTeclear);
  }, []);
  return (
    <div className="fixed inset-0 z-110 flex items-end justify-center bg-black/40 animate-in fade-in duration-150 sm:items-center sm:p-4"
         onMouseDown={(e) => { if (e.target === e.currentTarget) cerrar(); }}>
      <div ref={panelRef} role="dialog" aria-modal="true" aria-labelledby={tituloId} aria-busy={bloqueado || undefined} tabIndex={-1}
           onKeyDown={(e) => {
             // aria-modal no frena el Tab: el foco no sale del panel.
             if (e.key !== "Tab") return;
             const focos = [...panelRef.current.querySelectorAll("button:not(:disabled), input:not(:disabled), [href], [tabindex]:not([tabindex='-1'])")];
             if (!focos.length) return;
             const [primero, ultimo] = [focos[0], focos[focos.length - 1]];
             if (e.shiftKey && (document.activeElement === primero || document.activeElement === panelRef.current)) { e.preventDefault(); ultimo.focus(); }
             else if (!e.shiftKey && document.activeElement === ultimo) { e.preventDefault(); primero.focus(); }
           }}
           className="flex max-h-[92dvh] w-full max-w-md flex-col rounded-t-3xl bg-card text-card-foreground shadow-2xl ring-1 ring-foreground/10 outline-none animate-in slide-in-from-bottom-4 duration-200 sm:rounded-3xl">
        <div className="relative overflow-y-auto px-5 pt-3 pb-5">
          <div className="mx-auto mb-4 h-1 w-9 rounded-full bg-muted-foreground/30 sm:hidden" />
          {/* Auditoría UI 12-dic-26: sin esto solo se cerraba tocando el fondo o con Escape. */}
          <Button type="button" variant="ghost" size="icon" aria-label="Cerrar" onClick={cerrar} disabled={bloqueado}
            className="absolute right-2 top-2 h-11 w-11 rounded-full text-muted-foreground">
            <X className="h-5 w-5" />
          </Button>
          {children}
        </div>
        <div className="flex gap-2 border-t px-5 pt-3 pb-[max(1.25rem,env(safe-area-inset-bottom))]">{pie}</div>
      </div>
    </div>
  );
}
