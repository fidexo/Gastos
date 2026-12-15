import { useEffect, useId, useRef, useState } from "react";
import { Loader2, Lock, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SelectMes } from "@/common/SelectMes";
import { MESES } from "@/common/dates";
import { categoryColor, fmtPesos, parseMontoArg } from "@/common/format";
import {
  accionesDe, compartidoGuardado, deshacerTodo, diaCorto, esManual, estaCompartido, iconoCategoria,
  parteCompartida,
} from "./movimientosHelpers";

// Fila compartida sin contraparte guardada (hallazgo real, auditoría UX
// 3-oct-26, 254 filas): obliga a elegir con quién antes de guardar, en vez de
// precargar "Nadie" y des-compartir en silencio.
const SIN_DESTINATARIO = "__sin_destinatario__";

const MONTO_ES = new Intl.NumberFormat("es-AR", { maximumFractionDigits: 2 });

const pill = (activo) =>
  `px-3 py-1.5 rounded-full text-xs font-medium border transition-colors ${
    activo ? "bg-foreground text-background border-transparent" : "border-border hover:bg-muted"}`;

function rangoDelMes(mes) {
  const m = MESES.indexOf(mes.slice(0, 3)) + 1;
  const a = 2000 + Number(mes.slice(4));
  const pad = (n) => String(n).padStart(2, "0");
  return [`${a}-${pad(m)}-01`, `${a}-${pad(m)}-${pad(new Date(a, m, 0).getDate())}`];
}

// compartido_valor está en pesos (ver parteCompartida); si se eligió por
// porcentaje se muestra como porcentaje otra vez.
function repartoInicial(fila) {
  if (!estaCompartido(fila)) return { modo: "50", otro: "" };
  const pesos = parteCompartida(fila);
  const monto = Math.abs(Number(fila.monto));
  const pct = monto ? pesos / monto * 100 : 0;
  if (fila.compartido_tipo === "%") {
    if (Math.abs(pesos - Math.round(monto / 2)) < 0.5) return { modo: "50", otro: "" };
    if (Math.abs(pesos - monto) < 0.5) return { modo: "100", otro: "" };
    return { modo: "otro", otro: `${Math.round(pct * 100) / 100}%`.replace(".", ",") };
  }
  return { modo: "otro", otro: String(pesos).replace(".", ",") };
}

// "30%" -> porcentaje; cualquier otro texto -> monto fijo ("15.000,50").
function leerReparto({ modo, otro }) {
  if (modo !== "otro") return { tipo: "%", valor: Number(modo) };
  const texto = otro.trim();
  return texto.endsWith("%")
    ? { tipo: "%", valor: parseMontoArg(texto.slice(0, -1)) }
    : { tipo: "$", valor: parseMontoArg(texto) };
}

