import { useCallback, useEffect, useId, useRef, useState } from "react";
import { Card, CardContent, CardHeader, CardTitle, CardDescription, CardAction } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Avatar } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { ConfirmDialog } from "@/components/ConfirmDialog";
import { EmptyState } from "@/components/EmptyState";
import { Skeleton } from "@/components/ui/skeleton";
import { RefreshCw, ArrowRight, CalendarClock, CreditCard, Scale, X, Loader2, LayoutGrid, Receipt, Trash2, ChevronLeft, Undo2, Search, Mail } from "lucide-react";
import { api } from "@/lib/api";
import { AnimatedNumber } from "@/components/ui/animated-number";
import { useToast } from "@/components/toast-context";
import { mesActual, mesANumero, sumarMes } from "@/common/dates";
import { SelectMes } from "@/common/SelectMes";
import { TabSeccion } from "@/common/TabSeccion";
import { parseMontoArg } from "@/common/format";
import { MONEDAS_LEDGER, fmtMonto, agruparPorMes, agruparPorContraparte, repartirPorPeriodo, mergeLedgerPorPersona, contraparteDeMov, parteDeGasto, splitsInvalidos } from "./ledgerHelpers";

// Form de gasto del ledger -- port del ExpenseForm de splitapp (división
// igual/exacta/porcentaje con validación en vivo), adaptado a los
// componentes y tokens de Fincheck. A nivel de módulo, nunca declarado
// dentro de otro componente (regla del proyecto, ver gotcha de MesCompSelect).
export function GastoLedgerForm({ categorias, integrantes = [], inicial = null, alcanceInicial = "solo", actorPersona = "", onGuardado, onCancelar }) {
  const personas = integrantes;
  const idsPersonas = personas.map((p) => typeof p === "string" ? p : p.user_id);
  const nombrePersona = (userId) => {
    const persona = personas.find((p) => (typeof p === "string" ? p : p.user_id) === userId);
    return typeof persona === "string" ? persona : (persona?.full_name || persona?.nombre || userId);
  };
  const isoFecha = inicial?.fecha ? inicial.fecha.split("/").reverse().join("-") : new Date().toLocaleDateString("en-CA");
  const [descripcion, setDescripcion] = useState(inicial?.descripcion || "");
  const [fecha, setFecha] = useState(isoFecha);
  const [monto, setMonto] = useState(inicial?.monto ?? "");
  const [moneda, setMoneda] = useState(inicial?.moneda || "ARS");
  const [categoria, setCategoria] = useState(inicial?.categoria || "");
  const [pagadoPor, setPagadoPor] = useState(inicial?.pagado_por || actorPersona);
  const [participantes, setParticipantes] = useState(inicial?.participantes || (idsPersonas.length === 2 ? idsPersonas : [actorPersona, idsPersonas.find((p) => p !== actorPersona) || idsPersonas[0]]));
  const [modo, setModo] = useState(inicial?.modo || "igual");
  const [splits, setSplits] = useState(inicial?.splits || {});
  const [recurrencia, setRecurrencia] = useState(inicial?.tipo || "unico");
  const [mesInicio, setMesInicio] = useState(inicial?.mes_inicio || mesActual());
  const [cantidad, setCantidad] = useState(inicial?.cantidad || 2);
  const [montoTipo, setMontoTipo] = useState(inicial?.monto_tipo || "cuota");
  const [alcance, setAlcance] = useState(alcanceInicial);
  const [enviando, setEnviando] = useState(false);
  const [error, setError] = useState(null);
  const toast = useToast();
  // Ids para asociar <label>/<Input> (hallazgo real, auditoría 18-sep): los
  // títulos "Descripción"/"Fecha"/"Monto" eran <div> visuales sin htmlFor,
  // un lector de pantalla no los anunciaba al enfocar el campo.
  const idDescripcion = useId();
  const idFecha = useId();
  const idMonto = useId();

  const toggleParticipante = (p) => {
    setParticipantes((prev) => prev.includes(p) ? prev.filter((x) => x !== p) : (prev.length < 2 ? [...prev, p] : prev));
  };

  // Las únicas categorías válidas son las de Fincheck.
  const categoriaValida = categorias.includes(categoria);
  // parseMontoArg, no Number(): con Number "15.000" daba 15 (auditoría UX
  // 11-nov-26, mismo bug ya corregido en CargarGasto/Movimientos el 21-sep).
  const aNumero = (v) => { const n = parseMontoArg(v); return Number.isFinite(n) ? n : 0; };
  const totalSplits = participantes.reduce((acc, p) => acc + aNumero(splits[p]), 0);
  const montoNum = aNumero(monto);
  const splitsInvalido = splitsInvalidos(modo, totalSplits, montoNum);
  const guardar = async () => {
    setError(null);
    setEnviando(true);
    try {
      const contraparte = contraparteDeMov({ pagado_por: pagadoPor, participantes }, actorPersona);
      const body = {
        descripcion, fecha, monto: montoNum, moneda, categoria,
        pagado_por: pagadoPor, participantes, modo,
        splits: modo === "igual" ? {} : Object.fromEntries(
          participantes.map((p) => [p, aNumero(splits[p])])),
        version: inicial?.version != null ? String(inicial.version) : null,
        alcance,
      };
      if (recurrencia !== "unico" && !inicial) {
        await api.ledgerCrearRecurrencia({
          ...body, descripcion, mes_inicio: mesInicio, tipo: recurrencia,
          cantidad: recurrencia === "fija" ? Number(cantidad) : null,
          monto_tipo: recurrencia === "fija" ? montoTipo : "cuota",
          origen_ref: null,
          numero_inicial: 1,
          numero_total: recurrencia === "fija" ? Number(cantidad) : null,
        }, contraparte);
      } else if (inicial) await api.ledgerEditarGasto(inicial.id, body, contraparte);
      else await api.ledgerCrearGasto(body, contraparte);
      toast(`Gasto compartido ${inicial ? "actualizado" : "cargado"}: ${descripcion} — ${fmtMonto(montoNum, moneda)}`);
      onGuardado();
    } catch (e) {
      setError(e.message);
    } finally {
      setEnviando(false);
    }
  };

  return (
    <div className="space-y-3 rounded-2xl border border-border p-3">
      <div className="grid grid-cols-2 gap-3">
        <div className="col-span-2">
          <label htmlFor={idDescripcion} className="text-xs text-muted-foreground mb-1 block">Descripción</label>
          <Input id={idDescripcion} value={descripcion} onChange={(e) => setDescripcion(e.target.value)} placeholder="Supermercado" />
        </div>
        {/* Fecha en su propia fila (ago-3): un <input type="date"> nativo en
            iOS puede renderizar más ancho que su columna de grid según el
            tamaño de letra del sistema, empujándose encima de Monto en vez
            de encogerse -- pasarla a col-span-2 la saca de esa pelea de
            ancho para siempre, sin depender de que el navegador respete
            el 1fr del grid con un elemento nativo reemplazado.
            `min-w-0` acá (ago-4, segunda vuelta): col-span-2 sacó la pelea
            CONTRA Monto, pero el widget nativo de iOS todavía podía forzar
            su propio ancho mínimo de contenido por encima del de la
            tarjeta -- min-w-0 en el ítem de grid + max-w-full/box-border
            en el input fuerzan a que respete el ancho disponible siempre,
            no solo cuando alcanza. */}
        <div className="col-span-2 min-w-0">
          <label htmlFor={idFecha} className="text-xs text-muted-foreground mb-1 block">Fecha</label>
          <Input id={idFecha} type="date" value={fecha} onChange={(e) => setFecha(e.target.value)} className="max-w-full box-border" />
        </div>
        <div>
          <label htmlFor={idMonto} className="text-xs text-muted-foreground mb-1 block">Monto</label>
          <Input id={idMonto} type="text" inputMode="decimal" value={monto} onChange={(e) => setMonto(e.target.value)} placeholder="50000" />
        </div>
        <div>
          <div className="text-xs text-muted-foreground mb-1">Moneda</div>
          <Select value={moneda} onValueChange={setMoneda}>
            <SelectTrigger className="w-full" aria-label="Moneda"><SelectValue /></SelectTrigger>
            <SelectContent>
              {MONEDAS_LEDGER.map((m) => <SelectItem key={m} value={m}>{m}</SelectItem>)}
            </SelectContent>
          </Select>
        </div>
        <div>
          <div className="text-xs text-muted-foreground mb-1">Categoría</div>
          <Select value={categoria} onValueChange={setCategoria}>
            <SelectTrigger className="w-full" aria-label="Categoría"><SelectValue placeholder="Elegí una categoría" /></SelectTrigger>
            <SelectContent>
              {categorias.map((c) => <SelectItem key={c} value={c}>{c}</SelectItem>)}
            </SelectContent>
          </Select>
        </div>
        <div>
          <div className="text-xs text-muted-foreground mb-1">Pagó</div>
          <Select value={pagadoPor} onValueChange={setPagadoPor}>
            <SelectTrigger className="w-full" aria-label="Pagó"><SelectValue /></SelectTrigger>
            <SelectContent>
              {idsPersonas.map((p) => <SelectItem key={p} value={p}>{nombrePersona(p)}</SelectItem>)}
            </SelectContent>
          </Select>
        </div>
      </div>

      <div>
        <div className="text-xs text-muted-foreground mb-1">Participantes · elegí 2</div>
        <div className="flex flex-wrap gap-2" role="group" aria-label="Participantes">
          {idsPersonas.map((p) => (
            <Button key={p} size="sm" variant={participantes.includes(p) ? "default" : "outline"}
                     aria-pressed={participantes.includes(p)}
                     disabled={!participantes.includes(p) && participantes.length >= 2}
                     onClick={() => toggleParticipante(p)}>
              {nombrePersona(p)}
            </Button>
          ))}
        </div>
      </div>

      <div>
        <div className="text-xs text-muted-foreground mb-1">División</div>
        <div className="flex flex-wrap gap-2" role="group" aria-label="División">
          {[["igual", "Partes iguales"], ["exacto", "Montos exactos"], ["porcentaje", "Porcentajes"]].map(([v, label]) => (
            <Button key={v} size="sm" variant={modo === v ? "default" : "outline"} aria-pressed={modo === v} onClick={() => setModo(v)}>
              {label}
            </Button>
          ))}
        </div>
      </div>

      {modo !== "igual" && (
        <div className="space-y-2">
          {participantes.map((p) => (
            <div key={p} className="flex items-center gap-2">
              <span className="text-sm w-24 truncate">{nombrePersona(p)}</span>
              <Input type="text" inputMode="decimal" className="flex-1"
                     aria-label={`${modo === "porcentaje" ? "Porcentaje" : "Monto"} para ${nombrePersona(p)}`}
                     value={splits[p] ?? ""} placeholder={modo === "porcentaje" ? "%" : "$"}
                     onChange={(e) => setSplits((prev) => ({ ...prev, [p]: e.target.value }))} />
            </div>
          ))}
          <div className={`text-xs ${splitsInvalido ? "text-destructive" : "text-muted-foreground"}`}>
            {modo === "porcentaje"
              ? `Suman ${totalSplits}% (deben sumar 100%)`
              : `Suman ${fmtMonto(totalSplits, moneda)} de ${fmtMonto(montoNum, moneda)}`}
          </div>
        </div>
      )}

      {/* Toggle en vez de mostrar siempre las 3 opciones de Modalidad
          (hallazgo real): la mayoría de los gastos son únicos, así que el
          caso default no debería mostrar ningún control de recurrencia --
          mismo patrón visual que "¿Es compartido?" de Cargar gasto. Apagar
          el toggle vuelve a "unico" directo, sin dejar la selección
          fija/mensual en un estado fantasma. */}
      {!inicial && (
        <div className="rounded-xl border p-3 space-y-3">
          <button
            type="button"
            onClick={() => setRecurrencia((r) => (r === "unico" ? "fija" : "unico"))}
            aria-pressed={recurrencia !== "unico"}
            className={`w-full text-left text-sm font-semibold flex items-center justify-between ${recurrencia !== "unico" ? "text-primary" : "text-muted-foreground"}`}
          >
            🔁 ¿Es recurrente?
            <span className={`text-xs px-2 py-0.5 rounded-full ${recurrencia !== "unico" ? "bg-primary text-primary-foreground" : "bg-muted"}`}>
              {recurrencia !== "unico" ? "Sí" : "No"}
            </span>
          </button>
          {recurrencia !== "unico" && (
            <div className="flex flex-wrap gap-2" role="group" aria-label="Recurrencia">
              {[["fija", "En cuotas"], ["mensual", "Mensual"]].map(([v, label]) => (
                <Button key={v} size="sm" variant={recurrencia === v ? "default" : "outline"}
                        aria-pressed={recurrencia === v} onClick={() => setRecurrencia(v)}>{label}</Button>
              ))}
            </div>
          )}
          {recurrencia !== "unico" && (
            <div className="grid grid-cols-2 gap-3">
              <div>
                <div className="text-xs text-muted-foreground mb-1">Primer mes</div>
                <SelectMes value={mesInicio} onValueChange={setMesInicio} className="w-full" atras={0} adelante={12} ariaLabel="Primer mes" />
              </div>
              {recurrencia === "fija" && (
                <div>
                  <div className="text-xs text-muted-foreground mb-1">Cantidad de cuotas</div>
                  <Input type="number" min="1" aria-label="Cantidad de cuotas" value={cantidad} onChange={(e) => setCantidad(e.target.value)} />
                </div>
              )}
              {recurrencia === "fija" && (
                <div className="col-span-2">
                  <div className="text-xs text-muted-foreground mb-1">El importe ingresado es</div>
                  <div className="flex gap-2" role="group" aria-label="Tipo de importe">
                    <Button size="sm" variant={montoTipo === "cuota" ? "default" : "outline"} aria-pressed={montoTipo === "cuota"} onClick={() => setMontoTipo("cuota")}>Por cuota</Button>
                    <Button size="sm" variant={montoTipo === "total" ? "default" : "outline"} aria-pressed={montoTipo === "total"} onClick={() => setMontoTipo("total")}>Total de la compra</Button>
                  </div>
                </div>
              )}
              {recurrencia === "mensual" && <p className="col-span-2 text-xs text-muted-foreground">Se genera hasta el mes siguiente y toma como base el último importe editado.</p>}
            </div>
          )}
        </div>
      )}
      {inicial?.serie_id && (
        <div className="space-y-2 rounded-xl bg-muted/50 p-3">
          <div className="text-xs font-medium">Aplicar cambios a</div>
          <div className="flex gap-2" role="group" aria-label="Alcance de los cambios">
            <Button size="sm" variant={alcance === "solo" ? "default" : "outline"} aria-pressed={alcance === "solo"} onClick={() => setAlcance("solo")}>Solo esta cuota</Button>
            <Button size="sm" variant={alcance === "futuras" ? "default" : "outline"} aria-pressed={alcance === "futuras"} onClick={() => setAlcance("futuras")}>Esta y las siguientes</Button>
          </div>
        </div>
      )}

      {error && <div role="alert" className="text-sm text-destructive">{error}</div>}
      <div className="flex gap-2">
        <Button onClick={guardar} disabled={enviando || splitsInvalido || (!fecha && recurrencia === "unico") || !descripcion.trim() || !categoriaValida || montoNum <= 0 || participantes.length !== 2 || !participantes.includes(pagadoPor) || (recurrencia === "fija" && Number(cantidad) < 1)}>
          {enviando && <Loader2 className="h-4 w-4 animate-spin" />} Guardar gasto
        </Button>
        <Button variant="outline" onClick={onCancelar} disabled={enviando}>Cancelar</Button>
      </div>
    </div>
  );
}

