import { useId } from "react";
import { Card, CardAction, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { LayoutGrid, CalendarClock, PieChart, TrendingUp, ChevronDown } from "lucide-react";
import { TabSeccion } from "@/common/TabSeccion";

// Solo componentes acá (react-refresh/only-export-components) -- rutas,
// constantes y el hook de colapsadas viven en dashboardRouting.js.

export function CollapsibleCard({
  id, colapsadas, onToggle, title, description, summary, className, children, defaultCollapsed = false,
  open, onToggleOpen,
}) {
  // defaultCollapsed invierte la lectura del set persistido -- así una card
  // nueva puede arrancar plegada (ej. Herramientas en Hoy) sin
  // tocar el default de las cards existentes (Resumen/Cuotas/Categorías,
  // que arrancan expandidas). El toggle sigue siendo el mismo set en
  // localStorage, solo cambia qué significa "estar adentro".
  //
  // Modo controlado (`open`/`onToggleOpen`, ej. Agenda cuando hay un cierre
  // hoy): para un estado que depende del DATO de hoy, no de una preferencia
  // del usuario -- si se mezclara con `colapsadas` (persistido), el mismo
  // bit terminaría significando cosas distintas según el día (encontrado en
  // code review, ago-12: quedaba invertida, y después quedaba pegada
  // "abierta" para siempre en días sin cierre). Con `open` controlado desde
  // afuera, nunca toca localStorage -- arranca de nuevo en cada mount según
  // el dato de HOY, sin ensuciar la preferencia real del usuario.
  const controlado = open !== undefined;
  const colapsada = controlado ? !open : (defaultCollapsed ? !colapsadas.has(id) : colapsadas.has(id));
  const alClickear = controlado ? onToggleOpen : () => onToggle(id);
  const panelId = `${id}-panel`;
  // Auditoría UI 4-nov-26: el header entero era role="button", y ARIA
  // aplana los hijos de un botón -- el role="heading" de CardTitle se
  // perdía para lectores de pantalla. Patrón disclosure: heading > button.
  // El click en el resto del header sigue plegando (el del botón burbujea
  // hasta acá, así que se dispara una sola vez).
  return (
    <Card className={className}>
      <CardHeader className="cursor-pointer select-none" onClick={alClickear}>
        <CardTitle className="text-sm">
          <button
            type="button"
            aria-expanded={!colapsada}
            aria-controls={panelId}
            // El resumen y la descripción quedan fuera del botón (patrón
            // heading > button); aria-describedby se los lee igual a quien
            // usa lector de pantalla (auditoría a11y 19-28 nov-26).
            aria-describedby={[description && `${id}-desc`, summary != null && `${id}-summary`].filter(Boolean).join(" ") || undefined}
            className="flex w-full items-center gap-2 rounded-md text-left outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
          >
            {title}
          </button>
        </CardTitle>
        {description && <CardDescription id={`${id}-desc`}>{description}</CardDescription>}
        <CardAction className="flex items-center gap-2">
          {summary != null && <span id={`${id}-summary`} className="text-sm font-semibold">{summary}</span>}
          <ChevronDown className={`h-4 w-4 text-muted-foreground transition-transform ${colapsada ? "" : "rotate-180"}`} />
        </CardAction>
      </CardHeader>
      <CardContent id={panelId} hidden={colapsada}>{!colapsada && children}</CardContent>
    </Card>
  );
}

// Sub-vistas de "Finanzas" (reorg ago-11: antes eran 6 destinos de Inicio
// con un color propio cada uno -- mockup aprobado por Martin simplifica a
// un solo acento (--primary) para toda la nav, reservando color para
// estados semánticos (urgente/alerta/positivo) en vez de identidad de
// sección. "Para hoy"/"Registros" salieron del grupo: ahora son la
// pantalla "Hoy" del nivel de arriba, sin sub-nav propia -- ver App.jsx.
// Pagos salió de acá (ago-26): ahora tiene su propio lugar en la tab bar
// principal (ver App.jsx) -- dejarlo también acá lo duplicaba en dos
// niveles de navegación a la vez, sin necesidad.
const FINANZAS_TABS = [
  { value: "resumen", label: "Resumen", icon: LayoutGrid },
  { value: "cuotas", label: "Cuotas", icon: CalendarClock },
  { value: "categorias", label: "Categ.", icon: PieChart },
  { value: "proyeccion", label: "Proyec.", icon: TrendingUp },
];

export function FinanzasPillNav({ seg, setSeg }) {
  // Resumen funciona como portada de Finanzas y ofrece sus propios accesos
  // grandes. En las vistas de detalle, esta fila queda como navegación
  // contextual para volver o saltar entre análisis sin competir con la BU.
  // Pagos igual (ago-26): ya no es parte del espacio Finanzas, tiene su
  // propio lugar en la tab bar principal -- mostrar acá una nav de Finanzas
  // sin ningún ítem activo (pagos ya no está en FINANZAS_TABS) confundiría
  // más de lo que ayuda.
  if (seg === "resumen" || seg === "pagos") return null;
  return (
    <div className="flex gap-1.5 overflow-x-auto pb-1">
      {FINANZAS_TABS.map((s) => (
        <div key={s.value} className="min-w-20 flex-1">
          <TabSeccion active={seg === s.value} icon={s.icon} label={s.label}
                      color="var(--primary)" colorBg="var(--accent)" onClick={() => setSeg(s.value)} />
        </div>
      ))}
    </div>
  );
}

// Selector de mes compartido por Cuotas y Categorías (modo "actual") --
// Resumen no lo renderiza pero sí lee el mesElegido resultante.
export function MesSelector({ meses, value, onChange, label = "Mes:" }) {
  // useId (14-sep-26, auditoría cruzada): antes era un id fijo
  // ("finanzas-mes") -- dos instancias renderizadas a la vez (ej.
  // Categorías en modo comparación, Desde/Hasta) terminaban con el mismo
  // id, rompiendo la asociación label→control.
  const selectId = `finanzas-mes-${useId()}`;
  return (
    <div className="flex items-center gap-2">
      <Label htmlFor={selectId} className="text-sm text-muted-foreground">{label}</Label>
      <Select value={value} onValueChange={onChange}>
        <SelectTrigger id={selectId} className="w-28"><SelectValue /></SelectTrigger>
        <SelectContent>
          {meses.map((m) => <SelectItem key={m} value={m}>{m}</SelectItem>)}
        </SelectContent>
      </Select>
    </div>
  );
}
