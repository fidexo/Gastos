import { useEffect, useId, useRef } from "react";
import { Button } from "@/components/ui/button";

const SELECTOR_FOCUSABLE = 'button:not([disabled]), [href], input:not([disabled]), [tabindex]:not([tabindex="-1"])';

export function ConfirmDialog({
  open,
  title,
  description,
  confirmLabel = "Confirmar",
  cancelLabel = "Cancelar",
  onConfirm,
  onCancel,
  danger = false,
}) {
  const tituloId = useId();
  const descripcionId = useId();
  const panelRef = useRef(null);
  const cancelarRef = useRef(null);
  const disparadorPrevioRef = useRef(null);

  // Foco inicial en "Cancelar" (nunca en la acción destructiva) al abrir, y
  // devolución al elemento que abrió el diálogo al cerrar -- sin esto,
  // teclado/lector de pantalla pierden el lugar en pantalla en una acción
  // que puede ser de plata real. Efecto puro (sin setState), compatible con
  // las reglas de React Compiler del proyecto (ver comentario de animación
  // más abajo).
  useEffect(() => {
    if (!open) return undefined;
    disparadorPrevioRef.current = document.activeElement;
    cancelarRef.current?.focus();
    return () => {
      const previo = disparadorPrevioRef.current;
      if (previo && previo.isConnected) previo.focus();
    };
  }, [open]);

  const manejarTeclado = (e) => {
    if (e.key === "Escape") {
      e.stopPropagation();
      onCancel?.();
      return;
    }
    if (e.key !== "Tab") return;
    const focosables = panelRef.current?.querySelectorAll(SELECTOR_FOCUSABLE);
    if (!focosables || focosables.length === 0) return;
    const primero = focosables[0];
    const ultimo = focosables[focosables.length - 1];
    if (e.shiftKey && document.activeElement === primero) {
      e.preventDefault();
      ultimo.focus();
    } else if (!e.shiftKey && document.activeElement === ultimo) {
      e.preventDefault();
      primero.focus();
    }
  };

  // Sin framer-motion: se anima solo la entrada (animate-in, vía
  // tw-animate-css). Sin animación de salida a propósito -- lograrla sin
  // JS de por medio choca con las reglas del React Compiler de este
  // proyecto (react-hooks/set-state-in-effect y react-hooks/refs no
  // permiten ni un setState sincrónico en un efecto ni tocar un ref
  // durante el render, que son los dos caminos habituales para retrasar
  // el desmontaje); cerrar de golpe es una pérdida menor para un diálogo
  // de confirmación que además se cierra por una acción del usuario.
  if (!open) return null;

  return (
    <div className="fixed inset-0 z-120 bg-black/40 backdrop-blur-[2px] flex items-end sm:items-center justify-center p-4 animate-in fade-in duration-150">
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={tituloId}
        aria-describedby={description ? descripcionId : undefined}
        tabIndex={-1}
        onKeyDown={manejarTeclado}
        className="w-full max-w-md rounded-2xl bg-card text-card-foreground shadow-2xl ring-1 ring-foreground/10 p-6 animate-in fade-in zoom-in-95 slide-in-from-bottom-2 duration-200"
      >
        <div id={tituloId} className="text-lg font-bold">{title}</div>
        {description && <div id={descripcionId} className="text-sm text-muted-foreground mt-2 leading-relaxed">{description}</div>}
        <div className="flex flex-col sm:flex-row justify-end gap-2 mt-6">
          <Button ref={cancelarRef} variant="outline" onClick={onCancel}>{cancelLabel}</Button>
          <Button variant={danger ? "destructive-solid" : "default"} onClick={onConfirm}>{confirmLabel}</Button>
        </div>
      </div>
    </div>
  );
}
