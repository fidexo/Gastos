import { useCallback, useEffect, useRef, useState } from "react";
import { AlertCircle, Check, X } from "lucide-react";
import { ToastContext } from "./toast-context";

const DURACION_MS = 3200;
// Debe coincidir con la duration de la animación "animate-out" de abajo --
// el toast sigue montado ese ratito extra para que se vea la salida, en vez
// de desaparecer de golpe.
const SALIDA_MS = 180;

export function ToastProvider({ children }) {
  // Cola (13-oct-26, hallazgo de auditoría): un solo `toast` pisaba el
  // anterior sin mostrarlo -- una advertencia llegando justo después del
  // "Cargado: ..." lo tapaba de inmediato, y en Diccionario el "Deshacer"
  // de una palabra desaparecía sin aviso si borrabas otra mientras tanto.
  // Se muestran de a uno, en orden de llegada.
  const [cola, setCola] = useState([]);
  const [saliendo, setSaliendo] = useState(false);
  const timerAuto = useRef(null);
  const timerSalida = useRef(null);

  const toast = cola[0] ?? null;

  const cerrar = useCallback(() => {
    setSaliendo(true);
    clearTimeout(timerSalida.current);
    timerSalida.current = setTimeout(() => {
      setSaliendo(false);
      setCola((prev) => prev.slice(1));
    }, SALIDA_MS);
  }, []);

  const showToast = useCallback((message, type = "success", action) => {
    setCola((prev) => [...prev, { id: Date.now() + Math.random(), message, type, action }]);
  }, []);

  // Arranca el auto-cierre del toast actual (el primero de la cola) cada
  // vez que cambia -- cubre tanto el primero como los que van entrando
  // después de que el de arriba se cerró.
  useEffect(() => {
    if (!toast) return;
    clearTimeout(timerAuto.current);
    timerAuto.current = setTimeout(cerrar, DURACION_MS);
    return () => clearTimeout(timerAuto.current);
  }, [toast, cerrar]);

  // Pausa el auto-cierre mientras el toast tiene foco o el mouse encima
  // (24-sep-26, hallazgo de auditoría: en Diccionario, "Deshacer" es la
  // ÚNICA forma de recuperar una palabra borrada, y el toast desaparecía a
  // los 3.2s sin importar que el usuario lo estuviera leyendo o apuntando
  // con el mouse/teclado -- crítico para navegación por teclado, lectores
  // de pantalla y cualquiera que necesite más tiempo). Reinicia el timer
  // completo al soltar el foco en vez de restaurar el tiempo restante --
  // alcanza para el caso real (dar tiempo a click en la acción) sin la
  // complejidad de trackear cuánto quedaba.
  const pausarAuto = useCallback(() => {
    clearTimeout(timerAuto.current);
  }, []);

  const reanudarAuto = useCallback(() => {
    if (saliendo) return;
    clearTimeout(timerAuto.current);
    timerAuto.current = setTimeout(cerrar, DURACION_MS);
  }, [cerrar, saliendo]);

  return (
    <ToastContext.Provider value={showToast}>
      {children}
      {toast && (
        // role/aria-live por tipo (hallazgo real, auditoría 25-oct-26): un
        // toast de error/warning con "status"/"polite" no interrumpe a un
        // lector de pantalla -- se auto-cierra a los 3.2s y el usuario podía
        // perderse por completo el aviso.
        <div
          key={toast.id}
          role={toast.type === "error" || toast.type === "warning" ? "alert" : "status"}
          aria-live={toast.type === "error" || toast.type === "warning" ? "assertive" : "polite"}
          onMouseEnter={pausarAuto}
          onMouseLeave={reanudarAuto}
          onFocus={pausarAuto}
          onBlur={reanudarAuto}
          onTouchStart={pausarAuto}
          onTouchEnd={reanudarAuto}
          className={`fixed z-100 flex items-center gap-2 px-4 py-3 rounded-2xl shadow-xl text-sm font-medium max-w-xs left-4 right-4 sm:left-auto sm:right-6 bottom-[5.5rem] ${
            saliendo
              ? "animate-out fade-out slide-out-to-bottom-2 duration-150"
              : "animate-in fade-in slide-in-from-bottom-2 zoom-in-95 duration-200"
          } ${
            toast.type === "error"
              ? "bg-destructive text-destructive-foreground"
              : toast.type === "warning"
              ? "bg-warning text-warning-foreground"
              : "bg-primary text-primary-foreground"
          }`}
        >
          {toast.type === "error" || toast.type === "warning"
            ? <AlertCircle className="h-4 w-4 shrink-0" />
            : <Check className="h-4 w-4 shrink-0" />}
          <span className="flex-1">{toast.message}</span>
          {toast.action && (
            <button
              onClick={() => { toast.action.onClick(); cerrar(); }}
              className="shrink-0 font-bold underline underline-offset-2 hover:opacity-80"
            >
              {toast.action.label}
            </button>
          )}
          <button onClick={cerrar} aria-label="Cerrar notificación" className="ml-1 opacity-70 hover:opacity-100">
            <X className="h-4 w-4" />
          </button>
        </div>
      )}
    </ToastContext.Provider>
  );
}
