import { useCallback, useEffect, useId, useRef, useState } from "react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Avatar } from "@/components/ui/avatar";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { CalendarClock, Check, ChevronDown, CircleCheck, CreditCard, House, Loader2, Pencil, Plus, RefreshCw } from "lucide-react";
import { cn } from "@/lib/utils";
import { PanelHoja } from "@/components/PanelHoja";
import { api, esRespuestaStale } from "@/lib/api";
import { useToast } from "@/components/toast-context";
import { fmtPesos, parseMontoArg } from "@/common/format";
import { SelectMes } from "@/common/SelectMes";
import { hoyAR, mesActual, mesANumero } from "@/common/dates";
import { nombreConcepto } from "./paraHoyTotal";
import { DeshacerCard } from "@/common/DeshacerCard";
import { AnimatedNumber } from "@/components/ui/animated-number";
import { Skeleton } from "@/components/ui/skeleton";

// Pagos (ago-26, pedido de Martin): se sacó todo el sistema de deuda de
// tarjetas adicionales (PagosService -- 4 tipos de pago, traslados,
// adelantos, wizard de registro) por ser demasiada personalización para un
// caso de uso muy específico, pensando en sacar la app al mercado. Lo único
// que queda de ese lado es un dato informativo (AdicionalesCard, ver
// services/adicionales.py). El registro de pagos del ledger de Gastos
// Compartidos (antes acá, EstadoCard/RegistrarPagoCard) se sacó del todo
// (9-sep-26) -- vive en su propia pantalla, /compartido (CompartidoCard.jsx).

// ago-26: "adicionales" ahora siempre incluye a TODAS las personas
// conocidas (fincheck.card_signatures), con {} si no gastaron este mes --
// antes esas personas ni aparecían (RESUMEN nunca las mencionaba en un mes
// sin consumo). El toggle "ocultar $0" es puramente de UI (localStorage,
// pedido de Martin: "dandole al usuario la posibilidad de ocultar los que
// tienen cero"), el backend no filtra nada.
const OCULTAR_CEROS_KEY = "fincheck.adicionales.ocultarCeros";

export function AdicionalesCard({ adicionales, loading, error }) {
  const [ocultarCeros, setOcultarCeros] = useState(
    () => localStorage.getItem(OCULTAR_CEROS_KEY) === "1",
  );
  const toggleOcultarCeros = () => {
    setOcultarCeros((prev) => {
      const next = !prev;
      localStorage.setItem(OCULTAR_CEROS_KEY, next ? "1" : "0");
      return next;
    });
  };

  const todas = Object.entries(adicionales || {});
  const personas = ocultarCeros
    ? todas.filter(([, tarjetas]) => Object.values(tarjetas).some((m) => m > 0))
    : todas;

  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between space-y-0">
        <div>
          <CardTitle>Tarjeta compartida</CardTitle>
          <CardDescription>Cuánto corresponde a cada adicional este mes</CardDescription>
        </div>
        {todas.length > 0 && (
          <Button size="sm" variant="ghost" className="text-xs" onClick={toggleOcultarCeros}>
            {ocultarCeros ? "Mostrar todos" : "Ocultar $0"}
          </Button>
        )}
      </CardHeader>
      <CardContent>
        {loading && !adicionales && (
          <div className="space-y-3">
            {Array.from({ length: 2 }).map((_, i) => (
              <div key={i} className="rounded-xl border p-3">
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2">
                    <Skeleton className="h-6 w-6 rounded-full" />
                    <Skeleton className="h-4 w-20" />
                  </div>
                  <Skeleton className="h-4 w-16" />
                </div>
                <div className="mt-2 pl-8"><Skeleton className="h-3 w-24" /></div>
              </div>
            ))}
          </div>
        )}
        {error && !adicionales && <div role="alert" className="text-sm text-destructive">{error}</div>}
        {!loading && !error && personas.length === 0 && (
          <div className="flex items-center gap-2 text-sm text-success"><CircleCheck className="h-4 w-4" />
            {todas.length === 0 ? "Sin adicionales tageados todavía." : "Sin consumos de adicionales este mes."}
          </div>
        )}
        <div className="space-y-3">
          {personas.map(([persona, tarjetas]) => {
            const total = Object.values(tarjetas).reduce((a, b) => a + b, 0);
            return (
              <div key={persona} className="rounded-xl border p-3">
                <div className="flex items-center justify-between">
                  <span className="flex items-center gap-2 font-medium"><Avatar name={persona} size="sm" />{persona}</span>
                  <span className="font-semibold"><AnimatedNumber value={total} format={fmtPesos} /></span>
                </div>
                <div className="mt-1 space-y-0.5 pl-7 text-xs text-muted-foreground">
                  {Object.entries(tarjetas).map(([tarjeta, monto]) => (
                    <div key={tarjeta} className="flex justify-between"><span>{tarjeta}</span><span>{fmtPesos(monto)}</span></div>
                  ))}
                </div>
              </div>
            );
          })}
        </div>
      </CardContent>
    </Card>
  );
}

// Exportado (10-sep-26, plan de mejoras UX "Hoy"): reusado inline desde
// MisPagosVencidosCard en DashboardParaHoy.jsx, para que "Marcar pagado"
// desde Hoy no tenga que saltar a /pagos y reencontrar el concepto ahí --
// `restante` en ese caso llega directo de `mis_pagos_vencidos` (ya es
// corresponde-pagado, ver services/mis_pagos.py::alertas_para_hoy_postgres),
// no hace falta pedir /api/mis-pagos de nuevo para tener ese dato.
export function MarcarPagadoForm({ concepto, label, mes, restante, onGuardado, onCancelar, onEnviando = () => {} }) {
  const [fecha, setFecha] = useState(() => hoyAR());
  // Precargado con lo que falta pagar (1-sep-26, pedido de Martin: "así no
  // cargo el importe manual innecesariamente") -- sigue editable para un
  // pago parcial.
  const [monto, setMonto] = useState(() => (restante > 0 ? String(Math.round(restante)) : ""));
  const [enviando, setEnviando] = useState(false);
  const [error, setError] = useState(null);
  const toast = useToast();

  const submit = async () => {
    setError(null);
    if (!monto.trim()) {
      setError("Falta el monto.");
      return;
    }
    // parseMontoArg (no Number): "1.234,56" no es inválido y "15.000" no es 15.
    const montoNum = parseMontoArg(monto);
    if (!Number.isFinite(montoNum) || montoNum <= 0) {
      setError("Ingresá un monto numérico mayor a 0.");
      return;
    }
    if (!fecha) {
      setError("Falta la fecha.");
      return;
    }
    setEnviando(true);
    onEnviando(true);
    try {
      const res = await api.registrarMiPago({ mes, concepto, monto, fecha_pago: fecha });
      toast(`Registrado: ${label || nombreConcepto(concepto)} — ${fmtPesos(montoNum)}`);
      if (res.advertencia) toast(res.advertencia, "warning");
      await onGuardado();
    } catch (e) {
      setError(e.message);
    } finally {
      setEnviando(false);
      onEnviando(false);
    }
  };

  return (
    <div className="mt-2 flex flex-wrap items-end gap-2 rounded-lg bg-muted/50 p-2">
      <div>
        <Label htmlFor={`mis-pagos-fecha-${concepto}`} className="mb-1 text-xs">Fecha</Label>
        <Input id={`mis-pagos-fecha-${concepto}`} type="date" value={fecha}
               onChange={(e) => setFecha(e.target.value)} className="h-8 w-36" />
      </div>
      <div>
        <Label htmlFor={`mis-pagos-monto-${concepto}`} className="mb-1 text-xs">Monto</Label>
        <Input id={`mis-pagos-monto-${concepto}`} value={monto}
               onChange={(e) => setMonto(e.target.value)} placeholder="50000" className="h-8 w-28" />
      </div>
      <Button size="sm" onClick={submit} disabled={enviando}>
        {enviando && <Loader2 className="h-4 w-4 animate-spin" />} Guardar
      </Button>
      {/* disabled (14-sep-26, auditoría cruzada): antes se podía cancelar
          --y desmontar este formulario-- con el POST de un pago financiero
          todavía en vuelo, sin abortar la request real. */}
      <Button size="sm" variant="ghost" onClick={onCancelar} disabled={enviando}>Cancelar</Button>
      {error && <div role="alert" className="w-full text-xs text-destructive">{error}</div>}
    </div>
  );
}