// `periodosAbiertos` (ago-5, opción C del mockup) es OPCIONAL a propósito:
// sólo "Personas" lo pasa (filas de `data.periodos` para esta contraparte,
// sin cerrar, saldo > 0, ordenadas del mes más viejo al más nuevo). Sin él
// (uso en "Resumen"), el componente queda IDÉNTICO a como estaba antes --
// alcance acotado que pidió Martin, "Resumen" no cambia.
function TransferenciaSugerida({ t, moneda, persona, onLiquidado, periodosAbiertos, nombreDe }) {
  const [confirmando, setConfirmando] = useState(false);
  const [enviando, setEnviando] = useState(false);
  const [montoInput, setMontoInput] = useState("");
  const [confirmandoExcedente, setConfirmandoExcedente] = useState(false);
  const toast = useToast();

  const conDesglose = Array.isArray(periodosAbiertos) && periodosAbiertos.length > 0;
  // ago-20, bug real reportado por Martin: `t.monto` es el saldo NETO
  // (ya descontó meses en sentido contrario, ej. un mes donde Bea te debe
  // a vos en vez de al revés) -- pero el desglose de abajo solo puede
  // saldar meses en ESTE sentido (un pago tuyo a Bea no puede saldar un
  // mes donde Bea te debe). Pagando el neto, siempre quedaba el último
  // mes "Parcial" aunque estuviera todo bien -- confuso, no matemática
  // rota. El total de referencia acá es la suma de los meses que este
  // pago SÍ puede saldar, para que pagarlo entero deje todo en $0/Completo.
  const totalMismaDireccion = conDesglose
    ? periodosAbiertos.reduce((suma, p) => suma + Math.abs(p.saldo), 0)
    : t.monto;
  const defaultMonto = conDesglose ? Math.abs(periodosAbiertos[0].saldo) : t.monto;
  // parseMontoArg, no Number(): "15.000" registraba un pago de $15
  // (auditoría 8-dic-26, mismo bug que GastoLedgerForm el 11-nov).
  const montoTipeado = parseMontoArg(montoInput);
  const monto = conDesglose ? (Number.isFinite(montoTipeado) ? montoTipeado : 0) : t.monto;
  const desglose = conDesglose ? repartirPorPeriodo(periodosAbiertos, monto) : null;

  const liquidar = async () => {
    if (!(monto > 0)) return;
    if (monto > totalMismaDireccion + 0.005 && !confirmandoExcedente) {
      setConfirmandoExcedente(true);
      return;
    }
    setEnviando(true);
    try {
      await api.ledgerLiquidar({ de: t.de, a: t.a, monto, moneda, fecha: new Date().toLocaleDateString("en-CA"), confirmar_excedente: confirmandoExcedente }, persona);
      toast(`Pago registrado: ${nombreDe(t.de)} → ${nombreDe(t.a)} ${fmtMonto(monto, moneda)}`);
      onLiquidado();
    } catch (e) {
      // El panel queda abierto con el monto tipeado para reintentar
      // (auditoría UX 10-nov-26: antes se cerraba y el monto parcial se perdía).
      toast(`Error al registrar el pago: ${e.message}`, "error");
      setEnviando(false);
    }
  };

  if (!confirmando) {
    return (
      <div className="flex items-center justify-between gap-2 py-1.5">
        <span className="text-sm min-w-0 truncate">
          <span className="font-medium">{nombreDe(t.de)}</span> le paga a <span className="font-medium">{nombreDe(t.a)}</span>
          {/* Moneda visible (ago-5, pedido de Martin: con dos monedas, dos
              filas seguidas decían LITERALMENTE lo mismo -- "Martin le paga
              a Bea" x2, sin forma de saber cuál era ARS y cuál USD). Sin el
              monto (eso sigue afuera a propósito, ver comentario de abajo),
              solo la moneda alcanza para distinguirlas -- y ahora además
              cada fila vive agrupada debajo del bloque de saldo de ESA
              moneda, no sueltas todas juntas al final. */}
          <span className="text-muted-foreground"> · {moneda}</span>
        </span>
        {/* Sin el monto pegado al botón (ago-5, pedido de Martin: "que no
            diga el saldo total, mejor así es más claro") -- mostrar el
            total ahí confundía, porque no es el monto que realmente se
            sugiere liquidar (eso ya se ve arriba, en "Deuda mensual"/"Deuda
            anual", y adentro del diálogo con el desglose). Rebautizado
            "Ingresar pago" (ago-5, segundo ajuste el mismo día, pedido de
            Martin) -- "Liquidar" quedaba ambiguo al lado de "Saldar mes". */}
        <Button size="sm" variant="outline" className="shrink-0" onClick={() => { setMontoInput(String(defaultMonto)); setConfirmandoExcedente(false); setConfirmando(true); }}>Ingresar pago</Button>
      </div>
    );
  }

  if (!conDesglose) {
    return (
      <div className="flex items-center justify-between gap-2 py-1.5">
        <span className="text-sm min-w-0 truncate">
          <span className="font-medium">{nombreDe(t.de)}</span> le paga a <span className="font-medium">{nombreDe(t.a)}</span>
        </span>
        <div className="flex items-center gap-2 shrink-0">
          <span className="font-medium text-sm">{fmtMonto(t.monto, moneda)}</span>
          <Button size="sm" variant="destructive" onClick={liquidar} disabled={enviando}>
            {enviando && <Loader2 className="h-4 w-4 animate-spin" />} ¿Confirmar?
          </Button>
        </div>
      </div>
    );
  }

  return (
    <div className="py-1.5 space-y-2">
      <div className="flex items-center justify-between gap-2 text-sm">
        <span><span className="font-medium">{nombreDe(t.de)}</span> le paga a <span className="font-medium">{nombreDe(t.a)}</span></span>
        <span className="text-xs text-muted-foreground">Debe {fmtMonto(totalMismaDireccion, moneda)} en total</span>
      </div>
      <div className="rounded-xl border border-border bg-muted/40 p-2.5 space-y-2">
        <div>
          <Input type="text" inputMode="decimal" value={montoInput} aria-label="Monto del pago"
                 onChange={(e) => { setMontoInput(e.target.value); setConfirmandoExcedente(false); }}
                 className="text-lg font-semibold tabular-nums" />
          <div className="text-xs text-muted-foreground mt-1">
            Saldo pendiente de <span className="font-medium">{periodosAbiertos[0].periodo}</span>, el mes más viejo sin cerrar.
          </div>
          {Math.abs(monto - totalMismaDireccion) > 0.5 && (
            <Button type="button" variant="link" size="xs"
                    className="px-0 mt-1 h-auto min-h-11"
                    onClick={() => setMontoInput(String(totalMismaDireccion))}>
              o saldar todo ({fmtMonto(totalMismaDireccion, moneda)})
            </Button>
          )}
        </div>
        {desglose.partes.length > 0 && (
          <div className="border-t border-border pt-1.5 space-y-1">
            <div className="eyebrow">Esto va a saldar</div>
            {desglose.partes.map((p) => (
              <div key={p.periodo} className="flex items-center justify-between gap-2 text-xs">
                <span className="flex items-center gap-1.5">
                  {p.periodo}
                  <Badge variant={p.completo ? "success" : "secondary"}>
                    {p.completo ? "Completo" : "Parcial"}
                  </Badge>
                </span>
                <span className="tabular-nums">{p.completo ? fmtMonto(p.cubre, moneda) : `${fmtMonto(p.cubre, moneda)} de ${fmtMonto(p.total, moneda)}`}</span>
              </div>
            ))}
          </div>
        )}
        {monto > totalMismaDireccion + 0.005 && <div className="rounded-lg border border-warning/40 bg-warning/10 p-2 text-xs text-warning">El pago supera el saldo en {fmtMonto(monto - totalMismaDireccion, moneda)}. Si seguís, queda como saldo a favor.</div>}
      </div>
      <div className="flex justify-end gap-2">
        <Button size="sm" variant="outline" onClick={() => { setConfirmando(false); setConfirmandoExcedente(false); }} disabled={enviando}>Cancelar</Button>
        <Button size="sm" variant="destructive" onClick={liquidar} disabled={enviando || !(monto > 0)}>
          {enviando && <Loader2 className="h-4 w-4 animate-spin" />} {confirmandoExcedente ? "Confirmar saldo a favor" : `Ingresar pago ${fmtMonto(monto, moneda)}`}
        </Button>
      </div>
    </div>
  );
}

// Monto de una fila de gasto (1-sep-26, pedido de Martin con Splitwise de
// referencia): antes cada fila solo mostraba el total del gasto -- para
// saber "cuánto me corresponde a mí" había que hacer la cuenta a mano
// (dividir, o restar el split ajeno). Ahora la parte de la CONTRAPARTE en
// ESTE gasto puntual es lo prominente (coloreada como el resto de la app,
// verde "te debe"/rojo "le debés"), el total queda como dato secundario
// abajo -- ya no como único número. Splitwise muestra algo parecido
// ("prestaste $X"), pero ahí solo se ve un lado; acá el total sigue
// visible siempre, así nunca hace falta adivinar el otro lado restando.
// Saldo inicial y saldo trasladado de un cierre: el backend rechaza editarlos
// o borrarlos (422, auditoría 15-nov-26) -- se corrigen reabriendo el cierre.
const esProtegido = (g) => g.origen === "saldo_inicial" || g.origen === "saldo_favor";

function MontoGasto({ g, personaActual, nombreDe }) {
  const parte = parteDeGasto(g, personaActual);
  if (!parte) {
    return <span className="font-medium">{fmtMonto(g.monto, g.moneda)}</span>;
  }
  return (
    <div className="text-right leading-tight">
      <div className={`font-medium ${parte.teDebe ? "text-success" : "text-destructive"}`}>
        {parte.teDebe ? `${nombreDe(parte.contraparte)} te debe ` : "Le debés "}
        {fmtMonto(parte.monto, g.moneda)}
      </div>
      <div className="text-xs text-muted-foreground">de {fmtMonto(g.monto, g.moneda)} total</div>
    </div>
  );
}

// Secciones propias de Compartido (ago-3): antes vivía adentro de Inicio
// (7mo segmento de SEGMENTOS_INICIO) con todo el contenido apilado en una
// sola vista "nativo". Ahora que tiene su propio ícono en la tab bar
// (ver NAV_ITEMS), ya no tiene sentido mostrar el menú de Inicio arriba --
// este toggle propio reemplaza a SegmentosInicioNav para esta pantalla.
// Identidad por sección (ago-3, mockup aprobado por Martin): cada una con
// su propio ícono + color -- "Resumen" reusa el azul de --primary (es la
// vista por default, tiene sentido que comparta el acento de la app);
// "Papelera" reusa el gris de --muted-foreground (de baja prioridad a
// propósito). Los otros tres son tokens nuevos en index.css
// (--seccion-{gastos,recurrencias}{,-bg}). Colores vía inline
// style, NUNCA como clase Tailwind arbitraria construida dinámicamente
// (bg-[var(--x-${y})]) -- el JIT de Tailwind solo detecta clases que
// aparecen completas y literales en el código fuente, una interpolada así
// no genera CSS y el color se pierde en silencio.
const VISTAS_COMPARTIDO = [
  { value: "resumen", label: "Resumen", icon: LayoutGrid, color: "var(--primary)", colorBg: "var(--accent)" },
  { value: "gastos", label: "Gastos", icon: Receipt, color: "var(--seccion-gastos)", colorBg: "var(--seccion-gastos-bg)" },
  { value: "recurrencias", label: "Recurrencias", icon: RefreshCw, color: "var(--seccion-recurrencias)", colorBg: "var(--seccion-recurrencias-bg)" },
];

