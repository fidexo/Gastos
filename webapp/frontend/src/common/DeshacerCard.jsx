import { useEffect, useState } from "react";
import { Card, CardContent } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Loader2 } from "lucide-react";
import { api } from "@/lib/api";
import { fmtPesos } from "./format";

function describirCambio(c) {
  switch (c.tipo) {
    case "gasto_bot": return `Gasto: ${c.descripcion} (${fmtPesos(c.monto)})`;
    case "mail_bna": return `Consumo tarjeta: ${c.descripcion} (${fmtPesos(c.monto)})`;
    case "carga": return `${c.concepto} en ${c.mes}`;
    case "pago": return `Pago de ${c.quien} (${c.tipo_pago === "pago_a_mi" ? "a mí" : "a la tarjeta"})`;
    case "pago_propio": return `Pago propio: ${c.concepto} en ${c.mes} (${fmtPesos(c.monto)})`;
    case "ledger_mov_pg": return `Gasto compartido: ${c.descripcion} (${fmtPesos(c.monto)})`;
    case "diccionario": case "diccionario_actualizar": return `Diccionario: "${c.palabra}"`;
    default: return c.tipo;
  }
}

export function DeshacerCard({ refreshSignal } = {}) {
  const [cambios, setCambios] = useState(null);
  const [error, setError] = useState(null);
  const [deshaciendo, setDeshaciendo] = useState(false);
  const [mensaje, setMensaje] = useState(null);

  const [recargando, setRecargando] = useState(false);
  // El error se limpia recién con la respuesta (auditoría UX 16-nov-26): antes
  // "Reintentar" hacía desaparecer la card y, si volvía a fallar, reaparecía
  // idéntica sin ninguna señal de que se reintentó.
  const cargar = () => {
    setRecargando(true);
    api.listarCambios()
      .then((c) => { setCambios(c); setError(null); })
      .catch((e) => setError(e.message))
      .finally(() => setRecargando(false));
  };

  // refreshSignal (ago-10): opcional -- quien la use puede incrementar un
  // contador propio tras una acción (ej. cargar un gasto) para que esta
  // card se refresque y muestre esa acción como "último cambio" sin
  // esperar a un remount. Sin usarlo, se comporta igual que antes (una
  // sola carga al montar).
  useEffect(() => {
    // queueMicrotask (mismo motivo que Dashboard.jsx): cargar() ahora hace
    // un setState sincrónico (setError(null)) -- llamarlo directo en el
    // cuerpo del efecto dispara cascading renders.
    queueMicrotask(() => cargar());
  }, [refreshSignal]);

  const deshacer = async () => {
    setDeshaciendo(true);
    setMensaje(null);
    try {
      const res = await api.deshacer(1);
      // Reversión parcial: el backend devuelve hechos Y error -- mostrar ambos.
      const hechos = (res.hechos || []).join(", ");
      setMensaje({
        texto: res.error ? [hechos, res.error].filter(Boolean).join(". ") : hechos || "Listo",
        error: !!res.error,
      });
      cargar();
    } catch (e) {
      setError(e.message);
    } finally {
      setDeshaciendo(false);
    }
  };

  // Antes un error acá escondía la card entera (return null), igual que
  // "no hay nada que deshacer" -- code review (Codex, 4-sep-26): una falla
  // transitoria de listarCambios no significa que no haya nada deshacible,
  // pero se leía exactamente igual. Ver [[deshacer_modificar_cobertura_incompleta]]
  // sobre por qué esta card en particular ya tuvo incidentes reales.
  if (error) return (
    <Card>
      <CardContent className="flex items-center justify-between gap-3 py-3 text-sm">
        <span className="text-destructive">No se pudo cargar el último cambio.</span>
        <Button size="sm" variant="outline" onClick={cargar} disabled={recargando} className="shrink-0">
          {recargando && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}
          {recargando ? "Reintentando..." : "Reintentar"}
        </Button>
      </CardContent>
    </Card>
  );
  if (!cambios || cambios.length === 0) {
    // Al deshacer el único cambio pendiente la card se vaciaba y el mensaje de
    // confirmación desaparecía sin que se llegara a leer.
    if (!mensaje) return null;
    return (
      <Card>
        <CardContent
          className={`py-3 text-sm ${mensaje.error ? "text-destructive" : "text-success"}`}
          role={mensaje.error ? "alert" : "status"}
        >{mensaje.texto}</CardContent>
      </Card>
    );
  }
  const ultimo = cambios[cambios.length - 1];

  return (
    <Card>
      <CardContent className="flex items-center justify-between gap-3 py-3">
        <div className="text-sm min-w-0">
          <span className="text-muted-foreground">Último cambio: </span>
          <span className="whitespace-normal break-words">{describirCambio(ultimo)}</span>
          {mensaje && (
            <div
              role={mensaje.error ? "alert" : "status"}
              className={`text-xs mt-0.5 ${mensaje.error ? "text-destructive" : "text-success"}`}
            >{mensaje.texto}</div>
          )}
        </div>
        <Button
          size="sm" variant="outline" onClick={deshacer}
          // Hallazgo real (auditoría UX 3-oct-26): si el paso de actualizar
          // la pila de historial fallaba tras una reversión parcial, el
          // backend avisa "no repitas esta acción, refrescá la página" pero
          // el botón quedaba habilitado igual -- un segundo toque repetía
          // _revertir_cambio sobre una entrada que ya se deshizo y podía
          // pisar en silencio una edición distinta más reciente.
          disabled={deshaciendo || mensaje?.error} className="shrink-0"
        >
          {deshaciendo && <Loader2 className="h-3.5 w-3.5 animate-spin" />} ↩️ Deshacer
        </Button>
      </CardContent>
    </Card>
  );
}
