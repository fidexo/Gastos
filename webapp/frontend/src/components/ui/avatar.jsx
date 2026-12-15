import { cn } from "@/lib/utils";

function initials(name) {
  // "??" (no default param): GASTOS TC no guarda "compartido_con" (esa hoja
  // solo trackea el monto compartido, no con quién) -- un default param no
  // alcanza porque solo aplica a `undefined`, y ese campo llega como `null`
  // desde el backend (ver GastoFila.compartido_con). Bug real: rompía toda
  // la app (pantalla en negro, sin ErrorBoundary) al entrar a Movimientos > Tarjeta.
  return String(name ?? "")
    .split(" ")
    .filter(Boolean)
    .slice(0, 2)
    .map((p) => p[0])
    .join("")
    .toUpperCase();
}

const SIZES = {
  sm: "w-6 h-6 text-[10px]",
  md: "w-8 h-8 text-xs",
  lg: "w-10 h-10 text-sm",
};

export function Avatar({ name, size = "md", className }) {
  return (
    <div
      className={cn(
        "rounded-full flex items-center justify-center font-bold shrink-0 bg-primary text-primary-foreground",
        SIZES[size] || SIZES.md,
        className
      )}
    >
      {initials(name)}
    </div>
  );
}