// Alta de una relación bilateral nueva (ago-20, Tanda C) -- crea la
// persona (placeholder, sin login todavía) y un grupo aparte para ella,
// vía POST /api/ledger/integrantes (ver fincheck.crear_persona_bilateral).
function FormAgregarIntegrante({ onCancelar, onCreado }) {
  const [nombre, setNombre] = useState("");
  const [email, setEmail] = useState("");
  const [enviando, setEnviando] = useState(false);
  const [error, setError] = useState(null);
  const toast = useToast();

  const crear = async () => {
    setError(null);
    setEnviando(true);
    try {
      await api.ledgerAgregarIntegrante(nombre.trim(), email.trim() || undefined);
      toast(`Persona agregada: ${nombre.trim()}`);
      onCreado();
    } catch (e) {
      setError(e.message);
    } finally {
      setEnviando(false);
    }
  };

  return (
    <div className="space-y-2 rounded-xl border border-border p-2.5">
      <Input placeholder="Nombre" aria-label="Nombre de la persona" value={nombre} onChange={(e) => setNombre(e.target.value)} />
      <Input placeholder="Mail (opcional, para cuando tenga su propio login)" aria-label="Mail (opcional)" value={email} onChange={(e) => setEmail(e.target.value)} />
      {error && <div role="alert" className="text-xs text-destructive">{error}</div>}
      <div className="flex gap-2">
        <Button size="sm" onClick={crear} disabled={enviando || !nombre.trim()}>
          {enviando && <Loader2 className="h-4 w-4 animate-spin" />} Agregar
        </Button>
        <Button size="sm" variant="outline" onClick={onCancelar} disabled={enviando}>Cancelar</Button>
      </div>
    </div>
  );
}