// Editar (label + día de vencimiento self-service) un concepto FIJO desde
// su fila en Mis Pagos (14-sep-26, pedido de Martin: "que sea editable...
// lo que es Garage/Expensas/Depto", "más lógico y directo" que la card de
// Carga Manual separada). due_day/ajustar_habil (migración 0057) reemplazan
// el diccionario hardcodeado que tenía services/mis_pagos.py para el
// vencimiento del día 10 de UVA/Expensas -- ver ese archivo para el bug
// real que corrige (la clave hardcodeada "UVA" nunca coincidía con el
// label real "Depto", así que el vencimiento de Depto jamás se calculaba).
function avisoCambioDesdeMesActual(mes) {
  if (!mes) return null;
  const actual = mesActual();
  if (mesANumero(mes) >= mesANumero(actual)) return null;
  return `Estás viendo un mes pasado. Este cambio se aplicará desde ${actual} en adelante; este resumen no se modificará.`;
}

function EditarConceptoForm({ catalogo, mes, onGuardado, onCancelar }) {
  const avisoHistorico = avisoCambioDesdeMesActual(mes);
  const [label, setLabel] = useState(catalogo.label);
  const [diaVencimiento, setDiaVencimiento] = useState(
    catalogo.due_day != null ? String(catalogo.due_day) : "");
  const [ajustarHabil, setAjustarHabil] = useState(!!catalogo.ajustar_habil);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const toast = useToast();

  const guardar = async () => {
    setError(null);
    if (!label.trim()) { setError("Ingresá un nombre."); return; }
    let dueDay = null;
    if (diaVencimiento.trim() !== "") {
      const n = Number(diaVencimiento);
      if (!Number.isInteger(n) || n < 1 || n > 31) {
        setError("El día debe ser un número entero entre 1 y 31.");
        return;
      }
      dueDay = n;
    }
    setBusy(true);
    try {
      await api.editarConceptoCarga(catalogo.concept, {
        label: label.trim(), due_day: dueDay, ajustar_habil: ajustarHabil,
      });
      toast(`Concepto actualizado: ${label.trim()}.`);
      onGuardado();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mt-2 space-y-2 rounded-lg bg-muted/50 p-2">
      {avisoHistorico && (
        <div role="note" className="rounded-md border border-warning/40 bg-warning/10 p-2 text-xs">
          {avisoHistorico}
        </div>
      )}
      <div className="flex flex-wrap items-end gap-2">
        <div>
          <Label htmlFor={`editar-concepto-nombre-${catalogo.concept}`} className="mb-1 text-xs">Nombre</Label>
          <Input id={`editar-concepto-nombre-${catalogo.concept}`} value={label}
                 onChange={(e) => setLabel(e.target.value)} className="h-8" />
        </div>
        <div>
          <Label htmlFor={`editar-concepto-dia-${catalogo.concept}`} className="mb-1 text-xs">Día de vencimiento</Label>
          <Input id={`editar-concepto-dia-${catalogo.concept}`} value={diaVencimiento} inputMode="numeric"
                 onChange={(e) => setDiaVencimiento(e.target.value)} placeholder="Sin asignar" className="h-8 w-32" />
        </div>
      </div>
      {diaVencimiento.trim() !== "" && (
        <label className="flex items-center gap-2 text-xs text-muted-foreground">
          <input type="checkbox" checked={ajustarHabil} onChange={(e) => setAjustarHabil(e.target.checked)} />
          Si cae fin de semana, mover al próximo día hábil
        </label>
      )}
      <div className="flex gap-2">
        <Button size="sm" onClick={guardar} disabled={busy}>
          {busy && <Loader2 className="h-4 w-4 animate-spin" />} Guardar
        </Button>
        <Button size="sm" variant="ghost" onClick={onCancelar} disabled={busy}>Cancelar</Button>
      </div>
      {error && <div role="alert" className="text-xs text-destructive">{error}</div>}
    </div>
  );
}

// Días desde hoy (en Argentina) hasta una fecha ISO "aaaa-mm-dd"; null sin fecha.
const utcDe = (iso) => { const [a, m, d] = iso.split("-").map(Number); return Date.UTC(a, m - 1, d); };
function diasHasta(iso) {
  if (!iso) return null;
  return Math.round((utcDe(iso) - utcDe(hoyAR())) / 86400000);
}

const ddmm = (iso) => (iso ? `${iso.slice(8, 10)}/${iso.slice(5, 7)}` : "");

// Rediseño D (12-dic-26, elegido por Martin entre 4 mockups): qué dice la
// segunda línea de cada concepto y de qué color.
function estadoVencimiento(datos) {
  const pagos = datos.pagos || [];
  if (datos.corresponde > 0 && datos.cubierto) {
    const ultimo = pagos.map((p) => p.fecha).sort().at(-1);
    return { texto: ultimo ? `Pagado el ${ddmm(ultimo)}` : "Pagado", tono: "text-success", dias: null };
  }
  // Tarjeta con el resumen en $0 (auditoría Codex 12-dic-26): no es "falta
  // cargar el monto" (eso es de los fijos que carga el usuario).
  if (datos.tarjeta && datos.corresponde <= 0) return { texto: "Sin saldo a pagar", tono: "text-muted-foreground", dias: null };
  if (datos.corresponde <= 0 && datos.pagado <= 0) {
    return { texto: datos.vence ? `Vence el ${ddmm(datos.vence)} · falta el monto` : "Falta cargar el monto", tono: "text-warning", dias: null };
  }
  const dias = diasHasta(datos.vence);
  if (dias == null) return { texto: "Sin vencimiento asignado", tono: "text-muted-foreground", dias };
  if (dias < 0) return { texto: `Venció hace ${-dias} ${dias === -1 ? "día" : "días"}`, tono: "text-destructive", dias };
  if (dias === 0) return { texto: "Vence hoy", tono: "text-warning", dias };
  if (dias === 1) return { texto: "Vence mañana", tono: "text-warning", dias };
  return { texto: `Vence el ${ddmm(datos.vence)} · en ${dias} días`, tono: "text-muted-foreground", dias };
}

const porVencimiento = ([, a], [, b]) => (a.vence || "9999").localeCompare(b.vence || "9999");

export function MisPagosCard({ mes, conceptos = [], conceptosCargando = false, onConceptosChange = () => {}, onPagoRegistrado = () => {}, refreshSignal = 0 }) {
  const [estado, setEstado] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [staleError, setStaleError] = useState(null);
  const [abierto, setAbierto] = useState(null);
  const [marcando, setMarcando] = useState(null);
  const [editando, setEditando] = useState(null);
  const [confirmArchivar, setConfirmArchivar] = useState(null);
  const [mesFormularios, setMesFormularios] = useState(mes);
  const [archivando, setArchivando] = useState(false);
  const [archivarError, setArchivarError] = useState(null);
  const [verPagados, setVerPagados] = useState(false);
  const [pagandoRapido, setPagandoRapido] = useState(null);
  // Pago del formulario en vuelo (revisión de Codex, 12-dic-26): hasta que
  // vuelve el refresh la fila sigue figurando impaga, y un segundo pago
  // saldría con otra clave de idempotencia. Bloquea ✓, el panel y cerrarlo.
  const [pagoEnVuelo, setPagoEnVuelo] = useState(false);
  const [montoMes, setMontoMes] = useState("");
  const [guardandoMonto, setGuardandoMonto] = useState(false);
  const [montoError, setMontoError] = useState(null);
  const toast = useToast();
  const tituloId = useId();
  // concept -> {concept,label,bucket,due_day,ajustar_habil}: cruce con el
  // catálogo self-service para saber qué conceptos son editables (FIJO
  // propios) vs. bruto de tarjeta (Visa/Master/MP/Amex, que no vive en
  // manual_charge_concepts). Por concept (slug estable), no por label
  // (15-sep-26, fix de identidad de concepto).
  const catalogoPorConcept = new Map(conceptos.filter((c) => c.bucket === "fijo").map((c) => [c.concept, c]));
  const avisoHistorico = avisoCambioDesdeMesActual(mes);
  const datoDudoso = Boolean(staleError) || Boolean(error);
  const pagando = Boolean(pagandoRapido) || pagoEnVuelo;

  // mesReqRef (code review, 4-sep-26): la respuesta de un mes viejo que
  // llega tarde no pisa el mes elegido.
  const mesReqRef = useRef(0);

  const cargar = () => {
    const idPedido = ++mesReqRef.current;
    setLoading(true);
    setError(null);
    setStaleError(null);
    return api.misPagos(mes)
      .then((r) => {
        if (mesReqRef.current !== idPedido) return;
        setEstado(r);
        // Dato cacheado tras un 429/5xx: indistinguible de uno real sin esto
        // (auditoría cruzada 21-sep-26) -- bloquea marcar pagos.
        if (esRespuestaStale(r)) {
          setStaleError("No se pudo actualizar. Mostrando el último dato disponible.");
        }
      })
      // Un refresh fallido del MISMO mes no tira abajo datos buenos ya en
      // pantalla (hallazgo de Codex, code review).
      .catch((e) => { if (mesReqRef.current === idPedido) setError(e.message); })
      .finally(() => { if (mesReqRef.current === idPedido) setLoading(false); });
  };

  // Cambiar de mes cierra el panel y los formularios abiertos (auditoría
  // Codex 16-sep-26: el monto quedaba del mes viejo y el pago iba al nuevo).
  if (mes !== mesFormularios) {
    setMesFormularios(mes);
    setAbierto(null);
    setMarcando(null);
    setEditando(null);
    setConfirmArchivar(null);
  }

  useEffect(() => {
    if (!mes) return;
    const idPedido = ++mesReqRef.current;
    api.misPagos(mes)
      .then((r) => {
        if (mesReqRef.current !== idPedido) return;
        setEstado(r);
        setError(null);
        setStaleError(esRespuestaStale(r) ? "No se pudo actualizar. Mostrando el último dato disponible." : null);
      })
      // Cambio de MES que falla: sí limpia (no mostrar datos de otro mes).
      .catch((e) => { if (mesReqRef.current === idPedido) { setEstado(null); setError(e.message); setStaleError(null); } })
      .finally(() => { if (mesReqRef.current === idPedido) setLoading(false); });
  }, [mes, refreshSignal]);

  const abrir = (concepto) => {
    const datos = estado?.conceptos?.[concepto];
    setAbierto(concepto);
    setMarcando(null);
    setEditando(null);
    setConfirmArchivar(null);
    setArchivarError(null);
    setMontoError(null);
    setMontoMes(datos && datos.corresponde > 0 ? String(Math.round(datos.corresponde)) : "");
  };

  const archivarConcepto = async (concepto) => {
    const catalogo = catalogoPorConcept.get(concepto);
    if (!catalogo) return;
    setArchivarError(null);
    setArchivando(true);
    try {
      await api.archivarConceptoCarga(catalogo.concept);
      toast(`Concepto archivado: ${catalogo.label}.`);
      setConfirmArchivar(null);
      setAbierto(null);
      onConceptosChange();
      cargar();
    } catch (e) {
      setArchivarError(e.message);
    } finally {
      setArchivando(false);
    }
  };

  // ✓ de la fila: registra lo que falta, con fecha de hoy. Para un pago
  // parcial o de otra fecha está "Marcar pagado" en el panel.
  const pagarRapido = async (concepto, datos, nombre) => {
    if (pagando || datoDudoso) return;
    const restante = Math.round(datos.corresponde - datos.pagado);
    setPagandoRapido(concepto);
    try {
      const res = await api.registrarMiPago({
        mes, concepto, monto: String(restante), fecha_pago: hoyAR(),
      });
      toast(`Registrado: ${nombre} — ${fmtPesos(restante)}`);
      if (res?.advertencia) toast(res.advertencia, "warning");
      onPagoRegistrado();
      // El ✓ sigue bloqueado hasta que el refresh muestre el pago.
      await cargar();
    } catch (e) {
      toast(`No se pudo registrar el pago: ${e.message}`, "error");
    } finally {
      setPagandoRapido(null);
    }
  };

  const guardarMonto = async (concepto, datos) => {
    setMontoError(null);
    const montoNum = parseMontoArg(montoMes);
    if (!montoMes.trim() || !Number.isFinite(montoNum) || montoNum < 0) {
      setMontoError("Ingresá un monto válido.");
      return;
    }
    setGuardandoMonto(true);
    try {
      const r = await api.cargarManual({
        concepto, mes, monto: montoMes, accion: datos.corresponde > 0 || datos.pagado > 0 ? "reemplazar" : null,
      });
      toast(`${r.concepto || concepto} cargado: ${fmtPesos(r.monto ?? montoNum)} en ${r.mes || mes}.`);
      if (r.advertencia) toast(r.advertencia, "warning");
      cargar();
      onPagoRegistrado();
    } catch (e) {
      setMontoError(e.message);
    } finally {
      setGuardandoMonto(false);
    }
  };

  const filas = Object.entries(estado?.conceptos || {});
  const nombreDe = (concepto, datos) => datos.label || nombreConcepto(concepto);
  const pendiente = (d) => d.corresponde > 0 && !d.cubierto;
  const tarjetas = filas.filter(([, d]) => d.tarjeta)
    .sort((a, b) => Number(!pendiente(a[1])) - Number(!pendiente(b[1])) || porVencimiento(a, b));
  const fijos = filas.filter(([, d]) => !d.tarjeta);
  const fijosPorPagar = fijos.filter(([, d]) => pendiente(d)).sort(porVencimiento);
  const faltaCargar = fijos.filter(([, d]) => d.corresponde <= 0 && d.pagado <= 0);
  const fijosPagados = fijos.filter(([, d]) => !pendiente(d) && !(d.corresponde <= 0 && d.pagado <= 0));
  const vencido = filas
    .filter(([, d]) => pendiente(d) && (diasHasta(d.vence) ?? 0) < 0)
    .reduce((acc, [, d]) => acc + d.corresponde - d.pagado, 0);
  // Por concepto, sin compensar (auditoría Codex 12-dic-26): lo pagado de más
  // en Visa no achica lo que falta de Expensas.
  const falta = filas.reduce((acc, [, d]) => acc + Math.max(d.corresponde - d.pagado, 0), 0);
  const excedente = filas.reduce((acc, [, d]) => acc + Math.max(d.pagado - d.corresponde, 0), 0);
  const cubiertoTotal = filas.reduce((acc, [, d]) => acc + Math.min(d.pagado, Math.max(d.corresponde, 0)), 0);
  const avance = estado && estado.corresponde_total > 0 ? Math.min(cubiertoTotal / estado.corresponde_total * 100, 100) : 100;

  const filaConcepto = ([concepto, datos], i) => {
    const nombre = nombreDe(concepto, datos);
    const v = estadoVencimiento(datos);
    const porPagar = pendiente(datos);
    return (
      <div key={concepto} className={cn("grid grid-cols-[2.5rem_1fr_auto] items-center gap-x-3 py-3 pr-3 pl-3.5", i > 0 && "border-t")}>
        <span className={cn("flex h-10 w-10 items-center justify-center rounded-xl",
          datos.tarjeta ? "bg-accent text-accent-foreground" : "bg-success-bg text-success")}>
          {datos.tarjeta ? <CreditCard className="h-[18px] w-[18px]" aria-hidden="true" /> : <House className="h-[18px] w-[18px]" aria-hidden="true" />}
        </span>
        <button type="button" onClick={() => abrir(concepto)} className="min-w-0 text-left">
          <span className="block truncate font-medium">{nombre}</span>
          <span className={cn("block text-[13px] font-medium", v.tono)}>{v.texto}</span>
        </button>
        <div className="flex items-center gap-2">
          <button type="button" onClick={() => abrir(concepto)} className="text-right font-semibold tabular-nums">
            {fmtPesos(porPagar ? datos.corresponde - datos.pagado : datos.corresponde)}
          </button>
          {porPagar ? (
            <Button type="button" size="icon" className="h-11 w-11 rounded-full" aria-label={`Marcar ${nombre} como pagado`}
                    disabled={datoDudoso || pagando}
                    title={datoDudoso ? "Dato desactualizado -- reintentá antes de marcar el pago" : undefined}
                    onClick={() => pagarRapido(concepto, datos, nombre)}>
              {pagandoRapido === concepto ? <Loader2 className="h-4 w-4 animate-spin" /> : <Check className="h-[18px] w-[18px]" />}
            </Button>
          ) : (
            <span className="flex h-11 w-11 items-center justify-center">
              <CircleCheck className="h-5 w-5 text-success" aria-hidden="true" />
              <span className="sr-only">Pagado</span>
            </span>
          )}
        </div>
      </div>
    );
  };

  const titulo = (texto, extra) => (
    <div className="mx-2 mt-5 mb-2 flex items-baseline justify-between">
      <h3 className="text-[13px] font-semibold text-muted-foreground">{texto}</h3>
      {extra && <span className="text-xs text-muted-foreground">{extra}</span>}
    </div>
  );
  const grupo = "overflow-hidden rounded-3xl bg-card ring-1 ring-foreground/[0.06]";

  const datosAbierto = abierto ? estado?.conceptos?.[abierto] : null;
  const catalogoAbierto = abierto ? catalogoPorConcept.get(abierto) : null;
  const nombreAbierto = datosAbierto ? nombreDe(abierto, datosAbierto) : "";
  const vAbierto = datosAbierto ? estadoVencimiento(datosAbierto) : null;
  const abiertoPorPagar = Boolean(datosAbierto) && pendiente(datosAbierto);
  const abiertoSinMonto = Boolean(datosAbierto) && datosAbierto.corresponde <= 0 && datosAbierto.pagado <= 0;
  const pagosAbierto = datosAbierto?.pagos || [];

  return (
    <section aria-label="Mis pagos">
      {loading && !estado && (
        <div className="space-y-2">
          <Skeleton className="h-16 w-full rounded-2xl" />
          {Array.from({ length: 3 }).map((_, i) => <Skeleton key={i} className="h-14 w-full rounded-xl" />)}
        </div>
      )}
      {error && !estado && (
        <div className="space-y-2 text-sm">
          <p role="alert" className="text-destructive">{error}</p>
          <Button size="sm" variant="outline" onClick={cargar} disabled={loading}>
            {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <RefreshCw className="h-4 w-4" />} Reintentar
          </Button>
        </div>
      )}
      {estado && (
        <>
          {error && (
            <div role="status" aria-live="polite" className="mb-3 flex items-center justify-between gap-2 rounded-2xl border border-destructive/40 bg-destructive/10 p-3 text-sm text-destructive">
              <span>No se pudo actualizar: {error}</span>
              <Button size="sm" variant="outline" onClick={cargar} disabled={loading}>
                {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <RefreshCw className="h-4 w-4" />} Reintentar
              </Button>
            </div>
          )}
          {!error && staleError && (
            <div role="status" aria-live="polite" className="mb-3 flex items-center justify-between gap-2 rounded-2xl border border-warning/40 bg-warning/10 p-3 text-sm">
              <span>{staleError} No vas a poder marcar pagos hasta que se actualice.</span>
              <Button size="sm" variant="outline" onClick={cargar} disabled={loading}>
                {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <RefreshCw className="h-4 w-4" />} Reintentar
              </Button>
            </div>
          )}

          <div className="grid grid-cols-3 gap-2">
            <div className="rounded-2xl bg-card p-3 ring-1 ring-foreground/[0.06]">
              <div className="text-xs font-semibold text-muted-foreground">Pagado</div>
              <div className="truncate text-sm font-semibold tabular-nums text-success">{fmtPesos(estado.pagado_total)}</div>
            </div>
            <div className="rounded-2xl bg-card p-3 ring-1 ring-foreground/[0.06]">
              <div className="text-xs font-semibold text-muted-foreground">Falta</div>
              <div className="truncate text-sm font-semibold tabular-nums">{fmtPesos(falta)}</div>
            </div>
            <div className={cn("rounded-2xl p-3", vencido > 0 ? "bg-destructive/10 text-destructive" : "bg-card ring-1 ring-foreground/[0.06]")}>
              <div className={cn("text-xs font-semibold", vencido > 0 ? "" : "text-muted-foreground")}>Vencido</div>
              <div className="truncate text-sm font-semibold tabular-nums">{fmtPesos(vencido)}</div>
            </div>
          </div>
          <div className="mx-1 mt-2.5 h-1.5 overflow-hidden rounded-full bg-muted" aria-hidden="true">
            <div className="h-full rounded-full bg-success transition-[width] duration-500" style={{ width: `${avance}%` }} />
          </div>
          {/* Pagado de más (hallazgo real, 18-sep-26): se aclara que es un
              excedente, no un error de cálculo. */}
          {excedente > 0.5 && (
            <p className="mx-2 mt-1.5 text-xs text-success">{fmtPesos(excedente)} de más</p>
          )}

          {tarjetas.length > 0 && <>
            {titulo("Tarjetas", "monto del resumen")}
            <div className={grupo}>{tarjetas.map(filaConcepto)}</div>
          </>}

          {titulo("Gastos fijos para pagar")}
          <div className={grupo}>
            {fijosPorPagar.length ? fijosPorPagar.map(filaConcepto)
              : <p className="p-4 text-center text-sm font-medium text-success">Todos los fijos pagados</p>}
          </div>

          {faltaCargar.length > 0 && <>
            {titulo("Falta cargar el monto")}
            <div className={grupo}>
              {faltaCargar.map(([concepto, datos], i) => {
                const nombre = nombreDe(concepto, datos);
                const v = estadoVencimiento(datos);
                return (
                  <div key={concepto} className={cn("grid grid-cols-[2.5rem_1fr_auto] items-center gap-x-3 py-3 pr-3 pl-3.5", i > 0 && "border-t")}>
                    <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-warning-bg text-warning">
                      <Pencil className="h-[18px] w-[18px]" aria-hidden="true" />
                    </span>
                    <button type="button" onClick={() => abrir(concepto)} className="min-w-0 text-left">
                      <span className="block truncate font-medium">{nombre}</span>
                      <span className="block text-[13px] text-muted-foreground">{v.texto}</span>
                    </button>
                    <Button type="button" variant="secondary" className="h-10 rounded-full" onClick={() => abrir(concepto)}
                            aria-label={`Cargar el monto de ${nombre}`}>Cargar</Button>
                  </div>
                );
              })}
            </div>
          </>}

          {fijosPagados.length > 0 && <>
            <button type="button" onClick={() => setVerPagados((v) => !v)} aria-expanded={verPagados}
                    className="mx-2 mt-5 mb-2 flex h-8 items-center gap-1.5 text-[13px] font-semibold text-muted-foreground">
              Fijos pagados ({fijosPagados.length})
              <ChevronDown className={cn("h-4 w-4 transition-transform", verPagados && "rotate-180")} aria-hidden="true" />
            </button>
            {verPagados && (
              <div className={grupo}>
                {fijosPagados.map(([concepto, datos], i) => (
                  <button key={concepto} type="button" onClick={() => abrir(concepto)}
                          className={cn("flex h-13 w-full items-center gap-3 px-4 text-left", i > 0 && "border-t")}>
                    <Check className="h-[18px] w-[18px] text-success" aria-hidden="true" />
                    <span className="flex-1 truncate">{nombreDe(concepto, datos)}</span>
                    <span className="tabular-nums text-muted-foreground">
                      {fmtPesos(datos.corresponde)}
                      {datos.pagado > datos.corresponde + 0.5 && (
                        <span className="ml-1 text-xs text-success">(+{fmtPesos(datos.pagado - datos.corresponde)})</span>
                      )}
                    </span>
                  </button>
                ))}
              </div>
            )}
          </>}
        </>
      )}

      {datosAbierto && (
          <PanelHoja tituloId={tituloId} onCerrar={() => setAbierto(null)} bloqueado={pagando}
            pie={abiertoPorPagar ? (
              <Button type="button" className="h-12 flex-1 rounded-2xl" disabled={datoDudoso || pagando}
                      title={datoDudoso ? "Dato desactualizado -- reintentá antes de marcar el pago" : undefined}
                      aria-expanded={marcando === abierto} aria-controls={`marcar-pagado-form-${abierto}`}
                      onClick={() => setMarcando(marcando === abierto ? null : abierto)}>
                Marcar pagado
              </Button>
            ) : (
              <Button type="button" variant="secondary" className="h-12 flex-1 rounded-2xl" onClick={() => setAbierto(null)}>Listo</Button>
            )}>
            <div className="pr-12">
              <h2 id={tituloId} className="text-lg font-semibold">{nombreAbierto}</h2>
              <p className={cn("text-[13px] font-medium", abiertoSinMonto ? "text-warning" : vAbierto.tono)}>{vAbierto.texto}</p>
            </div>

            <div className="mt-5">
              {!datosAbierto.tarjeta && !catalogoAbierto && conceptosCargando ? (
                // Auditoría UX 13-dic-26: el catálogo llega aparte de /api/mis-pagos;
                // sin esto, un fijo sin monto mostraba "$0" sin campo para cargarlo.
                <p role="status" className="flex items-center gap-2 text-[13px] text-muted-foreground">
                  <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" /> Cargando el concepto…
                </p>
              ) : datosAbierto.tarjeta || !catalogoAbierto ? (
                <>
                  <div className="text-[13px] font-semibold text-muted-foreground">Monto de {mes}</div>
                  <div className="mt-1 text-2xl font-semibold tabular-nums">{fmtPesos(datosAbierto.corresponde)}</div>
                  {datosAbierto.tarjeta && <p className="text-[13px] text-muted-foreground">Sale del resumen de la tarjeta.</p>}
                </>
              ) : (
                <>
                  <Label htmlFor={`monto-mes-${abierto}`} className="text-[13px] font-semibold text-muted-foreground">Monto de {mes}</Label>
                  <div className="mt-2 flex gap-2">
                    <Input id={`monto-mes-${abierto}`} inputMode="decimal" value={montoMes} placeholder="Ej: 41200"
                           onChange={(e) => setMontoMes(e.target.value)} className="h-12 text-base tabular-nums" />
                    <Button type="button" variant="secondary" className="h-12 rounded-2xl" disabled={guardandoMonto}
                            onClick={() => guardarMonto(abierto, datosAbierto)}>
                      {guardandoMonto && <Loader2 className="h-4 w-4 animate-spin" />} Guardar monto
                    </Button>
                  </div>
                  {avisoHistorico && <p role="note" className="mt-2 text-xs text-warning">{avisoHistorico}</p>}
                  {montoError && <p role="alert" className="mt-2 text-xs text-destructive">{montoError}</p>}
                </>
              )}
              {datosAbierto.pagado > 0 && abiertoPorPagar && (
                <p className="mt-2 text-[13px] text-muted-foreground">
                  Pagaste {fmtPesos(datosAbierto.pagado)} · faltan {fmtPesos(datosAbierto.corresponde - datosAbierto.pagado)}
                </p>
              )}
            </div>

            <div id={`marcar-pagado-form-${abierto}`} hidden={marcando !== abierto}>
              {marcando === abierto && (
                <MarcarPagadoForm concepto={abierto} label={nombreAbierto} mes={mes}
                                  restante={datosAbierto.corresponde - datosAbierto.pagado}
                                  onGuardado={async () => { onPagoRegistrado(); await cargar(); setMarcando(null); }}
                                  onEnviando={setPagoEnVuelo}
                                  onCancelar={() => setMarcando(null)} />
              )}
            </div>

            <div className="mt-5 text-[13px] font-semibold text-muted-foreground">Pagos de este mes</div>
            {pagosAbierto.length ? (
              <ul className="mt-2 space-y-1.5">
                {pagosAbierto.map((p) => (
                  <li key={p.id} className="flex items-center gap-2.5 rounded-2xl px-3.5 py-2.5 text-sm ring-1 ring-foreground/[0.08]">
                    <Check className="h-4 w-4 text-success" aria-hidden="true" />
                    <span className="flex-1">{ddmm(p.fecha)}{p.nota ? ` · ${p.nota}` : ""}</span>
                    <span className="font-medium tabular-nums">{fmtPesos(p.monto)}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="mt-1 text-sm text-muted-foreground">Todavía no registraste ningún pago.</p>
            )}
            {pagosAbierto.length > 0 && <p className="mt-1.5 text-xs text-muted-foreground">Si cargaste un pago mal, deshacelo desde "Deshacer", al final de la pantalla.</p>}

            <div className="mt-5 flex items-center gap-2.5 rounded-2xl bg-muted/60 px-3.5 py-3">
              <CalendarClock className="h-[18px] w-[18px] text-muted-foreground" aria-hidden="true" />
              <span className="flex-1 text-sm">
                {catalogoAbierto
                  ? (catalogoAbierto.due_day != null
                    ? `Vence el día ${catalogoAbierto.due_day}${catalogoAbierto.ajustar_habil ? " (si cae fin de semana, el lunes)" : ""}`
                    : "Sin vencimiento asignado")
                  : (datosAbierto.vence ? `Vence el ${ddmm(datosAbierto.vence)}, según el resumen` : "Vencimiento: todavía sin resumen")}
              </span>
              {catalogoAbierto && (
                <Button type="button" variant="ghost" size="sm" aria-label={`Editar ${nombreAbierto}`} aria-expanded={editando === abierto}
                        onClick={() => { setEditando(editando === abierto ? null : abierto); setConfirmArchivar(null); }}>
                  Cambiar
                </Button>
              )}
            </div>
            {editando === abierto && catalogoAbierto && (
              <EditarConceptoForm catalogo={catalogoAbierto} mes={mes}
                                  onGuardado={() => { setEditando(null); onConceptosChange(); cargar(); }}
                                  onCancelar={() => setEditando(null)} />
            )}

            {catalogoAbierto && (confirmArchivar === abierto ? (
              <div className="mt-3 space-y-2 rounded-2xl border border-warning/40 bg-warning/10 p-3 text-sm">
                <div>¿Sacar "{catalogoAbierto.label}" del menú? Las cargas ya hechas quedan intactas.</div>
                {avisoHistorico && (
                  <div role="note" className="rounded-md border border-warning/40 bg-warning/10 p-2 text-xs">{avisoHistorico}</div>
                )}
                <div className="flex gap-2">
                  <Button size="sm" variant="destructive" onClick={() => archivarConcepto(abierto)} disabled={archivando}>Sacar</Button>
                  <Button size="sm" variant="outline" onClick={() => setConfirmArchivar(null)} disabled={archivando}>Cancelar</Button>
                </div>
                {archivarError && <div role="alert" className="text-xs text-destructive">{archivarError}</div>}
              </div>
            ) : (
              <Button type="button" variant="ghost" className="mx-auto mt-3 flex h-11 text-destructive" aria-label={`Archivar ${nombreAbierto}`}
                      onClick={() => { setConfirmArchivar(abierto); setEditando(null); setArchivarError(null); }}>
                Sacar del menú
              </Button>
            ))}
          </PanelHoja>
      )}
    </section>
  );
}

// Ingresos del mes (sueldo, aguinaldo...) en mosaicos, arriba de Tarjeta
// compartida (rediseño D, 12-dic-26). Tocar uno abre Carga manual con ese
// concepto, que es donde se cargan, renombran o archivan.
export function IngresosMes({ mes, conceptos = [], refreshSignal = 0, onElegir = () => {} }) {
  const ingresos = conceptos.filter((c) => c.bucket === "ingreso");
  const [cargados, setCargados] = useState({ mes: null, montos: {} });
  // Solo lo del mes elegido (auditoría Codex 12-dic-26): al cambiar de mes se
  // veían los importes del anterior hasta que llegaban los nuevos.
  const montos = cargados.mes === mes ? cargados.montos : {};
  const claves = ingresos.map((c) => c.concept).join("|");
  useEffect(() => {
    if (!mes || !claves) return;
    let vigente = true;
    Promise.all(claves.split("|").map((c) => api.estadoCargaManual(c, mes).then((r) => [c, r]).catch(() => [c, null])))
      .then((pares) => { if (vigente) setCargados({ mes, montos: Object.fromEntries(pares) }); });
    return () => { vigente = false; };
  }, [mes, claves, refreshSignal]);
  if (!ingresos.length) return null;
  return (
    <>
      <h3 className="mx-2 mt-5 mb-2 text-[13px] font-semibold text-muted-foreground">Ingresos del mes</h3>
      <div className="grid grid-cols-2 gap-2">
        {ingresos.map((c) => {
          const e = montos[c.concept];
          const cargado = e && !e.pendiente;
          return (
            <button key={c.concept} type="button" onClick={() => onElegir(c.concept)}
                    className="rounded-3xl bg-card p-3 text-left ring-1 ring-foreground/[0.06]">
              <span className="block truncate font-medium">{c.label}</span>
              <span className={cn("block text-[17px] font-semibold tabular-nums", cargado ? "text-success" : "text-warning")}>
                {e === undefined ? "…" : cargado ? fmtPesos(e.monto) : "Falta cargar"}
              </span>
            </button>
          );
        })}
      </div>
    </>
  );
}

const CONCEPTO_NUEVO = "__nuevo__";

// Movido acá desde CargarGasto.jsx (14-sep-26, pedido de Martin: "unificar
// todo en Mis Pagos, prácticamente no uso carga manual"). Editar/archivar
// un concepto FIJO ya existente se mudó de acá a cada fila de MisPagosCard
// (más directo -- ver EditarConceptoForm más arriba); esta card se quedó con
// cargar el monto de un mes, crear un concepto nuevo, y editar/archivar los
// de bucket INGRESO (sueldo, etc., que no aparecen en Mis Pagos y no
// tendrían dónde más editarse). Mes unificado con el selector de arriba
// (pedido de Martin, 14-sep-26): antes tenía su propio SelectMes
// independiente.
export function CargarManualCard({
  conceptoInicial = "sueldo", mes, conceptos = [], onConceptosChange = () => {}, onCargado = () => {},
}) {
  const avisoHistorico = avisoCambioDesdeMesActual(mes);
  const [concepto, setConcepto] = useState(conceptoInicial);
  const [monto, setMonto] = useState("");
  const [estado, setEstado] = useState(null);
  const [cargandoEstado, setCargandoEstado] = useState(false);
  const [existente, setExistente] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [nuevoNombre, setNuevoNombre] = useState("");
  const [nuevoBucket, setNuevoBucket] = useState("fijo");
  const [nuevoDiaVencimiento, setNuevoDiaVencimiento] = useState("");
  const [nuevoAjustarHabil, setNuevoAjustarHabil] = useState(false);
  const [renombrando, setRenombrando] = useState(false);
  const [nuevoLabel, setNuevoLabel] = useState("");
  const [confirmArchivar, setConfirmArchivar] = useState(false);
  const toast = useToast();
  // Mismo patrón que mesReqRef de MisPagosCard: cambiar de mes rápido no
  // debe permitir que una respuesta vieja pise el estado del mes actual.
  const cargaReqRef = useRef(0);

  // Auditoría UX 14-nov-26: "sueldo" fijo como default/fallback daba 404 si
  // ese concepto estaba archivado o la cuenta nunca lo tuvo. Solo se consulta
  // un concepto que existe en el catálogo, y si el elegido desaparece (se
  // archivó) se pasa al primero activo.
  const conceptoExiste = conceptos.some((c) => c.concept === concepto);
  useEffect(() => {
    if (concepto !== CONCEPTO_NUEVO && conceptos.length && !conceptos.some((c) => c.concept === concepto)) {
      queueMicrotask(() => setConcepto(conceptos[0].concept));
    }
  }, [conceptos, concepto]);
  const cargarEstado = useCallback((mesBuscado = mes) => {
    if (concepto === CONCEPTO_NUEVO || !conceptoExiste || !mesBuscado) return Promise.resolve();
    const idPedido = ++cargaReqRef.current;
    setCargandoEstado(true);
    return api.estadoCargaManual(concepto, mesBuscado)
      .then((r) => { if (cargaReqRef.current === idPedido) setEstado(r); })
      .catch((e) => { if (cargaReqRef.current === idPedido) setError(e.message); })
      .finally(() => { if (cargaReqRef.current === idPedido) setCargandoEstado(false); });
  }, [concepto, conceptoExiste, mes]);
  // queueMicrotask (mismo motivo que Dashboard.jsx): cargarEstado corre
  // sincrónico dentro del cuerpo del efecto, y setCargandoEstado(true) ahí
  // adentro dispararía un setState sincrónico en el mismo tick del render.
  useEffect(() => { queueMicrotask(() => cargarEstado()); }, [cargarEstado]);

  const conceptoActual = conceptos.find((c) => c.concept === concepto);
  const conceptoEsIngreso = conceptoActual?.bucket === "ingreso";

  const guardar = async (accion = null) => {
    setError(null);
    if (monto.trim() === "") { setError("Ingresá el monto."); return; }
    if (concepto !== CONCEPTO_NUEVO && !conceptoActual) { setError("Elegí un concepto."); return; }
    const montoNum = parseMontoArg(monto);
    if (!Number.isFinite(montoNum)) { setError("Ingresá un monto numérico válido."); return; }
    if (montoNum < 0) { setError("El monto no puede ser negativo."); return; }
    let dueDay = null;
    if (concepto === CONCEPTO_NUEVO && nuevoBucket === "fijo" && nuevoDiaVencimiento.trim() !== "") {
      const n = Number(nuevoDiaVencimiento);
      if (!Number.isInteger(n) || n < 1 || n > 31) {
        setError("El día de vencimiento debe ser un número entero entre 1 y 31.");
        return;
      }
      dueDay = n;
    }
    let conceptoAUsar = concepto;
    setBusy(true);
    try {
      if (concepto === CONCEPTO_NUEVO) {
        if (!nuevoNombre.trim()) { setError("Ingresá el nombre del concepto nuevo."); setBusy(false); return; }
        const creado = await api.crearConceptoCarga({
          concepto: nuevoNombre, label: nuevoNombre, bucket: nuevoBucket,
          due_day: dueDay, ajustar_habil: nuevoBucket === "fijo" ? nuevoAjustarHabil : false,
        });
        conceptoAUsar = creado.concepto;
        // Primero refrescar el catálogo: si se elige antes, el efecto de
        // "concepto inexistente" lo pisaría con el primero de la lista vieja.
        await onConceptosChange();
        setConcepto(conceptoAUsar);
      }
      const r = await api.cargarManual({ concepto: conceptoAUsar, mes, monto, accion });
      toast(`${r.concepto} cargado: ${fmtPesos(r.monto)} en ${r.mes}.`);
      if (r.advertencia) toast(r.advertencia, "warning");
      setMonto("");
      setExistente(null);
      setNuevoNombre("");
      setNuevoDiaVencimiento("");
      setNuevoAjustarHabil(false);
      cargarEstado();
      onCargado();
    } catch (e) {
      if (e.status === 409 && e.detail?.error === "carga_manual_existente") setExistente(e.detail.monto);
      else if (e.status === 409) setError("Ya existe un concepto con ese nombre.");
      else setError(e.message);
    } finally { setBusy(false); }
  };

  const guardarNombre = async () => {
    if (!nuevoLabel.trim()) return;
    setBusy(true);
    try {
      await api.editarConceptoCarga(concepto, { label: nuevoLabel.trim() });
      toast(`Concepto actualizado: ${nuevoLabel.trim()}.`);
      setRenombrando(false);
      await onConceptosChange();
    } catch (e) { setError(e.message); } finally { setBusy(false); }
  };

  const archivar = async () => {
    setBusy(true);
    try {
      await api.archivarConceptoCarga(concepto);
      toast(`Concepto archivado: ${conceptoActual?.label || nombreConcepto(concepto)}.`);
      setConfirmArchivar(false);
      await onConceptosChange();
    } catch (e) { setError(e.message); } finally { setBusy(false); }
  };

  return (
    <Card>
      <CardHeader><CardTitle>Carga manual</CardTitle><CardDescription>Cargar el monto del mes o sumar un concepto nuevo (ingreso o gasto fijo).</CardDescription></CardHeader>
      <CardContent className="space-y-3 max-w-lg">
        <div>
          <Label className="mb-1.5" htmlFor="carga-manual-concepto">Concepto</Label>
          <div className="flex gap-2">
            <Select value={concepto} onValueChange={(valor) => { setConcepto(valor); setMonto(""); setExistente(null); setEstado(null); setRenombrando(false); setConfirmArchivar(false); }}>
              <SelectTrigger id="carga-manual-concepto" className="w-full"><SelectValue placeholder="Elegí un concepto" /></SelectTrigger>
              <SelectContent>
                {conceptos.map((c) => <SelectItem key={c.concept} value={c.concept}>{c.label}</SelectItem>)}
                <SelectItem value={CONCEPTO_NUEVO}>+ Nuevo concepto...</SelectItem>
              </SelectContent>
            </Select>
            {/* Editar/archivar un FIJO ya existente vive en su fila de Mis
                Pagos (arriba) -- acá solo queda para INGRESO (sueldo, etc.),
                que Mis Pagos no muestra y no tendría otro lugar para esto. */}
            {conceptoEsIngreso && (
              <>
                <Button type="button" variant="outline" size="sm"
                        aria-label={`Editar ${nombreConcepto(conceptoActual.label)}`} aria-expanded={renombrando}
                        onClick={() => { setNuevoLabel(conceptoActual.label); setRenombrando((v) => !v); }}>
                  ✏️
                </Button>
                <Button type="button" variant="outline" size="sm"
                        aria-label={`Archivar ${nombreConcepto(conceptoActual.label)}`} aria-expanded={confirmArchivar}
                        onClick={() => setConfirmArchivar((v) => !v)}>
                  🗑️
                </Button>
              </>
            )}
          </div>
        </div>

        {renombrando && (
          <div className="flex gap-2">
            <Input value={nuevoLabel} onChange={(e) => setNuevoLabel(e.target.value)} aria-label="Nuevo nombre del concepto" placeholder="Nuevo nombre" />
            <Button size="sm" onClick={guardarNombre} disabled={busy}>Guardar nombre</Button>
          </div>
        )}
        {confirmArchivar && (
          <div className="rounded-lg border border-warning/40 bg-warning/10 p-3 text-sm space-y-2">
            <div>¿Sacar "{conceptoActual?.label}" del menú? Las cargas ya hechas quedan intactas.</div>
            {avisoHistorico && (
              <div role="note" className="rounded-md border border-warning/40 bg-warning/10 p-2 text-xs">
                {avisoHistorico}
              </div>
            )}
            <div className="flex gap-2"><Button size="sm" variant="destructive" onClick={archivar} disabled={busy}>Sacar</Button><Button size="sm" variant="outline" onClick={() => setConfirmArchivar(false)}>Cancelar</Button></div>
          </div>
        )}

        {concepto === CONCEPTO_NUEVO && (
          <div className="space-y-3">
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div><Label className="mb-1.5" htmlFor="carga-manual-nuevo-nombre">Nombre</Label><Input id="carga-manual-nuevo-nombre" value={nuevoNombre} onChange={(e) => setNuevoNombre(e.target.value)} placeholder="Ej: Reintegro Mati" /></div>
              <div>
                <Label className="mb-1.5" htmlFor="carga-manual-nuevo-bucket">Efecto en el saldo</Label>
                <Select value={nuevoBucket} onValueChange={setNuevoBucket}>
                  <SelectTrigger id="carga-manual-nuevo-bucket" className="w-full"><SelectValue /></SelectTrigger>
                  <SelectContent><SelectItem value="fijo">Gasto fijo (resta)</SelectItem><SelectItem value="ingreso">Ingreso (suma)</SelectItem></SelectContent>
                </Select>
              </div>
            </div>
            {nuevoBucket === "fijo" && (
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <Label className="mb-1.5" htmlFor="carga-manual-nuevo-dia">Día de vencimiento (opcional)</Label>
                  <Input id="carga-manual-nuevo-dia" value={nuevoDiaVencimiento} inputMode="numeric"
                         onChange={(e) => setNuevoDiaVencimiento(e.target.value)} placeholder="Ej: 10" />
                </div>
                {nuevoDiaVencimiento.trim() !== "" && (
                  <label className="flex items-center gap-2 self-end pb-2 text-xs text-muted-foreground">
                    <input type="checkbox" checked={nuevoAjustarHabil} onChange={(e) => setNuevoAjustarHabil(e.target.checked)} />
                    Si cae fin de semana, mover al próximo día hábil
                  </label>
                )}
              </div>
            )}
          </div>
        )}

        <div>
          <Label className="mb-1.5" htmlFor="carga-manual-monto">Monto</Label>
          <Input id="carga-manual-monto" value={monto} inputMode="decimal" onChange={(e) => setMonto(e.target.value)} placeholder="50000" />
        </div>
        {cargandoEstado && !estado && (
          <div className="flex items-center gap-2 text-sm text-muted-foreground"><Loader2 className="h-3.5 w-3.5 animate-spin" /> Consultando...</div>
        )}
        {estado && !estado.pendiente && <div className="text-sm text-muted-foreground">Ya cargado: {fmtPesos(estado.monto)}.</div>}
        {existente !== null ? <div className="rounded-lg border border-warning/40 bg-warning/10 p-3 text-sm space-y-2"><div>Ya hay {fmtPesos(existente)} cargados. ¿Qué querés hacer?</div><div className="flex flex-wrap gap-2"><Button size="sm" onClick={() => guardar("reemplazar")} disabled={busy}>Reemplazar</Button><Button size="sm" variant="outline" onClick={() => guardar("sumar")} disabled={busy}>Sumar</Button></div></div> : <Button onClick={() => guardar()} disabled={busy}>{busy && <Loader2 className="h-4 w-4 animate-spin" />} Guardar carga manual</Button>}
        {error && <div role="alert" className="text-sm text-destructive">{error}</div>}
      </CardContent>
    </Card>
  );
}

export function PagosWorkspace({ mes, onMesChange, mesesDisponibles, adicionales, loading, error }) {
  // Navegación desde "Hoy" (CargasManualesPendientesCard, DashboardParaHoy.jsx):
  // ?concepto=expensas preselecciona el concepto en CargarManualCard, igual
  // que antes hacía /cargar?concepto=... con CargarGastoTab.
  const conceptoPedido = new URLSearchParams(window.location.search).get("concepto");
  // Rediseño D (12-dic-26): Carga manual queda plegada detrás de "Agregar
  // gasto fijo o ingreso"; se abre sola si se llegó pidiendo un concepto
  // (Hoy -> "Cargar", Proyección -> "Ir a Mis Pagos") o al tocar un ingreso.
  const [cargaManual, setCargaManual] = useState(
    () => (conceptoPedido ? { abierta: true, concepto: conceptoPedido, n: 0 } : { abierta: false, concepto: "sueldo", n: 0 }));
  useEffect(() => {
    if (cargaManual.abierta && (conceptoPedido || cargaManual.n > 0)) {
      document.getElementById("carga-manual")?.scrollIntoView?.({ block: "start", behavior: "smooth" });
    }
  }, [cargaManual, conceptoPedido]);
  const abrirCargaManual = (concepto) => setCargaManual((c) => ({ abierta: true, concepto: concepto || c.concepto, n: c.n + 1 }));
  // Catálogo self-service levantado acá (14-sep-26, unificación de mes y
  // editar): lo comparten MisPagosCard (para saber qué filas son editables
  // y con qué due_day/ajustar_habil precargar el form) y CargarManualCard
  // (su selector de concepto) -- un solo fetch, un solo refresh tras
  // crear/renombrar/archivar en cualquiera de los dos.
  const toast = useToast();
  const [conceptos, setConceptos] = useState([]);
  const [conceptosCargando, setConceptosCargando] = useState(true);
  const cargarConceptos = useCallback(() => api.conceptosCarga().then(setConceptos)
    // Antes tragaba el error en silencio -- una falla transitoria dejaba el
    // catálogo en [] sin aviso, ocultando conceptos editables en Mis Pagos y
    // el selector de Carga manual (hallazgo real, auditoría UX 21-sep-26).
    .catch((e) => toast(`No pude cargar los conceptos de carga: ${e.message}`, "error"))
    .finally(() => setConceptosCargando(false)), [toast]);
  useEffect(() => { cargarConceptos(); }, [cargarConceptos]);
  // refreshSignal de DeshacerCard (18-sep-26, hallazgo real de Codex: sin
  // esto, si la pantalla ya estaba abierta al registrar un pago, la card
  // seguía mostrando el cambio anterior hasta navegar y volver).
  const [deshacerRefresh, setDeshacerRefresh] = useState(0);
  const [misPagosRefresh, setMisPagosRefresh] = useState(0);
  // Mismo contenido para todo perfil (9-sep-26, pedido de Martin): antes
  // esto bifurcaba por tiene_familia -- un usuario sin familia (Dani) veía
  // una pantalla de Pagos totalmente distinta (solo el ledger de Gastos
  // Compartidos, EstadoCard/RegistrarPagoCard, ver git history), sin Mis
  // Pagos ni Tarjeta compartida. El ledger de Gastos Compartidos ya tiene
  // su propia pantalla dedicada (/compartido, ver CompartidoCard.jsx, con
  // su propio "Liquidar" por relación) -- no correspondía duplicarlo acá.
  return <>
    <SelectMes value={mes} onValueChange={onMesChange} className="w-32" mesesDisponibles={mesesDisponibles} />
    <MisPagosCard mes={mes} conceptos={conceptos} conceptosCargando={conceptosCargando} onConceptosChange={cargarConceptos}
                  onPagoRegistrado={() => setDeshacerRefresh((v) => v + 1)} refreshSignal={misPagosRefresh} />
    <IngresosMes mes={mes} conceptos={conceptos} refreshSignal={misPagosRefresh} onElegir={abrirCargaManual} />
    <AdicionalesCard adicionales={adicionales} loading={loading} error={error} />
    <div id="carga-manual" className="scroll-mt-4">
      {cargaManual.abierta ? (
        <CargarManualCard key={`${mes}-${cargaManual.concepto}-${cargaManual.n}`} mes={mes} conceptoInicial={cargaManual.concepto}
                          conceptos={conceptos} onConceptosChange={cargarConceptos}
                          onCargado={() => { setMisPagosRefresh((v) => v + 1); setDeshacerRefresh((v) => v + 1); }} />
      ) : (
        <Button type="button" variant="outline" className="h-12 w-full rounded-2xl" onClick={() => abrirCargaManual()}>
          <Plus className="h-4 w-4" aria-hidden="true" /> Agregar gasto fijo o ingreso
        </Button>
      )}
    </div>
    {/* Hallazgo real, auditoría 18-sep: un pago con monto/fecha erróneos se
        corrige desde acá (registrar_pago_postgres empuja al stack de
        /deshacer). Al final desde el rediseño D (12-dic-26). */}
    <DeshacerCard refreshSignal={deshacerRefresh} />
  </>;
}
