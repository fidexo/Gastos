import { useMemo } from "react";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { mesesCercanos } from "./dates";

export function SelectMes({ value, onValueChange, className, atras = 8, adelante = 3, id, ariaLabel = "Mes", mesesDisponibles, autoFocus }) {
  const opciones = useMemo(() => {
    // `mesesDisponibles` (ej. /api/meses-disponibles): para pantallas que
    // solo deben ofrecer meses con datos reales, no cualquier mes del
    // calendario (hallazgo real, 5-sep-26: tras acotar RESUMEN a partir de
    // ago-26, el selector seguía mostrando meses viejos sin nada cargado,
    // y en Mis Pagos eso terminaba en un error crudo del backend en vez de
    // un estado vacío). Sin esta prop, sigue el comportamiento de siempre
    // (rango de calendario fijo) -- necesario donde SÍ hace falta elegir un
    // mes sin datos todavía (ej. Cargar gasto, mover un movimiento de mes).
    if (mesesDisponibles) {
      return value && !mesesDisponibles.includes(value) ? [value, ...mesesDisponibles] : mesesDisponibles;
    }
    const base = mesesCercanos(atras, adelante);
    // Si el valor actual (ej. viniendo de un filtro previo) quedó fuera del
    // rango default, lo agregamos igual arriba de todo para no perderlo.
    return value && !base.includes(value) ? [value, ...base] : base;
  }, [value, atras, adelante, mesesDisponibles]);

  return (
    <Select value={value} onValueChange={onValueChange}>
      <SelectTrigger id={id} aria-label={ariaLabel} autoFocus={autoFocus} className={className}><SelectValue /></SelectTrigger>
      <SelectContent>
        {opciones.map((m) => <SelectItem key={m} value={m}>{m}</SelectItem>)}
      </SelectContent>
    </Select>
  );
}