function CompartidoCard({ auth } = {}) {
  const [data, setData] = useState(null);
  const [relaciones, setRelaciones] = useState(null); // identidades + group_id de todas las relaciones bilaterales
  const [integrantes, setIntegrantes] = useState(null); // estado (activo/archivado) de todas las relaciones, lazy (ver "Gestionar integrantes")
  const [loadingIntegrantes, setLoadingIntegrantes] = useState(false);
  const [vista, setVista] = useState("resumen");
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(true);
  const [formAbierto, setFormAbierto] = useState(false);
  const [editando, setEditando] = useState(null);
  const [alcanceEdicion, setAlcanceEdicion] = useState("solo");
  // 2-sep-26, bug real reportado por Martin: "Editar" en una fila lejos
  // del tope (ej. dentro de "Otros gastos", varias pantallas de scroll
  // abajo) abría el formulario arriba de todo, fuera de vista -- daba la
  // sensación de que no pasó nada si no sabías que había que subir. El
  // mismo ref sirve para las dos ubicaciones donde puede renderizar el
  // formulario (detalle de persona y pestaña Gastos) -- solo una está
  // montada a la vez.
  const formRef = useRef(null);
  useEffect(() => {
    if (formAbierto) formRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, [formAbierto]);
  const [categorias, setCategorias] = useState([]);
  const [borrando, setBorrando] = useState(null); // id en confirmación de borrado
  const [recurrencias, setRecurrencias] = useState([]);
  const [recurrenciasFallidas, setRecurrenciasFallidas] = useState(0);
  const [personaVista, setPersonaVista] = useState(null);
  const [actividad, setActividad] = useState(null);
  const [loadingActividad, setLoadingActividad] = useState(false);
  // Auditoría UX 12-dic-26: un error se mostraba como "Sin actividad" y no
  // se reintentaba (la lista quedaba en [] en vez de null).
  const [errorActividad, setErrorActividad] = useState(false);
  const [reabriendoMes, setReabriendoMes] = useState(null); // {periodo, persona, moneda}
  const [confirmandoCierre, setConfirmandoCierre] = useState(null); // clave `${periodo}-${moneda}` en confirmación
  const [confirmandoSaldarMes, setConfirmandoSaldarMes] = useState(null); // clave `${periodo}-${moneda}` en confirmación
  const [mesAbierto, setMesAbierto] = useState(null); // clave `${periodo}-${moneda}` expandida en "Meses pendientes"; null = usar el default (el más viejo)
  // 2-sep-26, pedido de Martin: los grupos de "Otros gastos" (meses ya
  // saldados/cerrados) también tienen que poder plegarse -- antes
  // listaban TODOS los gastos del mes de una, sin forma de ocultarlos.
  // Mismo criterio que mesAbierto: null = default (el primero, el más
  // reciente, arranca expandido), el resto plegado.
  const [grupoGastoAbierto, setGrupoGastoAbierto] = useState(null);
  const [busquedaGastos, setBusquedaGastos] = useState("");
  const [personaGastos, setPersonaGastos] = useState("todos");
  const [formIntegranteAbierto, setFormIntegranteAbierto] = useState(false);
  const [editandoEmailDe, setEditandoEmailDe] = useState(null); // nombre del integrante cuyo expected_email se está editando (solo admin)
  const [emailIntegranteInput, setEmailIntegranteInput] = useState("");
  const [conexionAConfirmar, setConexionAConfirmar] = useState(null);
  // Id de la acción puntual en curso (ej. `saldar-${clave}`, `restaurar-${g.id}`)
  // -- code review (Codex, 4-sep-26): estas mutaciones son inline (sin
  // `busy`/`enviando` propio como el resto de la app) y algunas cierran su
  // ConfirmDialog ANTES de esperar la respuesta (setConfirmandoX(null) antes
  // del await), así que el botón que reabre ese mismo diálogo volvía a
  // quedar clickeable mientras el pedido anterior seguía en vuelo -- riesgo
  // real de duplicar un pago (Saldar mes) si el usuario lo tocaba dos veces.
  const [accionEnCurso, setAccionEnCurso] = useState(null);
  const toast = useToast();

  const abrirPersona = (persona) => {
    setActividad(null); setErrorActividad(false); setConfirmandoCierre(null); setConfirmandoSaldarMes(null); setMesAbierto(null);
    setFormAbierto(false); setEditando(null); setAlcanceEdicion("solo"); setGrupoGastoAbierto(null);
    setPersonaVista(persona);
  };

  // actividadReqRef (code review, 4-sep-26): mismo patrón que reqRef en
  // Movimientos.jsx -- abrir la actividad de una persona y, antes de que
  // responda, entrar rápido a la de otra, podía dejar la respuesta vieja
  // pisando la actividad de la persona nueva si llegaba después.
  const actividadReqRef = useRef(0);
  const cargarActividad = (persona) => {
    const idPedido = ++actividadReqRef.current;
    setLoadingActividad(true);
    setErrorActividad(false);
    api.ledgerActividad(persona)
      .then((r) => { if (actividadReqRef.current === idPedido) setActividad(r.actividad || []); })
      .catch(() => { if (actividadReqRef.current === idPedido) { setActividad(null); setErrorActividad(true); } })
      .finally(() => { if (actividadReqRef.current === idPedido) setLoadingActividad(false); });
  };

  // "papelera" reusa DELETE /api/ledger/gastos/{id} (mismo mecanismo
  // recuperable que ya usa la pestaña Papelera); "cierre" es el revert
  // nuevo (ago-5) que marca el cierre como revertido y manda a papelera
  // el saldo trasladado que generó -- ver skill ledger-recurrencias.
  const revertirActividad = async (item, persona) => {
    try {
      if (item.revert.tipo === "papelera") {
        await api.ledgerEliminar(item.revert.id, "solo", persona);
      } else {
        await api.ledgerCerrarMesRevertir(item.revert, persona);
      }
      toast("Revertido.");
      cargar();
      cargarActividad(personaVista);
    } catch (e) {
      toast(`No se pudo revertir: ${e.message}`, "error");
    }
  };

  // Una relación bilateral = un grupo separado en Postgres (ago-20, Tanda
  // C) -- "Compartido" sigue siendo un ledger único a nivel de UI, así que
  // se pide una llamada por relación (ver [[Skills/fincheck-supabase-migration/SKILL.md]])
  // y se mergean con mergeLedgerPorPersona. Con una sola relación (caso de
  // Dani, o Martin recién activado) esto degenera a la llamada única de
  // siempre.
  // cargarReqRef (mismo patrón que actividadReqRef arriba): disparar una
  // mutación (saldar, borrar, mover mes...) llama a cargar() de nuevo antes
  // de que la anterior responda -- sin esto, una respuesta vieja que llega
  // después podía pisar el estado con datos que ya no incluyen el cambio
  // más reciente.
  const cargarReqRef = useRef(0);
  const errorCargaRef = useRef(null);
  const enfocarErrorCargaRef = useRef(false);
  const cargar = useCallback((enfocarError = false) => {
    const idPedido = ++cargarReqRef.current;
    enfocarErrorCargaRef.current = enfocarError;
    setLoading(true);
    setError(null);
    // Un solo pedido con todo (antes: relaciones + 2 por persona, que hacían
    // cola en el pool de conexiones, ver /api/ledger/compartido).
    api.ledgerCompartido()
      .then((r) => {
        if (cargarReqRef.current !== idPedido) return;
        const lista = r.relaciones || [];
        const entradas = lista.map((x) => r.por_persona?.[x.user_id]);
        // Sin el ledger de una persona faltarían sus deudas: se trata como
        // error de carga (mismo criterio que antes, Promise.all rechazaba).
        const sinLedger = entradas.find((e) => !e?.ledger);
        if (sinLedger !== undefined) throw new Error(sinLedger?.error || "No se pudo cargar el ledger.");
        setRelaciones(lista);
        setData(mergeLedgerPorPersona(entradas.map((e) => e.ledger)));
        // Una relación cuyas recurrencias fallaron no es "sin compromisos": se cuenta para avisar.
        setRecurrenciasFallidas(entradas.filter((e) => !Array.isArray(e.recurrencias)).length);
        setRecurrencias(entradas.flatMap((e) => e.recurrencias || []));
      })
      .catch((e) => { if (cargarReqRef.current === idPedido) setError(e.message); })
      .finally(() => { if (cargarReqRef.current === idPedido) setLoading(false); });
  }, []);

  useEffect(() => {
    if (!error || !enfocarErrorCargaRef.current) return;
    enfocarErrorCargaRef.current = false;
    errorCargaRef.current?.focus();
  }, [error]);

  // Fan-out sobre TODAS las relaciones (ago-20, Tanda C) -- antes esto era
  // una sola llamada porque sólo existía el grupo Martin-Daniela. Martin
  // ("Martin") sale repetido una vez por relación; se dedupe por nombre
  // (última relación gana, da igual, es siempre el mismo actor).
  const cargarIntegrantes = async () => {
    if (loadingIntegrantes) return integrantes || [];
    setLoadingIntegrantes(true);
    try {
      const relacionesIds = (relaciones || []).map((r) => r.user_id);
      const payloads = await Promise.all(relacionesIds.map((id) => api.ledgerIntegrantes(id)));
      const porId = new Map();
      for (const p of payloads) for (const i of p.integrantes || []) porId.set(i.user_id, i);
      const lista = [...porId.values()];
      setIntegrantes(lista);
      return lista;
    } catch (e) {
      toast(`No se pudieron cargar los integrantes: ${e.message}`, "error");
      return [];
    } finally {
      setLoadingIntegrantes(false);
    }
  };

  useEffect(() => {
    cargar();
  }, [cargar]);

  useEffect(() => {
    if (!formAbierto || categorias.length > 0) return;
    // Sin categorías el <Select> del form queda vacío y el guardado se
    // bloquea (ver categoriaValida en GastoLedgerForm) sin ninguna pista de
    // por qué -- a diferencia de una carga secundaria de verdad, acá vale
    // avisar.
    api.categorias().then((r) => setCategorias(r.categorias))
      .catch((e) => toast(`No se pudieron cargar las categorías: ${e.message}`, "error"));
  }, [formAbierto, categorias.length, toast]);

  const eliminar = async (id, alcance = "solo", persona) => {
    setBorrando(null);
    try {
      await api.ledgerEliminar(id, alcance, persona);
      toast("Movimiento eliminado.");
      cargar();
    } catch (e) {
      toast(`Error al eliminar: ${e.message}`, "error");
    }
  };

  const saldos = data?.saldos || {};
  const transferencias = data?.transferencias || {};
  const movimientos = data?.movimientos || [];
  const saldados = data?.saldados || [];
  const papelera = data?.papelera || [];
  const personaActual = data?.persona || "";
  const nombreDe = (userId) => {
    if (userId === personaActual) return data?.persona_nombre || userId;
    const identidad = (integrantes || []).find((p) => p.user_id === userId)
      || (relaciones || []).find((p) => p.user_id === userId);
    return identidad?.full_name || identidad?.nombre || userId;
  };
  const personaVistaNombre = personaVista ? nombreDe(personaVista) : "";
  const periodos = data?.periodos || [];
  const periodosAbiertos = periodos.filter((p) => !p.cerrado);
  const periodosCerrados = periodos.filter((p) => p.cerrado);
  // Gastos de un mes cerrado: el backend rechaza editarlos/borrarlos (409),
  // así que en vez de Editar/Borrar se ofrece reabrir el mes (auditoría UX
  // 18-nov-26: desde Compartido no había salida, solo desde Hoy).
  const clavesCerradas = new Set(periodosCerrados.map((p) => `${p.periodo}|${p.persona}|${p.moneda}`));
  const mesCerrado = (g) => !g.es_pago && clavesCerradas.has(`${g.periodo}|${contraparteDeMov(g, personaActual)}|${g.moneda}`);
  const botonReabrir = (g) => (
    <Button size="sm" variant="ghost" onClick={() => setReabriendoMes({ periodo: g.periodo, persona: contraparteDeMov(g, personaActual), moneda: g.moneda })}>
      Reabrir {g.periodo}
    </Button>
  );
  const reabrirMes = async () => {
    const m = reabriendoMes;
    setReabriendoMes(null);
    try {
      await api.ledgerCerrarMesRevertir(m, m.persona);
      toast(`Se reabrió ${m.periodo}.`);
      cargar();
    } catch (e) {
      toast(`No se pudo reabrir: ${e.message}`, "error");
    }
  };
  const recurrenciasActivas = recurrencias.filter((r) => r.estado === "activa");
  const personasEnMovimientos = [...new Set(movimientos.flatMap((m) => [m.pagado_por, ...(m.participantes || [])]).filter(Boolean))]
    .sort((a, b) => nombreDe(a).localeCompare(nombreDe(b), "es"));
  const textoBusqueda = busquedaGastos.trim().toLocaleLowerCase("es");
  const movimientosVisibles = movimientos.filter((m) => {
    const coincidePersona = personaGastos === "todos" || m.pagado_por === personaGastos || (m.participantes || []).includes(personaGastos);
    const texto = [m.descripcion, m.categoria, nombreDe(m.pagado_por), ...(m.participantes || []).map(nombreDe)].filter(Boolean).join(" ").toLocaleLowerCase("es");
    return coincidePersona && (!textoBusqueda || texto.includes(textoBusqueda));
  });
  const papeleraPorPersona = agruparPorContraparte(papelera, personaActual, undefined, nombreDe);
  const primeraOcurrenciaPorSerie = new Map();
  for (const mov of movimientos) {
    if (mov.serie_id && !primeraOcurrenciaPorSerie.has(mov.serie_id)) primeraOcurrenciaPorSerie.set(mov.serie_id, mov);
  }
  const recurrenciasPorPersona = agruparPorContraparte(
    recurrenciasActivas,
    personaActual,
    (r) => primeraOcurrenciaPorSerie.get(r.id) || r,
    nombreDe,
  );

  // "Personas" (ago-5, pedido de Martin: ver todos los gastos mezclados
  // con todo el mundo "es un quilombo, no se entiende nada" -- quería
  // algo como el panel persona-por-persona de Splitwise, pero con el
  // formato de Fincheck). Sólo entran acá personas con saldo pendiente
  // (mismo criterio que ya usa "Saldos {moneda}" en Resumen, |saldo| >
  // 0.005) -- alguien ya saldado no aporta nada a esta vista.
  const personasPorSaldo = {};
  Object.entries(saldos).forEach(([moneda, porPersona]) => {
    Object.entries(porPersona).forEach(([persona, v]) => {
      if (Math.abs(v) > 0.005) {
        personasPorSaldo[persona] = { ...(personasPorSaldo[persona] || {}), [moneda]: v };
      }
    });
  });
  // Si dos meses abiertos se compensan exactamente, el neto es cero pero
  // todavía hay períodos que revisar/cerrar. No deben desaparecer del resumen.
  periodos.filter((p) => !p.cerrado && Math.abs(p.saldo) >= 0.005).forEach((p) => {
    if (!personasPorSaldo[p.persona]) personasPorSaldo[p.persona] = {};
    if (!(p.moneda in personasPorSaldo[p.persona])) {
      personasPorSaldo[p.persona][p.moneda] = periodos
        .filter((otro) => !otro.cerrado && otro.persona === p.persona && otro.moneda === p.moneda)
        .reduce((total, otro) => total + Number(otro.saldo || 0), 0);
    }
  });
  const personasConSaldo = Object.keys(personasPorSaldo).sort();
  // ago-20, ajuste tras probar en producción (pedido de Martin): las
  // personas sin saldo pendiente NO se muestran acá -- quedan disponibles
  // igual como opción al cargar un gasto nuevo (picker de "+ Gasto" en la
  // pestaña Gastos, o desde "Gestionar integrantes"), pero no ensucian la
  // pantalla principal con tarjetas vacías.
  const personasParaMostrar = personasConSaldo;
  // Te deben/Debés por separado, no neteados (2-sep-26, tras consultar con
  // Codex y Gemini): un neto único o una suma de |saldo| esconde que le
  // debés a uno mientras otro te debe a vos -- son dos acciones distintas.
  // Reemplaza a los 3 cuadrados viejos (Personas pendientes/Meses abiertos/
  // Más antiguo), que Martin no encontraba útiles -- "Meses abiertos"
  // contaba combinaciones persona×moneda×período, no meses reales, y podía
  // mostrar un número como 31 sin ningún significado accionable.
  const teDebenPorMoneda = {};
  const debesPorMoneda = {};
  Object.values(personasPorSaldo).forEach((porMoneda) => {
    Object.entries(porMoneda).forEach(([moneda, saldo]) => {
      if (saldo > 0) teDebenPorMoneda[moneda] = (teDebenPorMoneda[moneda] || 0) + saldo;
      else if (saldo < 0) debesPorMoneda[moneda] = (debesPorMoneda[moneda] || 0) + Math.abs(saldo);
    });
  });
  // Incluye los ya saldados (21-ago-26, confusión real de Martin: cargó
  // Visa y Mc, los pagos de Ramiro cancelaron Visa por FIFO y desapareció
  // de "Meses pendientes" sin dejar rastro visible ahí -- el saldo daba
  // bien pero "parecía que faltaba un gasto"). Un primer intento marcaba
  // el saldado con un badge, pero el badge también le caía a los PAGOS
  // (clasificar_movimientos_saldados marca cualquier pago como "saldado"
  // siempre, por diseño) y eso confundía más de lo que aclaraba -- pedido
  // explícito de Martin: nada de FIFO/saldado en esta vista, todo listado
  // sin distinción, en orden cronológico.
  const movimientosDePersona = personaVista
    ? [...movimientos, ...saldados]
        .filter((m) => m.pagado_por === personaVista || (m.participantes || []).includes(personaVista))
    : [];
  // Meses pendientes con ESTA persona (ago-5, reorganización: "Cerrar mes"
  // se muda acá desde "Resumen", que mezclaba info y acciones -- ver skill
  // ledger-recurrencias). A diferencia de la vieja "Deuda del mes"/"Deuda
  // por mes" de Resumen, acá van todos juntos (actual + viejos), ordenados
  // del más próximo al más viejo -- no hace falta separar en dos bloques
  // cuando ya está acotado a una sola persona.
  // 2-sep-26, bug real reportado por Martin: "cerramos agosto, saldo 0,
  // pero sigue ahí visible" -- este filtro antes solo excluía por `cerrado`
  // explícito, nunca por saldo. Un mes saldado a $0 (vía "Saldar mes") no se
  // marca `cerrado` solo -- esa es una acción aparte ("Mover a [mes
  // siguiente]", para trasladar un saldo DISTINTO de cero) -- pero tampoco
  // tiene sentido seguir mostrándolo como "pendiente" sin nada que hacer
  // ahí. Mismo umbral que el resto del archivo (0.005, medio centavo).
  const mesesPendientesDePersona = personaVista
    ? periodosAbiertos.filter((p) => p.persona === personaVista && Math.abs(p.saldo) >= 0.005).sort((a, b) => mesANumero(a.periodo) - mesANumero(b.periodo))
    : [];
  // "Deuda mensual" (ago-5, pedido de Martin: "protagonista el mensual
  // también", no solo el acumulado) -- el mes que coincide con hoy si está
  // pendiente, si no el más viejo pendiente (mesesPendientesDePersona ya
  // viene ordenado ascendente, así que el primero de cada moneda alcanza).
  const deudaMensualPorMoneda = {};
  for (const p of mesesPendientesDePersona) {
    if (!(p.moneda in deudaMensualPorMoneda) || p.periodo === mesActual()) {
      deudaMensualPorMoneda[p.moneda] = p;
    }
  }
  // El más viejo pendiente por moneda (distinto de `deudaMensualPorMoneda`
  // -- ese prefiere el mes actual si está pendiente; acá hace falta
  // SIEMPRE el más viejo, sea o no el mes en curso, porque es el mismo
  // criterio que ya usa `TransferenciaSugerida` para su monto default
  // -- `periodosAbiertos[0]`). Se usa para saber a qué fila de "Meses
  // pendientes" ponerle el botón "Saldar mes" prominente (ago-5, pedido de
  // Martin: "más énfasis al liquidar mes antes que cerrar mes").
  const masViejoPorMoneda = {};
  for (const p of mesesPendientesDePersona) {
    if (!(p.moneda in masViejoPorMoneda)) masViejoPorMoneda[p.moneda] = p;
  }
  // "Saldar mes" (ago-5, segundo ajuste el mismo día: el primer intento
  // hacía scroll a la tarjeta de arriba, pero Martin probó en el celular y
  // "no hacía nada" -- ver el bug real de layout más abajo, además de que
  // un scroll sin feedback claro es mala UX igual) -- ahora liquida DIRECTO
  // desde la fila, con confirmación inline. Necesita el mismo `t.de`/`t.a`
  // que ya usa `TransferenciaSugerida` para esa moneda -- se reusa la
  // transferencia que el backend ya calculó, en vez de reconstruir la
  // dirección a mano.
  const transferenciaPorMoneda = {};
  for (const [moneda, lista] of Object.entries(transferencias)) {
    const t = (lista || []).find((t) => t.de === personaVista || t.a === personaVista);
    if (t) transferenciaPorMoneda[moneda] = t;
  }
  // "Gastos con {persona}" fusionado adentro de cada fila de "Meses
  // pendientes" (ago-5, pedido de Martin: minimizar cada mes y ver sus
  // gastos al expandirlo, en vez de dos listas separadas agrupadas por mes
  // cada una por su cuenta). `agruparPorMes` ya agrupa por `periodo`
  // (mismo campo que usa `mesesPendientesDePersona`) -- se arma un mapa
  // clave->grupo para no recorrer la lista entera por cada fila.
  const gruposDeGastos = personaVista ? agruparPorMes(movimientosDePersona) : [];
  const gastosPorPeriodo = {};
  for (const grupo of gruposDeGastos) gastosPorPeriodo[grupo.clave] = grupo;
  const clavesConMesPendiente = new Set(mesesPendientesDePersona.map((p) => p.periodo));
  // Defensivo: un grupo de gastos sin fila correspondiente en "Meses
  // pendientes" (ej. ya cerrado, o histórico previo a jul-26) no debe
  // desaparecer en silencio -- se muestra aparte en vez de perderse.
  const gastosSinMesPendiente = gruposDeGastos.filter((g) => !clavesConMesPendiente.has(g.clave));

  return (
    <Card>
      <ConfirmDialog
        open={reabriendoMes !== null}
        title={reabriendoMes ? `¿Reabrir ${reabriendoMes.periodo}?` : ""}
        description="Vuelve a abrir el mes para poder corregir sus gastos. Si había un saldo trasladado al mes siguiente, se descarta y lo podés volver a cerrar después."
        confirmLabel="Reabrir"
        onCancel={() => setReabriendoMes(null)}
        onConfirm={reabrirMes}
      />
      <CardHeader>
        <CardTitle>Compartido</CardTitle>
        <CardDescription>Tu ledger privado: solo se comparte cada gasto con quienes participan.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {/* data !== null (no !loading) a propósito: cargar() vuelve a poner
            loading en true en cada acción (pagar, revertir, cerrar mes...),
            y con !loading todo este árbol se desmontaba y remontaba en cada
            una -- además del parpadeo, eso reiniciaba cada AnimatedNumber a
            su valor final sin animar (bug real: la animación de "Deuda
            mensual" nunca se veía tras pagar, que es su caso de uso real).
            Con data ya cargado una vez, un refresh de fondo actualiza los
            valores in-place sin desmontar nada. */}
        {loading && data === null && (
          <div className="space-y-4">
            <Skeleton className="h-20 w-full rounded-2xl" />
            {Array.from({ length: 2 }).map((_, i) => <Skeleton key={i} className="h-24 w-full rounded-2xl" />)}
          </div>
        )}
        {/* Hallazgo de auditoría (11-oct-26): este error oculta TODO el
            bloque de abajo (línea siguiente, `data !== null && !error`) --
            incluido el botón "Reintentar" de la sección de recurrencias
            (más abajo) que lo había disparado. Sin un botón acá, un
            reintento que también falla deja a la persona sin ninguna
            forma de reintentar más que salir de la pantalla y volver. */}
        {error && (
          <div className="flex items-center justify-between gap-3">
            <div ref={errorCargaRef} role="alert" tabIndex={-1} className="text-sm text-destructive outline-none rounded-md focus-visible:ring-[3px] focus-visible:ring-ring/50">{error}</div>
            <Button variant="outline" size="sm" onClick={() => cargar(true)}>Reintentar</Button>
          </div>
        )}

        {data !== null && !error && (
          <>
            {/* Personas sigue entrando al clickear un saldo en Resumen, no
                como pestaña independiente. Papelera queda visible: tras
                retirar el puente Splitwise ya no existe una sección "Más". */}
            <div className="grid grid-cols-4 gap-1.5 mb-1">
              {VISTAS_COMPARTIDO.map((v) => (
                <TabSeccion key={v.value} active={vista === v.value} icon={v.icon} label={v.label}
                            color={v.color} colorBg={v.colorBg} onClick={() => setVista(v.value)} />
              ))}
              <TabSeccion active={vista === "papelera"} icon={Trash2}
                          label={`Papelera${papelera.length > 0 ? ` (${papelera.length})` : ""}`}
                          color="var(--muted-foreground)" colorBg="var(--muted)" onClick={() => setVista("papelera")} />
            </div>

            {vista === "papelera" && (
              <div className="space-y-4 text-sm">
                <div><h2 className="text-xl font-semibold">Movimientos eliminados</h2><p className="text-muted-foreground">Un archivo de seguridad: restaurar recupera el movimiento y vuelve a incluirlo en los saldos.</p></div>
                {papelera.length === 0 && <EmptyState icon={Trash2} title="La papelera está vacía" description="Los gastos que borres quedan acá, recuperables con Restaurar." />}
                {papeleraPorPersona.map((grupo) => (
                  <details key={grupo.persona} open className="rounded-xl border border-border p-3">
                    <summary className="cursor-pointer font-semibold">
                      {grupo.persona === "Sin identificar" ? "Sin persona identificada" : `Papelera con ${nombreDe(grupo.persona)}`} ({grupo.items.length})
                    </summary>
                    <div className="mt-2 divide-y divide-border/60" aria-label={`Papelera con ${nombreDe(grupo.persona)}`}>
                    {grupo.items.map((g) => (
                  <div key={g.id} className="flex justify-between gap-2 py-2">
                    <div>
                      <div>{g.descripcion} · {fmtMonto(g.monto, g.moneda)}</div>
                      {/* ago-5, pedido de Martin: "sin fecha de borrado no
                          sabés si algo lleva ahí semanas" -- el dato ya
                          estaba en el ledger (`eliminado_en`, se escribe al
                          mandar a papelera), solo faltaba mostrarlo. */}
                      {g.eliminado_en && <div className="text-xs text-muted-foreground">Borrado el {g.eliminado_en}</div>}
                    </div>
                    <div className="flex gap-2">
                      {/* "Esta y las siguientes" (26-ago-26, pedido real de
                          Martin): borrar con alcance "futuras" manda TODA la
                          serie a la papelera de una -- restaurar de a una
                          era la única opción, tedioso con series largas
                          (ej. 19 cuotas). Espejo exacto del botón de borrar
                          de más abajo (mismo g.serie_id, misma etiqueta). */}
                      {g.serie_id && (
                        <Button size="sm" variant="outline" disabled={accionEnCurso === `restaurar-futuras-${g.id}`} onClick={async () => {
                          const idAccion = `restaurar-futuras-${g.id}`;
                          setAccionEnCurso(idAccion);
                          try {
                            await api.ledgerRestaurar(g.id, contraparteDeMov(g, personaActual), "futuras");
                            toast("Movimientos restaurados.");
                            cargar();
                          } catch (e) {
                            toast(`No se pudo restaurar: ${e.message}`, "error");
                          } finally { setAccionEnCurso((prev) => (prev === idAccion ? null : prev)); }
                        }}>
                          {accionEnCurso === `restaurar-futuras-${g.id}` && <Loader2 className="h-4 w-4 animate-spin" />} Esta y las siguientes
                        </Button>
                      )}
                      <Button size="sm" variant="outline" disabled={accionEnCurso === `restaurar-${g.id}`} onClick={async () => {
                        const idAccion = `restaurar-${g.id}`;
                        setAccionEnCurso(idAccion);
                        try {
                          await api.ledgerRestaurar(g.id, contraparteDeMov(g, personaActual));
                          toast("Movimiento restaurado.");
                          cargar();
                        } catch (e) {
                          toast(`No se pudo restaurar: ${e.message}`, "error");
                        } finally { setAccionEnCurso((prev) => (prev === idAccion ? null : prev)); }
                      }}>
                        {accionEnCurso === `restaurar-${g.id}` && <Loader2 className="h-4 w-4 animate-spin" />} Restaurar
                      </Button>
                    </div>
                  </div>
                    ))}
                    </div>
                  </details>
                ))}
              </div>
            )}

            {vista === "resumen" && (
              personaVista === null ? (
              <div className="space-y-4">
            <div>
              <h2 className="text-xl font-semibold">Qué queda por resolver</h2>
              <p className="text-sm text-muted-foreground">Saldos con cada persona, separados por moneda y período.</p>
            </div>

            {(Object.keys(teDebenPorMoneda).length > 0 || Object.keys(debesPorMoneda).length > 0) && (
              <div className="rounded-2xl border border-primary/20 bg-primary/5 p-4 space-y-1.5">
                {Object.keys(teDebenPorMoneda).length > 0 && (
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-sm text-muted-foreground">Te deben</span>
                    <span className="text-lg font-semibold text-success">
                      {Object.entries(teDebenPorMoneda).map(([moneda, total], i) => (
                        <span key={moneda}>{i > 0 && " · "}<AnimatedNumber value={total} format={(n) => fmtMonto(n, moneda)} /></span>
                      ))}
                    </span>
                  </div>
                )}
                {Object.keys(debesPorMoneda).length > 0 && (
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-sm text-muted-foreground">Debés</span>
                    <span className="text-lg font-semibold text-destructive">
                      {Object.entries(debesPorMoneda).map(([moneda, total], i) => (
                        <span key={moneda}>{i > 0 && " · "}<AnimatedNumber value={total} format={(n) => fmtMonto(n, moneda)} /></span>
                      ))}
                    </span>
                  </div>
                )}
              </div>
            )}

            <div className="space-y-3">
              {personasParaMostrar.map((persona) => {
                const saldosDePersona = personasPorSaldo[persona];
                return (
                <button key={persona} type="button" onClick={() => abrirPersona(persona)} className="w-full rounded-2xl border bg-card p-4 text-left transition-colors hover:bg-muted/40">
                  <div className="mb-3 flex items-center gap-3">
                    <Avatar name={nombreDe(persona)} />
                    <div className="min-w-0 flex-1"><div className="font-semibold">{nombreDe(persona)}</div><div className="text-xs text-muted-foreground">Ver períodos, gastos y registrar pagos</div></div>
                    <ArrowRight className="h-4 w-4 text-muted-foreground" />
                  </div>
                  <div className="divide-y divide-border/60">
                    {Object.entries(saldosDePersona).map(([moneda, saldo]) => {
                      // ago-20, bug real reportado por Martin: filtrar por
                      // "mismo signo que el saldo total" antes de buscar el
                      // mes actual descartaba meses reales de signo opuesto
                      // (persona con saldos mixtos mes a mes) -- terminaba
                      // mostrando otro mes cualquiera (ej. sep-26 en vez de
                      // ago-26). Cada mes tiene una sola fila por persona+
                      // moneda, no hace falta filtrar por signo para encontrarla.
                      const delPersona = periodosAbiertos.filter((p) => p.persona === persona && p.moneda === moneda).sort((a, b) => mesANumero(a.periodo) - mesANumero(b.periodo));
                      const mensual = delPersona.find((p) => p.periodo === mesActual()) || delPersona[0] || null;
                      // Color/etiqueta del mes según SU PROPIO signo, no el
                      // del total -- pueden apuntar en direcciones opuestas
                      // (ago-20, mismo bug real: el total decía "te debe" en
                      // verde mientras ese mes puntual en realidad se lo debías vos).
                      const signoMensual = mensual ? Math.sign(mensual.saldo) : Math.sign(saldo);
                      const colorMensual = signoMensual > 0 ? "text-success" : signoMensual < 0 ? "text-destructive" : "text-muted-foreground";
                      const colorTotal = saldo > 0 ? "text-success" : saldo < 0 ? "text-destructive" : "text-muted-foreground";
                      return <div key={moneda} className="flex items-end justify-between gap-3 py-2 first:pt-0 last:pb-0">
                        <div><div className="text-xs text-muted-foreground">{signoMensual > 0 ? `${nombreDe(persona)} te debe` : signoMensual < 0 ? `Le debés a ${nombreDe(persona)}` : `Meses por resolver con ${nombreDe(persona)}`} · {moneda}</div>{mensual && <div className="eyebrow mt-2">Deuda mensual</div>}<div className={`mt-1 text-xl font-bold tabular-nums leading-none ${colorMensual}`}>{fmtMonto(Math.abs(mensual?.saldo ?? saldo), moneda)}</div>{mensual && <div className="mt-1 text-[0.68rem] text-muted-foreground">Pendiente de {mensual.periodo}</div>}</div>
                        {mensual && <div className="text-right"><div className="eyebrow">Total</div><div className={`text-sm font-semibold tabular-nums opacity-80 ${colorTotal}`}>{fmtMonto(Math.abs(saldo), moneda)}</div></div>}
                      </div>;
                    })}
                  </div>
                </button>
                );
              })}
            </div>
            {personasParaMostrar.length === 0 && (
              <EmptyState icon={Scale} title="Todo saldado" description="No tenés saldos pendientes con nadie." />
            )}

            <details className="rounded-xl border border-border p-3" onToggle={(e) => { if (e.currentTarget.open && integrantes === null) cargarIntegrantes(); }}>
              <summary className="cursor-pointer eyebrow">Gestionar integrantes</summary>
              <div className="space-y-2 pt-3">
              {loadingIntegrantes && <div className="text-xs text-muted-foreground">Cargando integrantes...</div>}
              <div className="flex flex-wrap gap-2">
                {(integrantes || []).filter((i) => i.estado === "activo").map((i) => {
                  const firstName = i.first_name || i.nombre;
                  const tieneSaldo = Boolean(personasPorSaldo[i.user_id]);
                  const esPropio = i.user_id === personaActual;
                  // Asignar mail (26-ago-26, pedido real de Martin): solo
                  // admin, solo tiene sentido para un integrante placeholder
                  // (i.claimed === false) -- una vez que esa persona hizo
                  // login real, su fila ya no se reserva por mail.
                  const puedeAsignarMail = auth?.isAdmin && !esPropio && i.claimed === false;
                  {/* aria-label, no solo title (hallazgo real): title no es
                      confiable en lectores de pantalla ni existe en touch --
                      el resto de los botones de borrar del archivo ya usan
                      aria-label, este era la excepción. */}
                  return <span key={i.user_id || i.nombre} className="inline-flex items-center gap-1 rounded-full bg-muted px-2 py-1 text-xs">
                    {firstName}
                    {puedeAsignarMail && (
                      <button
                        aria-label={i.expected_email ? `Cambiar el mail de ${firstName}` : `Asignar un mail a ${firstName}`}
                        title={i.expected_email ? `Mail asignado: ${i.expected_email}` : "Asignar mail (para cuando tenga su propio login)"}
                        // p-1 -m-1 (hallazgo real, mobile/PWA): antes 12x12px
                        // (solo el ícono, sin padding) -- crece el área táctil
                        // invisible sin agrandar la pastilla. Menos que en
                        // Movimientos (p-1.5) a propósito: acá el botón de
                        // Archivar (destructivo) está pegado al lado, gap-1
                        // (4px) entre los dos -- un hit-slop más grande
                        // solaparía y facilitaría tocar Archivar por error.
                        className={`p-1 -m-1 ${i.expected_email ? "text-primary" : "text-muted-foreground hover:text-primary"}`}
                        onClick={() => { setEditandoEmailDe(i.user_id); setEmailIntegranteInput(i.expected_email || ""); setConexionAConfirmar(null); }}
                      >
                        <Mail className="h-3 w-3" />
                      </button>
                    )}
                    {!esPropio && (
                      <button
                        disabled={tieneSaldo || accionEnCurso === `archivar-${i.user_id || i.nombre}`}
                        aria-label={tieneSaldo ? `Primero saldá lo pendiente con ${firstName}` : `Archivar a ${firstName}`}
                        title={tieneSaldo ? "Primero saldá lo pendiente" : `Archivar a ${firstName}`}
                        className="p-1 -m-1 text-muted-foreground enabled:hover:text-destructive disabled:cursor-not-allowed disabled:opacity-35"
                        onClick={async () => {
                          const idAccion = `archivar-${i.user_id || i.nombre}`;
                          setAccionEnCurso(idAccion);
                          try {
                            await api.ledgerArchivarIntegrante(i.user_id, i.user_id);
                            cargarIntegrantes();
                          } catch (e) {
                            toast(e.message, "error");
                          } finally {
                            setAccionEnCurso((prev) => (prev === idAccion ? null : prev));
                          }
                        }}
                      >
                        {accionEnCurso === `archivar-${i.user_id || i.nombre}` ? <Loader2 className="h-3 w-3 animate-spin" /> : "×"}
                      </button>
                    )}
                  </span>;
                })}
              </div>
              {editandoEmailDe && (
                <div className="space-y-2 rounded-xl border border-border p-2.5">
                  <div className="text-xs text-muted-foreground">Mail de {nombreDe(editandoEmailDe)}. La otra persona siempre debe aceptar la conexión.</div>
                  <Input type="email" placeholder="mail@ejemplo.com" value={emailIntegranteInput} onChange={(e) => { setEmailIntegranteInput(e.target.value); setConexionAConfirmar(null); }} />
                  <div className="flex gap-2">
                    <Button size="sm" disabled={accionEnCurso === `mail-${editandoEmailDe}`} onClick={async () => {
                      const idAccion = `mail-${editandoEmailDe}`;
                      setAccionEnCurso(idAccion);
                      try {
                        const respuesta = await api.ledgerAsignarEmailIntegrante(editandoEmailDe, emailIntegranteInput.trim(), editandoEmailDe);
                        if (respuesta.confirmation_required) {
                          setConexionAConfirmar(respuesta);
                        } else {
                          toast(respuesta.request_pending ? `Solicitud enviada a ${respuesta.real_name}.` : `Mail actualizado para ${nombreDe(editandoEmailDe)}.`);
                          setEditandoEmailDe(null);
                          setConexionAConfirmar(null);
                          setIntegrantes(null);
                          cargarIntegrantes();
                        }
                      } catch (e) {
                        toast(e.message, "error");
                      } finally {
                        setAccionEnCurso((prev) => (prev === idAccion ? null : prev));
                      }
                    }}>
                      {accionEnCurso === `mail-${editandoEmailDe}` && <Loader2 className="h-4 w-4 animate-spin" />} Guardar
                    </Button>
                    <Button size="sm" variant="outline" onClick={() => { setEditandoEmailDe(null); setConexionAConfirmar(null); }}>Cancelar</Button>
                  </div>
                  {conexionAConfirmar && (
                    <div className="space-y-2 rounded-lg border border-primary/30 bg-primary/5 p-3 text-sm">
                      <p>Ese mail ya pertenece a <strong>{conexionAConfirmar.real_name}</strong>. ¿Querés pedirle conectar con {nombreDe(editandoEmailDe)}?</p>
                      <div className="flex gap-2">
                        <Button size="sm" disabled={accionEnCurso === `conectar-${editandoEmailDe}`} onClick={async () => {
                          const idAccion = `conectar-${editandoEmailDe}`;
                          setAccionEnCurso(idAccion);
                          try {
                            const respuesta = await api.ledgerAsignarEmailIntegrante(editandoEmailDe, emailIntegranteInput.trim(), editandoEmailDe, true);
                            toast(`Solicitud enviada a ${respuesta.real_name}.`);
                            setEditandoEmailDe(null);
                            setConexionAConfirmar(null);
                          } catch (e) {
                            toast(e.message, "error");
                          } finally {
                            setAccionEnCurso((prev) => (prev === idAccion ? null : prev));
                          }
                        }}>Sí, enviar solicitud</Button>
                        <Button size="sm" variant="outline" onClick={() => setConexionAConfirmar(null)}>No</Button>
                      </div>
                    </div>
                  )}
                </div>
              )}
              {(integrantes || []).filter((i) => i.estado === "archivado").map((i) => (
                <div key={i.user_id || i.nombre} className="text-xs text-muted-foreground">
                  Archivado: {i.first_name || i.nombre}{" "}
                  <button
                    className="underline disabled:cursor-not-allowed disabled:opacity-50"
                    disabled={accionEnCurso === `reactivar-${i.user_id || i.nombre}`}
                    onClick={async () => {
                      const idAccion = `reactivar-${i.user_id || i.nombre}`;
                      setAccionEnCurso(idAccion);
                      try {
                        await api.ledgerReactivarIntegrante(i.user_id, i.user_id);
                        cargarIntegrantes();
                      } catch (e) {
                        toast(e.message, "error");
                      } finally {
                        setAccionEnCurso((prev) => (prev === idAccion ? null : prev));
                      }
                    }}
                  >
                    {accionEnCurso === `reactivar-${i.user_id || i.nombre}` ? "..." : "Reactivar"}
                  </button>
                </div>
              ))}
              {/* Alta real (ago-20, Tanda C): POST /api/ledger/integrantes ya
                  no es un 501 -- crea la persona (placeholder, sin login
                  todavía) + un grupo bilateral nuevo. `expected_email`
                  opcional: si esa persona hace login real después con ese
                  mail, recibe una solicitud y decide si quiere heredar el
                  historial del placeholder (ver fincheck.activate_user). */}
              {formIntegranteAbierto ? (
                <FormAgregarIntegrante
                  onCancelar={() => setFormIntegranteAbierto(false)}
                  onCreado={() => { setFormIntegranteAbierto(false); cargar(); setIntegrantes(null); }}
                />
              ) : (
                <Button size="sm" variant="outline" onClick={() => setFormIntegranteAbierto(true)}>+ Agregar persona</Button>
              )}
              </div>
            </details>
            {periodosCerrados.length > 0 && (
              <details className="rounded-xl border border-border p-3 text-sm">
                <summary className="cursor-pointer eyebrow">Meses saldados ({periodosCerrados.length})</summary>
                <div className="mt-2 space-y-1 text-muted-foreground">
                  {periodosCerrados.map((p) => <div key={`${p.periodo}-${p.persona}-${p.moneda}`}>{p.periodo} · {nombreDe(p.persona)} · {p.moneda}</div>)}
                </div>
              </details>
            )}
              </div>
              ) : (
                // Pantalla completa (ago-5, pedido de Martin: "que se abra en
                // una pantalla completa sin el menú de arriba") -- un overlay
                // `fixed inset-0` tapa el header de Fincheck y el toggle Mis
                // Finanzas/Compartido, que viven en `App.jsx` (un componente
                // padre, no se tocan) sin necesidad de levantar `personaVista`
                // hasta ahí. Scroll propio (`overflow-y-auto`), mismo ancho
                // máximo que ya usa `<main>` para que el contenido no salte
                // de tamaño al entrar/salir.
                <div className="fixed inset-0 z-50 bg-background overflow-y-auto">
                <div className="max-w-4xl mx-auto p-4 space-y-3">
                  <div className="flex items-center justify-between gap-2">
                    <Button variant="ghost" size="sm" onClick={() => { setPersonaVista(null); setActividad(null); setErrorActividad(false); setConfirmandoCierre(null); setConfirmandoSaldarMes(null); }} aria-label="Volver a Resumen">
                      <ChevronLeft className="h-4 w-4" /> Resumen
                    </Button>
                    {/* Cargar directo desde el perfil (ago-20, pedido de
                        Martin: "lo mejor es entrar al perfil de cada persona
                        y cargar directo un gasto ahí, no un botón de carga
                        general") -- integrantes ya resueltos en el momento
                        (personaActual + personaVista), sin ida y vuelta al
                        backend para armar el picker. */}
                    {!formAbierto && <Button size="sm" aria-label={`+ Gasto con ${personaVistaNombre}`} onClick={() => { setEditando(null); setFormAbierto(true); }}>+ Gasto con {personaVistaNombre}</Button>}
                  </div>
                  {formAbierto && (
                    <div ref={formRef}>
                    <GastoLedgerForm key={editando?.id || "nuevo"} categorias={categorias} inicial={editando} alcanceInicial={alcanceEdicion}
                                      integrantes={[{ user_id: personaActual, full_name: nombreDe(personaActual) }, { user_id: personaVista, full_name: personaVistaNombre }]} actorPersona={personaActual}
                                      onGuardado={() => { setFormAbierto(false); setEditando(null); setAlcanceEdicion("solo"); cargar(); }}
                                      onCancelar={() => { setFormAbierto(false); setEditando(null); setAlcanceEdicion("solo"); }} />
                    </div>
                  )}
                  <div className="rounded-xl border border-border p-3">
                    <div className="flex items-center gap-2 font-semibold mb-2"><Avatar name={personaVistaNombre} />{personaVistaNombre}</div>
                    <div className="divide-y divide-border/60">
                      {/* Cada bloque de moneda con SU PROPIO "Ingresar pago"
                          debajo (ago-5, pedido de Martin: antes eran dos
                          loops separados -- todos los saldos primero, todos
                          los botones después -- así que con dos monedas
                          quedaban dos filas "Martin le paga a Bea" seguidas,
                          sin poder saber cuál era ARS y cuál USD sin cruzar
                          datos mentalmente). Un solo loop por moneda: saldo
                          mensual/anual, inmediatamente su transferencia. */}
                      {Object.entries(personasPorSaldo[personaVista] || {}).map(([moneda, v]) => {
                        // "Deuda mensual" protagonista (ago-5, pedido de
                        // Martin) al lado de "Deuda anual" (el acumulado que
                        // antes se mostraba solo) -- mismo signo/color que ya
                        // usaba el total, para no introducir una convención
                        // nueva de colores.
                        const mensual = deudaMensualPorMoneda[moneda];
                        // ago-20, bug real reportado por Martin: esta
                        // tarjeta decía "Daniela te debe" en verde arriba
                        // (color/etiqueta del TOTAL) mientras el número de
                        // "Deuda mensual" de al lado era el saldo de ESE mes
                        // puntual -- con saldos mixtos mes a mes (algunos
                        // meses a favor, otros en contra) podían apuntar en
                        // direcciones opuestas y contradecirse. Cada número
                        // usa su propio signo: mensual el de `mensual.saldo`,
                        // anual el de `v`.
                        const signoMensual = mensual ? Math.sign(mensual.saldo) : Math.sign(v);
                        const colorMensual = signoMensual >= 0 ? "text-success" : "text-destructive";
                        const colorAnual = v > 0 ? "text-success" : "text-destructive";
                        // Períodos abiertos con ESTA persona, en la misma
                        // dirección que el saldo (`v` > 0 -> te debe, saldo
                        // positivo desde tu punto de vista; al revés,
                        // negativo) -- `data.periodos` siempre viene desde tu
                        // perspectiva, sea cual sea el signo.
                        const signo = Math.sign(v);
                        const periodosAbiertosDePar = periodos
                          .filter((p) => p.persona === personaVista && p.moneda === moneda && !p.cerrado
                                         && Math.sign(p.saldo) === signo && Math.abs(p.saldo) >= 0.005)
                          .sort((a, b) => mesANumero(a.periodo) - mesANumero(b.periodo));
                        const transferenciasDeMoneda = (transferencias[moneda] || [])
                          .filter((t) => t.de === personaVista || t.a === personaVista);
                        return (
                          <div key={moneda} className="py-2 space-y-1.5">
                            <div className="text-xs font-medium text-muted-foreground">{signoMensual >= 0 ? `${personaVistaNombre} te debe` : `Le debés a ${personaVistaNombre}`} ({moneda})</div>
                            <div className="flex items-end justify-between gap-3">
                              <div>
                                <div className="eyebrow">Deuda mensual</div>
                                <div className={`text-2xl font-bold tabular-nums leading-none ${colorMensual}`}>
                                  <AnimatedNumber value={mensual ? Math.abs(mensual.saldo) : 0} format={(n) => fmtMonto(n, moneda)} />
                                </div>
                                {mensual && <div className="text-[0.68rem] text-muted-foreground mt-0.5">{mensual.periodo}</div>}
                              </div>
                              <div className="text-right">
                                <div className="eyebrow">Deuda anual</div>
                                <div className={`text-base font-semibold tabular-nums opacity-80 ${colorAnual}`}><AnimatedNumber value={Math.abs(v)} format={(n) => fmtMonto(n, moneda)} /></div>
                              </div>
                            </div>
                            {transferenciasDeMoneda.map((t, i) => (
                              <TransferenciaSugerida key={i} t={t} moneda={moneda} persona={personaVista} onLiquidado={cargar}
                                                      periodosAbiertos={periodosAbiertosDePar} nombreDe={nombreDe} />
                            ))}
                          </div>
                        );
                      })}
                    </div>
                  </div>

                  {/* Actividad reciente (ago-5, pedido de Martin: "buscaría
                      una posición más cómoda" -- estaba debajo de "Meses
                      pendientes", una lista que puede ser larga) subida acá
                      arriba, justo debajo de la tarjeta de saldo/Liquidar,
                      para llegar a deshacer algo sin scrollear. */}
                  <details className="rounded-xl border border-border p-3 text-sm"
                    onToggle={(e) => { if (e.currentTarget.open && actividad === null) cargarActividad(personaVista); }}>
                    <summary className="cursor-pointer eyebrow">Actividad reciente</summary>
                    <div className="mt-2 space-y-2">
                      {loadingActividad && (
                        <div className="space-y-2">
                          {Array.from({ length: 2 }).map((_, i) => (
                            <div key={i} className="space-y-1 border-t border-border/60 pt-2 first:border-t-0 first:pt-0">
                              <Skeleton className="h-3.5 w-2/3" />
                              <Skeleton className="h-3 w-1/3" />
                            </div>
                          ))}
                        </div>
                      )}
                      {errorActividad && !loadingActividad && (
                        <div role="alert" className="flex items-center justify-between gap-2 text-xs text-destructive">
                          <span>No se pudo cargar la actividad.</span>
                          <Button size="sm" variant="outline" onClick={() => cargarActividad(personaVista)}>Reintentar</Button>
                        </div>
                      )}
                      {actividad && actividad.length === 0 && (
                        <div className="text-xs text-muted-foreground">Sin actividad reciente con {personaVistaNombre}.</div>
                      )}
                      {(actividad || []).map((item, i) => (
                        <div key={i} className="flex items-center justify-between gap-2 border-t border-border/60 pt-2 first:border-t-0 first:pt-0">
                          <div className="min-w-0">
                            <div className="whitespace-normal break-words">{item.descripcion}</div>
                            <div className="text-xs text-muted-foreground">
                              {item.timestamp}{item.monto != null ? ` · ${fmtMonto(item.monto, item.moneda)}` : ""}
                            </div>
                          </div>
                          {item.revertible && (
                            <Button size="sm" variant="outline" className="shrink-0" onClick={() => revertirActividad(item, personaVista)}>↩️ Deshacer</Button>
                          )}
                        </div>
                      ))}
                    </div>
                  </details>

                  {mesesPendientesDePersona.length > 0 && (
                    <div className="rounded-xl border border-border p-3">
                      <div className="mb-2 flex items-center gap-1.5 text-sm font-semibold">
                        <CalendarClock className="h-4 w-4" style={{ color: "var(--seccion-recurrencias)" }} />
                        Meses pendientes con {personaVistaNombre}
                      </div>
                      <div className="space-y-2">
                        {mesesPendientesDePersona.map((p, idx) => {
                          const clave = `${p.periodo}-${p.moneda}`;
                          const puedeCerrar = mesANumero(p.periodo) <= mesANumero(mesActual());
                          // Sin selección explícita, el primero de la lista
                          // (el más próximo) arranca expandido -- el resto,
                          // colapsado (ago-5, pedido de Martin: "minimizaría
                          // todos los meses").
                          const abierto = mesAbierto === null ? idx === 0 : mesAbierto === clave;
                          const esElMasViejo = masViejoPorMoneda[p.moneda] === p;
                          const grupo = gastosPorPeriodo[p.periodo];
                          const mesSiguiente = sumarMes(p.periodo, 1);
                          // Desglose pedido por Martin (21-ago-26, tras la
                          // confusión del FIFO/saldado): en vez de esconder
                          // nada, mostrar los 3 números arriba -- deuda del
                          // mes, pagos recibidos, y lo que queda pendiente
                          // (este último ya es `p.saldo`, calculado por el
                          // backend). `grupo.totales` ya excluye pagos y
                          // saldo_inicial (agruparPorMes, ledgerHelpers.js).
                          const totalGastosMes = grupo?.totales?.[p.moneda] || 0;
                          const totalPagosMes = grupo
                            ? grupo.items.filter((i) => i.es_pago).reduce((acc, i) => acc + (i.monto || 0), 0)
                            : 0;
                          // Orden cronológico simple, sin agrupar por FIFO ni
                          // esconder nada -- lo más reciente arriba, mismo
                          // criterio que "Actividad reciente". Empate de
                          // fecha (misma occurred_on) se resuelve por el
                          // timestamp real de creación.
                          const itemsOrdenados = grupo
                            ? [...grupo.items].sort((a, b) =>
                                (b.fecha_serial - a.fecha_serial) || (new Date(b.creado_en || 0) - new Date(a.creado_en || 0)))
                            : [];
                          return (
                            <div key={clave} className="rounded-xl border border-border overflow-hidden">
                              <div className="py-2 px-2.5">
                                <div className="flex items-center justify-between gap-2">
                                  {/* Fila clickeable para expandir -- un <div>
                                      con role="button", no un <button> real,
                                      para no anidar botones (las acciones
                                      viven en su propia fila, debajo). */}
                                  <div role="button" tabIndex={0}
                                       aria-expanded={abierto}
                                       onClick={() => setMesAbierto(abierto ? "__cerrado__" : clave)}
                                       onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setMesAbierto(abierto ? "__cerrado__" : clave); } }}
                                       className="flex items-center gap-2 min-w-0 flex-1 cursor-pointer">
                                    <span className={`text-xs text-muted-foreground shrink-0 transition-transform ${abierto ? "rotate-90" : ""}`}>▶</span>
                                    <div className="min-w-0">
                                      <div className="font-medium text-sm">{p.periodo} · {p.moneda}</div>
                                      <div className="text-xs text-muted-foreground whitespace-normal">
                                        {/* "Le debés a {persona}" en vez del
                                            genérico "Saldo a su favor" (ago-5,
                                            pedido de Martin: no decía de
                                            quién era el favor) -- mismo texto
                                            que ya usa la tarjeta de arriba
                                            para el mismo signo. */}
                                        {p.saldo >= 0 ? `${personaVistaNombre} te debe` : `Le debés a ${personaVistaNombre}`}
                                      </div>
                                      {grupo && (
                                        <div className="text-xs text-muted-foreground whitespace-normal">
                                          {/* "Gastos"/"Pagos" del período, no "Deuda
                                              mensual" -- esa frase ya la usa la
                                              tarjeta de arriba para el neto de
                                              TODOS los meses, reusarla acá para el
                                              bruto de ESTE mes hubiera confundido
                                              dos números distintos con el mismo
                                              nombre. */}
                                          Gastos {fmtMonto(totalGastosMes, p.moneda)} · Pagos {fmtMonto(totalPagosMes, p.moneda)}
                                        </div>
                                      )}
                                    </div>
                                  </div>
                                  <span className={`text-sm font-medium shrink-0 ${p.saldo < 0 ? "text-destructive" : "text-success"}`}>{fmtMonto(Math.abs(p.saldo), p.moneda)}</span>
                                </div>
                                {/* Acciones en su propia fila, con flex-wrap de
                                    respaldo (ago-5, fix de un bug real: en un
                                    celular angosto, meter el monto + 2 botones
                                    en la misma fila que el nombre del mes lo
                                    desbordaba -- "ago-26 · ARS" se partía en 3
                                    líneas y el botón Liquidar quedaba corrido
                                    de donde se veía, por eso "no hacía nada"
                                    al tocarlo: el toque caía en otra cosa). */}
                                <div className="flex items-center gap-1.5 flex-wrap mt-2">
                                  {/* "Saldar mes" prominente SOLO en el mes más
                                      viejo (ago-5, pedido de Martin: "más
                                      énfasis al liquidar mes antes que mover
                                      mes" -- antes quedaba abajo de todo).
                                      Liquida DIRECTO acá, con confirmación
                                      inline -- el primer intento hacía scroll
                                      a la tarjeta de arriba, pero sin feedback
                                      claro Martin lo vivió como "no hace
                                      nada". Reusa `transferenciaPorMoneda`
                                      (mismo `t.de`/`t.a` que ya calculó el
                                      backend) para no reconstruir la
                                      dirección del pago a mano. Para un mes
                                      que no es el más viejo, un botón acá
                                      sería engañoso: el reparto es FIFO,
                                      pagar ese mes puntual primero salda los
                                      anteriores. */}
                                  {esElMasViejo && confirmandoSaldarMes !== clave && (
                                    <Button size="sm" variant="destructive-solid" onClick={() => setConfirmandoSaldarMes(clave)} disabled={accionEnCurso === `saldar-${clave}`}>
                                      {accionEnCurso === `saldar-${clave}` ? <Loader2 className="h-4 w-4 animate-spin" /> : <CreditCard className="h-4 w-4" />}Saldar mes
                                    </Button>
                                  )}
                                  {puedeCerrar ? (
                                    confirmandoCierre !== clave && (
                                      <Button size="sm" variant="ghost" onClick={() => setConfirmandoCierre(clave)} disabled={accionEnCurso === `mover-${clave}`}>
                                        {accionEnCurso === `mover-${clave}` ? <Loader2 className="h-4 w-4 animate-spin" /> : <Undo2 className="h-4 w-4" />}Mover a {mesSiguiente}
                                      </Button>
                                    )
                                  ) : (
                                    <span className="text-xs text-muted-foreground">Todavía no</span>
                                  )}
                                </div>
                              </div>
                              <ConfirmDialog
                                open={confirmandoSaldarMes === clave}
                                title="¿Registrar el pago?"
                                description={`Registra que ${p.saldo >= 0 ? `${personaVistaNombre} te pagó` : `le pagaste a ${personaVistaNombre}`} ${fmtMonto(Math.abs(p.saldo), p.moneda)}.`}
                                danger
                                onCancel={() => setConfirmandoSaldarMes(null)}
                                onConfirm={async () => {
                                  setConfirmandoSaldarMes(null);
                                  const t = p.saldo >= 0 ? { de: personaVista, a: personaActual } : { de: personaActual, a: personaVista };
                                  const idAccion = `saldar-${clave}`;
                                  setAccionEnCurso(idAccion);
                                  try {
                                    await api.ledgerLiquidar({ de: t.de, a: t.a, monto: Math.abs(p.saldo), moneda: p.moneda, fecha: new Date().toLocaleDateString("en-CA") }, p.persona);
                                    toast(`Pago registrado: ${nombreDe(t.de)} → ${nombreDe(t.a)} ${fmtMonto(Math.abs(p.saldo), p.moneda)}`);
                                    cargar();
                                  } catch (e) {
                                    toast(`No se pudo registrar el pago: ${e.message}`, "error");
                                  } finally {
                                    setAccionEnCurso((prev) => (prev === idAccion ? null : prev));
                                  }
                                }}
                              />
                              {/* Aviso previo (ago-5, pedido de Martin: "recién
                                  lo apreté y se trasladó de una" -- antes
                                  ejecutaba en un solo click, sin decir a dónde
                                  iba la plata). Mismo espíritu que el paso de
                                  confirmar de Saldar mes, pero mostrando el
                                  destino real en vez de un "¿Confirmar?" solo. */}
                              <ConfirmDialog
                                open={confirmandoCierre === clave}
                                title={`¿Mover a ${mesSiguiente}?`}
                                description={`Traslada ${fmtMonto(Math.abs(p.saldo), p.moneda)} a ${mesSiguiente} -- no registra ningún pago.`}
                                danger
                                onCancel={() => setConfirmandoCierre(null)}
                                onConfirm={async () => {
                                  setConfirmandoCierre(null);
                                  const idAccion = `mover-${clave}`;
                                  setAccionEnCurso(idAccion);
                                  try {
                                    const r = await api.ledgerCerrarMes({ periodo: p.periodo, persona: p.persona, moneda: p.moneda }, p.persona);
                                    toast(r.saldo_a_favor ? `Mes cerrado. Saldo a favor trasladado: ${fmtMonto(r.saldo_a_favor, p.moneda)}` : "Mes cerrado.");
                                    cargar();
                                  } catch (e) {
                                    toast(`No se pudo cerrar: ${e.message}`, "error");
                                  } finally {
                                    setAccionEnCurso((prev) => (prev === idAccion ? null : prev));
                                  }
                                }}
                              />
                              {/* Gastos del mes, fusionados adentro (ago-5,
                                  pedido de Martin: "para ver los gastos
                                  dentro de agosto lo aprieto y se ven" -- ya
                                  no es una lista separada más abajo). */}
                              {abierto && (
                                <div className="border-t border-border bg-muted/30 px-2.5 py-2">
                                  {!grupo && <div className="text-xs text-muted-foreground py-1">Sin gastos individuales para este mes.</div>}
                                  {grupo && (
                                    <div className="divide-y divide-border/60">
                                      {itemsOrdenados.map((g) => (
                                        <div key={g.id} className={`py-2 text-sm ${g.es_pago ? "-mx-2.5 px-2.5 bg-success/10" : ""}`}>
                                          <div className="min-w-0">
                                            <div className="whitespace-normal break-words">{g.descripcion}</div>
                                            <div className="text-xs text-muted-foreground">
                                              {g.fecha}{g.categoria ? ` · ${g.categoria}` : ""} · {g.es_pago ? "🔄 liquidación" : `pagó ${nombreDe(g.pagado_por)}`}
                                            </div>
                                          </div>
                                          <div className="mt-1 flex flex-wrap items-center justify-end gap-2">
                                            {g.es_pago
                                              ? <span className="font-medium text-success">− {fmtMonto(g.monto, g.moneda)}</span>
                                              : <MontoGasto g={g} personaActual={personaActual} nombreDe={nombreDe} />}
                                            {!g.es_pago && !esProtegido(g) && !mesCerrado(g) && (
                                              <Button size="sm" variant="ghost" onClick={() => { setEditando(g); setAlcanceEdicion("solo"); setFormAbierto(true); }}>Editar</Button>
                                            )}
                                            {mesCerrado(g) ? botonReabrir(g) : esProtegido(g) ? null : borrando === g.id ? (
                                              <div className="flex gap-1">
                                                <Button size="sm" variant="ghost" onClick={() => setBorrando(null)}>Cancelar</Button>
                                                <Button size="sm" variant="destructive" onClick={() => eliminar(g.id, "solo", contraparteDeMov(g, personaActual))}>Solo esta</Button>
                                                {g.serie_id && <Button size="sm" variant="destructive" onClick={() => eliminar(g.id, "futuras", contraparteDeMov(g, personaActual))}>Esta y las siguientes</Button>}
                                              </div>
                                            ) : (
                                              <Button size="sm" variant="ghost" className="h-10 w-10 p-0" onClick={() => setBorrando(g.id)} aria-label={`Borrar ${g.descripcion}`}>
                                                <X className="h-4 w-4" />
                                              </Button>
                                            )}
                                          </div>
                                        </div>
                                      ))}
                                    </div>
                                  )}
                                </div>
                              )}
                            </div>
                          );
                        })}
                      </div>
                      <div className="text-xs text-muted-foreground mt-2 pt-2 border-t border-border">
                        <b>Mover</b> traslada lo pendiente al mes siguiente sin registrar ningún pago -- no reemplaza a <b>Saldar mes</b>.
                      </div>
                    </div>
                  )}

                  {(gastosSinMesPendiente.length > 0 || mesesPendientesDePersona.length === 0) && (
                    <div className="text-sm">
                      <div className="font-semibold mb-2">
                        {mesesPendientesDePersona.length === 0 ? `Gastos con ${personaVistaNombre}` : `Otros gastos con ${personaVistaNombre}`}
                      </div>
                      {movimientosDePersona.length === 0 && (
                        <EmptyState icon={Receipt} title={`Sin gastos pendientes con ${personaVistaNombre}`} description="Cuando haya un movimiento abierto entre ustedes, va a aparecer acá." />
                      )}
                      {(mesesPendientesDePersona.length === 0 ? gruposDeGastos : gastosSinMesPendiente).length > 0 && (
                        <div className="space-y-4">
                          {(mesesPendientesDePersona.length === 0 ? gruposDeGastos : gastosSinMesPendiente).map((grupo, idx) => {
                            const grupoAbierto = grupoGastoAbierto === null ? idx === 0 : grupoGastoAbierto === grupo.clave;
                            const alternarGrupo = () => setGrupoGastoAbierto(grupoAbierto ? "__cerrado__" : grupo.clave);
                            return (
                            <div key={grupo.clave}>
                              <div role="button" tabIndex={0} aria-expanded={grupoAbierto}
                                   onClick={alternarGrupo}
                                   onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); alternarGrupo(); } }}
                                   className="flex items-center justify-between gap-2 mb-1 pb-1 border-b border-border cursor-pointer">
                                <span className="flex items-center gap-1.5 eyebrow">
                                  <span className={`text-xs transition-transform ${grupoAbierto ? "rotate-90" : ""}`}>▶</span>
                                  {grupo.titulo}
                                </span>
                                <span className="text-xs text-muted-foreground">
                                  {Object.entries(grupo.totales).map(([moneda, total]) => fmtMonto(total, moneda)).join(" · ")}
                                </span>
                              </div>
                              {grupoAbierto && (
                              <div className="divide-y divide-border/60">
                                {grupo.items.map((g) => (
                                  <div key={g.id} className="py-2">
                                    <div className="min-w-0">
                                      <div className="whitespace-normal break-words">{g.descripcion}</div>
                                      <div className="text-xs text-muted-foreground">
                                        {g.fecha}{g.categoria ? ` · ${g.categoria}` : ""} · {g.es_pago ? "🔄 liquidación" : `pagó ${nombreDe(g.pagado_por)}`}
                                      </div>
                                    </div>
                                    <div className="mt-1 flex flex-wrap items-center justify-end gap-1">
                                      <MontoGasto g={g} personaActual={personaActual} nombreDe={nombreDe} />
                                      {!g.es_pago && !esProtegido(g) && !mesCerrado(g) && (
                                        <Button size="sm" variant="ghost" onClick={() => { setEditando(g); setAlcanceEdicion("solo"); setFormAbierto(true); }}>Editar</Button>
                                      )}
                                      {mesCerrado(g) ? botonReabrir(g) : esProtegido(g) ? null : borrando === g.id ? (
                                        <div className="flex gap-1">
                                          <Button size="sm" variant="ghost" onClick={() => setBorrando(null)}>Cancelar</Button>
                                          <Button size="sm" variant="destructive" onClick={() => eliminar(g.id, "solo", contraparteDeMov(g, personaActual))}>Solo esta</Button>
                                          {g.serie_id && <Button size="sm" variant="destructive" onClick={() => eliminar(g.id, "futuras", contraparteDeMov(g, personaActual))}>Esta y las siguientes</Button>}
                                        </div>
                                      ) : (
                                        <Button size="sm" variant="ghost" onClick={() => setBorrando(g.id)} aria-label={`Borrar ${g.descripcion}`}>
                                          <X className="h-4 w-4" />
                                        </Button>
                                      )}
                                    </div>
                                  </div>
                                ))}
                              </div>
                              )}
                            </div>
                            );
                          })}
                        </div>
                      )}
                    </div>
                  )}
                </div>
                </div>
              )
            )}

            {vista === "recurrencias" && <>
            <div>
              <h2 className="text-xl font-semibold">Compromisos que se repiten</h2>
              <p className="text-sm text-muted-foreground">Administrá cuotas y gastos mensuales del ledger compartido.</p>
            </div>
            <div className="grid grid-cols-3 gap-2">
              <div className="rounded-xl border p-3"><div className="text-xs text-muted-foreground">Activas</div><div className="mt-1 text-xl font-semibold">{recurrenciasActivas.length}</div></div>
              <div className="rounded-xl border p-3"><div className="text-xs text-muted-foreground">En cuotas</div><div className="mt-1 text-xl font-semibold">{recurrenciasActivas.filter((r) => r.tipo === "fija").length}</div></div>
              <div className="rounded-xl border p-3"><div className="text-xs text-muted-foreground">Mensuales</div><div className="mt-1 text-xl font-semibold">{recurrenciasActivas.filter((r) => r.tipo === "mensual").length}</div></div>
            </div>
            {recurrenciasFallidas > 0 && (
              <div role="alert" className="mb-3 flex items-center justify-between gap-2 rounded-xl border border-destructive/40 p-3 text-sm text-destructive">
                <span>{recurrenciasActivas.length > 0 ? "No se pudieron cargar los compromisos de algunas personas; la lista está incompleta." : "No se pudieron cargar los compromisos."}</span>
                <Button variant="outline" size="sm" onClick={() => cargar(true)}>Reintentar</Button>
              </div>
            )}
            {recurrenciasActivas.length === 0 && recurrenciasFallidas === 0 && <EmptyState icon={RefreshCw} title="Sin compromisos activos" description="Las compras en cuotas y los gastos mensuales van a aparecer acá." />}
            {recurrenciasActivas.length > 0 && (
              <div className="rounded-xl border border-border p-3 text-sm">
                <div className="flex items-center gap-1.5 font-semibold mb-2"><RefreshCw className="h-4 w-4" style={{ color: "var(--seccion-recurrencias)" }} />Activas</div>
                <div className="space-y-2">
                  {recurrenciasPorPersona.map((grupo) => (
                    <details key={grupo.persona} open className="rounded-lg border border-border/70 px-3 py-2">
                      <summary className="cursor-pointer font-semibold">
                        {grupo.persona === "Sin identificar" ? "Sin persona identificada" : `Con ${nombreDe(grupo.persona)}`} ({grupo.items.length})
                      </summary>
                      <div className="mt-1 divide-y divide-border/60" aria-label={`Recurrencias con ${nombreDe(grupo.persona)}`}>
                  {grupo.items.map((r) => {
                    // "Editar" cambia la base de la serie entera: toma la
                    // cuota abierta más vieja y abre el mismo form de
                    // siempre con "Esta y las siguientes" ya elegido -- no
                    // hay pantalla nueva, reusa el flujo de editar un gasto
                    // (ago-3, pedido de Martin: "editor general de cada
                    // recurrente para cambiar las bases del gasto").
                    const abiertas = movimientos.filter((m) => m.serie_id === r.id)
                      .sort((a, b) => (a.ocurrencia_n || 0) - (b.ocurrencia_n || 0));
                    const primera = abiertas[0];
                    return (
                      <div key={r.id} className="flex items-center justify-between gap-2 py-2">
                        {/* Rango real de cuota + quién pagó (ago-5, pedido de
                            Martin: "me mareo con cuota 3 y cuota 4" -- dos
                            series DISTINTAS pueden compartir descripción
                            parecida, ej. "Equus" comprado con Daniela Y por
                            separado con Bea -- antes esta fila solo mostraba
                            el total de cuotas ("3 cuotas"), sin decir en qué
                            cuota arranca ni quién la pagó, indistinguible de
                            otra serie con el mismo nombre). */}
                        <div><div>{r.descripcion_base}</div><div className="text-xs text-muted-foreground">{r.tipo === "fija" ? `cuota ${r.numero_inicial || 1}/${r.numero_total || r.cantidad}` : "Mensual continua"} · desde {r.mes_inicio} · pagó {nombreDe(r.pagado_por)}</div></div>
                        <div className="flex items-center gap-2">
                          <span className="text-xs">{fmtMonto(r.monto, r.moneda)}</span>
                          {primera && (
                            <Button size="sm" variant="outline" onClick={() => {
                              setEditando(primera); setAlcanceEdicion("futuras"); setFormAbierto(true); setVista("gastos");
                            }}>Editar</Button>
                          )}
                        </div>
                      </div>
                    );
                  })}
                      </div>
                    </details>
                  ))}
                </div>
              </div>
            )}

            </>}

            {vista === "gastos" && <>
            <div className="flex items-start justify-between gap-3">
              <div><h2 className="text-xl font-semibold">Movimientos compartidos</h2><p className="text-sm text-muted-foreground">Buscá, revisá o corregí el historial que todavía impacta en los saldos.</p></div>
              {!formAbierto && <Button aria-label="+ Gasto compartido" className="shrink-0" onClick={() => setFormAbierto(true)}>+ Gasto</Button>}
            </div>
            {formAbierto ? (
              <div ref={formRef}>
              <GastoLedgerForm key={editando?.id || "nuevo"} categorias={categorias} inicial={editando} alcanceInicial={alcanceEdicion}
                                integrantes={editando
                                  ? [{ user_id: personaActual, full_name: nombreDe(personaActual) }, { user_id: contraparteDeMov(editando, personaActual), full_name: nombreDe(contraparteDeMov(editando, personaActual)) }]
                                  : [{ user_id: personaActual, full_name: nombreDe(personaActual) }, ...(relaciones || [])]}
                                actorPersona={personaActual}
                                onGuardado={() => { setFormAbierto(false); setEditando(null); setAlcanceEdicion("solo"); cargar(); }}
                                onCancelar={() => { setFormAbierto(false); setEditando(null); setAlcanceEdicion("solo"); }} />
              </div>
            ) : null}

            {!formAbierto && movimientos.length > 0 && <div className="space-y-2 rounded-2xl border bg-muted/20 p-3">
              <div className="relative"><Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" /><Input aria-label="Buscar gastos" value={busquedaGastos} onChange={(e) => setBusquedaGastos(e.target.value)} placeholder="Buscar por gasto, categoría o persona" className="pl-9" /></div>
              {/* aria-pressed + min-h-11 (hallazgo real, auditoría 18-sep):
                  el grupo cambiaba visualmente entre default/outline sin
                  exponer cuál persona está seleccionada a un lector de
                  pantalla, y los targets medían 36px (size="sm"). */}
              <div className="flex gap-2 overflow-x-auto pb-1" role="group" aria-label="Filtrar por persona">
                <Button size="sm" className="min-h-11" variant={personaGastos === "todos" ? "default" : "outline"} aria-pressed={personaGastos === "todos"} onClick={() => setPersonaGastos("todos")}>Todos</Button>
                {personasEnMovimientos.map((persona) => <Button key={persona} size="sm" className="min-h-11" variant={personaGastos === persona ? "default" : "outline"} aria-pressed={personaGastos === persona} onClick={() => setPersonaGastos(persona)}>{nombreDe(persona)}</Button>)}
              </div>
              <div className="text-xs text-muted-foreground">{movimientosVisibles.length} de {movimientos.length} movimientos abiertos</div>
            </div>}

            {movimientos.length === 0 && (
              <EmptyState icon={Receipt} title="Sin gastos compartidos todavía" description="Los que cargues acá van a aparecer agrupados por mes." />
            )}
            {movimientos.length > 0 && movimientosVisibles.length === 0 && <EmptyState icon={Search} title="Sin coincidencias" description="Probá con otra búsqueda o elegí otra persona." />}
            {movimientosVisibles.length > 0 && (
              <div className="space-y-4 text-sm">
                {agruparPorMes(movimientosVisibles).map((grupo, idx) => {
                  const grupoAbierto = grupoGastoAbierto === null ? idx === 0 : grupoGastoAbierto === grupo.clave;
                  const alternarGrupo = () => setGrupoGastoAbierto(grupoAbierto ? "__cerrado__" : grupo.clave);
                  return (
                  <div key={grupo.clave}>
                    <div role="button" tabIndex={0} aria-expanded={grupoAbierto}
                         onClick={alternarGrupo}
                         onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); alternarGrupo(); } }}
                         className="flex items-center justify-between gap-2 mb-1 pb-1 border-b border-border cursor-pointer">
                      <span className="flex items-center gap-1.5 eyebrow">
                        <span className={`text-xs transition-transform ${grupoAbierto ? "rotate-90" : ""}`}>▶</span>
                        {grupo.titulo}
                      </span>
                      <span className="text-xs text-muted-foreground">
                        {Object.entries(grupo.totales).map(([moneda, total]) => fmtMonto(total, moneda)).join(" · ")}
                      </span>
                    </div>
                    {grupoAbierto && (
                    <div className="space-y-2">
                      {(personaGastos === "todos"
                        ? agruparPorContraparte(grupo.items, personaActual, undefined, nombreDe)
                        : [{ persona: null, items: grupo.items }]
                      ).map((grupoPersona) => (
                        <div
                          key={grupoPersona.persona || "filtrados"}
                          className={grupoPersona.persona ? "rounded-lg border border-border/60 bg-muted/10 px-3" : ""}
                          aria-label={grupoPersona.persona ? `Gastos con ${nombreDe(grupoPersona.persona)} en ${grupo.titulo}` : undefined}
                        >
                          {grupoPersona.persona && (
                            <div className="pt-2 pb-1 text-xs font-semibold text-muted-foreground">
                              {grupoPersona.persona === "Sin identificar" ? "Sin persona identificada" : `Con ${nombreDe(grupoPersona.persona)}`}
                            </div>
                          )}
                          <div className="divide-y divide-border/60">
                      {grupoPersona.items.map((g) => (
                        <div key={g.id} className="py-2">
                          <div className="min-w-0">
                            <div className="whitespace-normal break-words">{g.descripcion}</div>
                            <div className="text-xs text-muted-foreground">
                              {g.fecha}{g.categoria ? ` · ${g.categoria}` : ""} · {g.es_pago ? "🔄 liquidación" : `pagó ${nombreDe(g.pagado_por)}`}
                            </div>
                          </div>
                          <div className="mt-1 flex flex-wrap items-center justify-end gap-1">
                            <MontoGasto g={g} personaActual={personaActual} nombreDe={nombreDe} />
                            {!g.es_pago && !esProtegido(g) && !mesCerrado(g) && <Button size="sm" variant="ghost" onClick={() => { setEditando(g); setAlcanceEdicion("solo"); setFormAbierto(true); }}>Editar</Button>}
                            {mesCerrado(g) ? botonReabrir(g) : esProtegido(g) ? null : borrando === g.id ? (
                              <div className="flex gap-1">
                                <Button size="sm" variant="ghost" onClick={() => setBorrando(null)}>Cancelar</Button>
                                <Button size="sm" variant="destructive" onClick={() => eliminar(g.id, "solo", contraparteDeMov(g, personaActual))} aria-label={`Confirmar borrar ${g.descripcion}`}>Solo esta</Button>
                                {g.serie_id && <Button size="sm" variant="destructive" onClick={() => eliminar(g.id, "futuras", contraparteDeMov(g, personaActual))}>Esta y las siguientes</Button>}
                              </div>
                            ) : (
                              <Button size="sm" variant="ghost" onClick={() => setBorrando(g.id)} aria-label={`Borrar ${g.descripcion}`}>
                                <X className="h-4 w-4" />
                              </Button>
                            )}
                          </div>
                        </div>
                      ))}
                          </div>
                        </div>
                      ))}
                    </div>
                    )}
                  </div>
                  );
                })}
              </div>
            )}
            {saldados.length > 0 && (
              <details className="rounded-xl border border-border p-3 text-sm">
                <summary className="cursor-pointer eyebrow">Gastos saldados ({saldados.length})</summary>
                <div className="mt-3 space-y-2 divide-y divide-border/60">
                  {saldados.map((g) => <div key={g.id} className="flex items-start justify-between gap-2 pt-2"><div className="min-w-0"><div className="whitespace-normal break-words">{g.descripcion}</div><div className="text-xs text-muted-foreground">{g.fecha} · {g.es_pago ? "liquidación" : `pagó ${nombreDe(g.pagado_por)}`}</div></div><span className="shrink-0 text-muted-foreground">{fmtMonto(g.monto, g.moneda)}</span></div>)}
                </div>
              </details>
            )}
            </>}
          </>
        )}
      </CardContent>
    </Card>
  );
}

export default CompartidoCard;