export function EditarMovimiento({ fila, mes, categorias, relaciones, nombreDe, onCerrar, onGuardado, onEliminar, onRefrescar }) {
  const tituloId = useId();
  const panelRef = useRef(null);
  const [descripcion, setDescripcion] = useState(fila.descripcion);
  const [montoTexto, setMontoTexto] = useState(() => MONTO_ES.format(fila.monto));
  const [fecha, setFecha] = useState(fila.fecha || "");
  const [mesDestino, setMesDestino] = useState(fila.mes || mes);
  const [categoria, setCategoria] = useState(fila.categoria);
  const [con, setCon] = useState(fila.compartido_con || (estaCompartido(fila) ? SIN_DESTINATARIO : ""));
  const [reparto, setReparto] = useState(() => repartoInicial(fila));
  const [error, setError] = useState("");
  const [guardando, setGuardando] = useState(false);

  useEffect(() => {
    const previo = document.activeElement;
    panelRef.current?.focus();
    return () => { if (previo?.isConnected) previo.focus(); };
  }, []);

  const mesOriginal = fila.mes || mes;
  const monto = fila.en_cuotas ? Number(fila.monto) : parseMontoArg(montoTexto);
  const { tipo, valor } = leerReparto(reparto);
  // Mismo redondeo que el backend al convertir % a pesos.
  const parte = tipo === "%" ? Math.round(Math.abs(monto) * valor / 100) : valor;
  const repartoValido = Number.isFinite(valor) && valor >= 0
    && (tipo === "%" ? valor <= 100 : valor <= Math.abs(monto));
  const opcionesCategoria = categorias.includes(fila.categoria) || !fila.categoria
    ? categorias : [fila.categoria, ...categorias];
  const [fechaMin, fechaMax] = rangoDelMes(mesOriginal);

  const cambiar = (setter) => (v) => { setter(v); setError(""); };

  const guardar = async () => {
    if (!Number.isFinite(monto) || montoTexto.trim() === "") return setError("Ingresá un monto, por ejemplo 15.000,50");
    if (con === SIN_DESTINATARIO) return setError("Este gasto ya estaba compartido: elegí con quién.");
    if (con && !repartoValido) {
      return setError(tipo === "%" ? "El porcentaje tiene que estar entre 0 y 100." : "El reparto no puede superar el monto.");
    }
    const { modificar, compartir } = accionesDe(fila);
    const pasos = [];   // [hacer, deshacer]
    const campo = (nombre, nuevo, viejo) => pasos.push([
      () => modificar(fila.fila, nombre, nuevo), () => modificar(fila.fila, nombre, viejo)]);
    if (descripcion.trim() && descripcion.trim() !== fila.descripcion) campo("descripcion", descripcion.trim(), fila.descripcion);
    if (categoria !== fila.categoria) campo("categoria", categoria, fila.categoria);
    const nuevoCompartido = con
      ? { compartido: true, compartido_con: con, compartido_tipo: tipo, compartido_valor: valor }
      : { compartido: false };
    const viejo = compartidoGuardado(fila);
    const cambioCompartido = con !== (fila.compartido_con || "")
      || (con && (Math.abs(parte - parteCompartida(fila)) > 0.005 || tipo !== fila.compartido_tipo));
    const cambiaMonto = !fila.en_cuotas && Math.abs(monto - Number(fila.monto)) > 0.005;
    // Si el monto baja por debajo de la parte compartida actual, el backend
    // rechazaría el PATCH de monto (reparto viejo > monto nuevo): primero se
    // ajusta el reparto en pesos y al final se vuelve a mandar el elegido
    // (hallazgo Codex 9-dic-26).
    if (cambiaMonto && cambioCompartido && parteCompartida(fila) > Math.abs(monto)) {
      const previo = con ? { ...nuevoCompartido, compartido_tipo: "$", compartido_valor: parte } : nuevoCompartido;
      pasos.push([() => compartir(fila.fila, previo), () => compartir(fila.fila, viejo)]);
    }
    if (cambiaMonto) campo("monto", String(monto), String(fila.monto));
    if (esManual(fila) && fecha && fecha !== fila.fecha) {
      pasos.push([() => modificar(fila.fila, "fecha", fecha),
        () => (fila.fecha ? modificar(fila.fila, "fecha", fila.fecha) : Promise.resolve())]);
    }
    if (cambioCompartido) {
      pasos.push([() => compartir(fila.fila, nuevoCompartido), () => compartir(fila.fila, viejo)]);
    }
    if (mesDestino !== mesOriginal) campo("mes", mesDestino, mesOriginal);
    if (!pasos.length) return onCerrar();

    setGuardando(true);
    const hechos = [];
    try {
      for (const [hacer, deshacer] of pasos) {
        await hacer();
        hechos.unshift(deshacer);
      }
    } catch (e) {
      // Falló a mitad: se vuelve atrás lo ya aplicado y el panel queda
      // abierto con el error (hallazgo Codex 9-dic-26: antes se cerraba y
      // quedaba un cambio a medias sin aviso).
      const fallas = await deshacerTodo(hechos);
      setGuardando(false);
      setError(fallas.length
        ? `${e.message} Además no se pudo volver atrás todo lo aplicado: ${fallas.join("; ")}. Revisá el movimiento.`
        : `${e.message} No se guardó ningún cambio.`);
      if (hechos.length) onRefrescar();
      return;
    }
    onGuardado(fila, () => deshacerTodo(hechos), mesDestino !== mesOriginal);
  };

  const teclado = (e) => {
    if (e.key === "Escape") { e.stopPropagation(); onCerrar(); }
    if (e.key === "Enter" && e.target.tagName === "INPUT") { e.preventDefault(); guardar(); }
  };

  const nombreCon = con && con !== SIN_DESTINATARIO ? nombreDe(con) : "";

  return (
    <div className="fixed inset-0 z-110 bg-black/40 flex items-end sm:items-center justify-center sm:p-4 animate-in fade-in duration-150"
         onMouseDown={(e) => { if (e.target === e.currentTarget) onCerrar(); }}>
      <div ref={panelRef} role="dialog" aria-modal="true" aria-labelledby={tituloId} tabIndex={-1} onKeyDown={teclado}
           className="w-full max-w-md max-h-[92dvh] overflow-y-auto rounded-t-2xl sm:rounded-2xl bg-card text-card-foreground shadow-2xl ring-1 ring-foreground/10 p-5 outline-none animate-in slide-in-from-bottom-4 duration-200">
        <div className="mx-auto mb-4 h-1 w-9 rounded-full bg-muted-foreground/30 sm:hidden" />
        <h2 id={tituloId} className="sr-only">Editar movimiento</h2>
        <div className="flex items-center gap-3">
          <span className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-full ${categoryColor(categoria)}`}>
            {iconoCategoria(categoria, { className: "h-5 w-5" })}
          </span>
          <div className="min-w-0 flex-1">
            <input value={descripcion} onChange={(e) => cambiar(setDescripcion)(e.target.value)} aria-label="Descripción"
                   className="w-full bg-transparent text-base font-semibold outline-none focus-visible:underline" />
            <div className="text-xs text-muted-foreground">
              {esManual(fila) ? "Carga manual" : fila.banco ? `Mail ${fila.banco}` : fila.medio || "Tarjeta"}
              {!esManual(fila) && fila.fecha && ` · ${diaCorto(fila.fecha)}`}
            </div>
          </div>
        </div>

        <input value={montoTexto} onChange={(e) => cambiar(setMontoTexto)(e.target.value)} inputMode="decimal"
               aria-label="Monto" disabled={fila.en_cuotas}
               className="mt-4 w-full bg-transparent text-3xl font-semibold tabular-nums outline-none disabled:opacity-60" />
        {fila.en_cuotas && (
          <p className="flex items-center gap-1 text-xs text-muted-foreground">
            <Lock className="h-3 w-3" aria-hidden="true" /> Compra en cuotas: el monto sale del resumen.
          </p>
        )}

        <div className="mt-4 flex gap-3">
          <label className="flex-1 text-xs text-muted-foreground">Mes
            <SelectMes value={mesDestino} onValueChange={cambiar(setMesDestino)} className="mt-1 h-10 w-full" ariaLabel="Mes" />
          </label>
          {esManual(fila) && mesDestino === mesOriginal && (
            <label className="flex-1 text-xs text-muted-foreground">Día
              <Input type="date" value={fecha} min={fechaMin} max={fechaMax} aria-label="Día"
                     onChange={(e) => cambiar(setFecha)(e.target.value)} className="mt-1 h-10" />
            </label>
          )}
        </div>

        <div className="mt-4 text-xs text-muted-foreground">Categoría</div>
        <div className="mt-1.5 flex flex-wrap gap-1.5" role="group" aria-label="Categoría">
          {opcionesCategoria.map((c) => (
            <button key={c} type="button" aria-pressed={categoria === c} className={pill(categoria === c)}
                    onClick={() => cambiar(setCategoria)(c)}>
              {c}{c === fila.categoria && !categorias.includes(c) ? " (archivada)" : ""}
            </button>
          ))}
        </div>

        <div className="mt-4 text-xs text-muted-foreground">Compartir con</div>
        <div className="mt-1.5 flex flex-wrap gap-1.5" role="group" aria-label="Compartir con">
          <button type="button" aria-pressed={!con} className={pill(!con)} onClick={() => cambiar(setCon)("")}>Nadie</button>
          {relaciones.map((r) => {
            const id = r.user_id || r.id;
            return (
              <button key={id} type="button" aria-pressed={con === id} className={pill(con === id)} onClick={() => cambiar(setCon)(id)}>
                {r.first_name || r.nombre}
              </button>
            );
          })}
        </div>
        {con === SIN_DESTINATARIO && (
          <p className="mt-1.5 text-xs text-warning">Este gasto ya estaba compartido pero no dice con quién: elegí una persona o Nadie.</p>
        )}
        {con && con !== SIN_DESTINATARIO && (
          <div className="mt-3">
            <div className="flex gap-1.5" role="group" aria-label="Reparto">
              {["50", "100", "otro"].map((m) => (
                <button key={m} type="button" aria-pressed={reparto.modo === m} className={`${pill(reparto.modo === m)} flex-1`}
                        onClick={() => cambiar(setReparto)({ ...reparto, modo: m })}>
                  {m === "otro" ? "Otro" : `${m}%`}
                </button>
              ))}
            </div>
            {reparto.modo === "otro" && (
              <Input value={reparto.otro} inputMode="decimal" placeholder="30% o 15.000" aria-label="Reparto propio"
                     onChange={(e) => cambiar(setReparto)({ ...reparto, otro: e.target.value })} className="mt-2" />
            )}
            <p className="mt-2 text-sm text-muted-foreground">
              {repartoValido && Number.isFinite(monto)
                ? <>A {nombreCon} le toca <span className="font-medium text-foreground">{fmtPesos(parte)}</span> · tuyo {fmtPesos(monto - parte)}</>
                : <span className="text-destructive">El reparto no cierra con el monto.</span>}
            </p>
            {fila.en_cuotas && estaCompartido(fila) && (
              <p className="mt-1 text-xs text-muted-foreground">Se aplica a las cuotas de meses abiertos; las de meses cerrados no cambian.</p>
            )}
          </div>
        )}

        {error && <p role="alert" className="mt-3 text-sm text-destructive">{error}</p>}

        <div className="mt-5 flex gap-2">
          <Button variant="outline" size="icon" aria-label="Eliminar" onClick={() => onEliminar(fila)} disabled={guardando}>
            <Trash2 className="h-4 w-4 text-destructive" />
          </Button>
          <Button variant="outline" className="flex-1" onClick={onCerrar} disabled={guardando}>Cancelar</Button>
          <Button className="flex-1" onClick={guardar} disabled={guardando}>
            {guardando && <Loader2 className="h-4 w-4 animate-spin" />} Guardar
          </Button>
        </div>
      </div>
    </div>
  );
}
