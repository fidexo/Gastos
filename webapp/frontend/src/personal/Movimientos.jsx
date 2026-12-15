import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Card, CardContent } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { EmptyState } from "@/components/EmptyState";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Check, CheckCheck, ChevronLeft, ChevronRight, CreditCard, Mail, Pencil, Receipt, RotateCcw, Search, Trash2, X,
} from "lucide-react";
import { Link } from "react-router-dom";
import { api } from "@/lib/api";
import { useToast } from "@/components/toast-context";
import { categoryColor, fmtPesos } from "@/common/format";
import { mesActual, sumarMes } from "@/common/dates";
import { SelectMes } from "@/common/SelectMes";
import { fadeScrollRef } from "@/common/useFadeScrollX";
import { EditarMovimiento } from "./EditarMovimiento";
import {
  accionesDe, compartidoGuardado, deshacerTodo, diaCorto, esManual, esTarjeta, estaCompartido, etiquetaDia,
  iconoCategoria, pagosFijosComoFilas, parteCompartida, restaurar,
} from "./movimientosHelpers";

const FUENTES = [["todas", "Todo"], ["bot", "Manual"], ["tc", "Tarjeta"], ["mails", "Mails"], ["fijos", "Fijos"]];

const FILTROS = {
  compartidos: ["Compartidos", estaCompartido],
  sin_compartir: ["Sin compartir", (f) => !estaCompartido(f)],
  cuotas: ["Cuotas", (f) => f.en_cuotas],
};
const chip = (activo) =>
  `shrink-0 rounded-full border px-3 py-1 text-xs font-medium transition-colors ${
    activo ? "bg-foreground text-background border-transparent" : "border-border hover:bg-muted"}`;

const ICONO_FUENTE = "ml-auto mt-0.5 h-3 w-3 text-muted-foreground/70";

function FilaSkeleton() {
  return (
    <div className="flex items-center gap-3 py-3">
      <Skeleton className="h-9 w-9 rounded-full" />
      <div className="flex-1 space-y-1.5"><Skeleton className="h-4 w-2/3" /><Skeleton className="h-3 w-1/3" /></div>
      <Skeleton className="h-4 w-16" />
    </div>
  );
}

function FilaMovimiento({ fila, nombreDe, seleccionando, seleccionada, destacada, onTocar }) {
  const parte = parteCompartida(fila);
  const meta = [
    fila.categoria,
    esTarjeta(fila) && fila.fecha && diaCorto(fila.fecha),
    fila.en_cuotas && "en cuotas",
    estaCompartido(fila) && (fila.compartido_con
      ? `a ${nombreDe(fila.compartido_con)} le toca ${fmtPesos(parte)}`
      : "compartido, falta con quién"),
  ].filter(Boolean).join(" · ");
  return (
    <button
      type="button" onClick={onTocar} aria-pressed={seleccionando ? seleccionada : undefined}
      aria-label={`${seleccionando ? "Seleccionar" : "Editar"} ${fila.descripcion}, ${fmtPesos(fila.monto)}`}
      className={`flex w-full items-center gap-3 rounded-xl px-2 py-2.5 text-left transition-colors duration-700 hover:bg-muted/60 ${
        seleccionada ? "bg-primary/10" : destacada ? "bg-success/10" : ""}`}
    >
      <span className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-full ${
        seleccionada ? "bg-primary text-primary-foreground" : categoryColor(fila.categoria)}`}>
        {seleccionada ? <Check className="h-4 w-4" aria-hidden="true" /> : iconoCategoria(fila.categoria, { className: "h-4 w-4" })}
      </span>
      <span className="min-w-0 flex-1">
        <span className="block truncate text-sm font-medium">{fila.descripcion}</span>
        <span className="block line-clamp-2 text-xs text-muted-foreground">{meta}</span>
      </span>
      <span className="shrink-0 text-right">
        <span className={`block text-sm font-semibold tabular-nums ${fila.monto < 0 ? "text-success" : ""}`}>{fmtPesos(fila.monto)}</span>
        {esTarjeta(fila) ? <CreditCard className={ICONO_FUENTE} aria-hidden="true" />
          : fila.banco ? <Mail className={ICONO_FUENTE} aria-hidden="true" />
            : <Pencil className={ICONO_FUENTE} aria-hidden="true" />}
      </span>
    </button>
  );
}

function FilaFijo({ fila }) {
  return (
    <Link to="/pagos" aria-label={`${fila.descripcion}, ${fmtPesos(fila.monto)}, pagado en Mis Pagos`}
          className="flex w-full items-center gap-3 rounded-xl px-2 py-2.5 text-left hover:bg-muted/60">
      <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-muted">
        <Receipt className="h-4 w-4" aria-hidden="true" />
      </span>
      <span className="min-w-0 flex-1">
        <span className="block truncate text-sm font-medium">{fila.descripcion}</span>
        <span className="block line-clamp-2 text-xs text-muted-foreground">
          {["Pagado en Mis Pagos", fila.nota].filter(Boolean).join(" · ")}
        </span>
      </span>
      <span className="shrink-0 text-sm font-semibold tabular-nums">{fmtPesos(fila.monto)}</span>
    </Link>
  );
}

function FilaPapelera({ fila, onRestaurado, sinRestaurar = false }) {
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const onRestaurar = async () => {
    setBusy(true);
    try {
      await restaurar(fila);
      onRestaurado();
      toast(`"${fila.descripcion}" restaurado.`);
    } catch (e) {
      toast(`Error al restaurar: ${e.message}`, "error");
      setBusy(false);
    }
  };
  return (
    <div className="flex items-center gap-3 py-2.5 border-b last:border-0">
      <div className="flex-1 min-w-0">
        <div className="font-medium text-sm">{fila.descripcion}</div>
        <div className="text-xs text-muted-foreground mt-0.5 flex items-center gap-1.5 flex-wrap">
          <Badge variant="secondary">{esManual(fila) ? "Manual" : esTarjeta(fila) ? "Tarjeta" : `Mails (${fila.banco})`}</Badge>
          <span className={`px-2 py-0.5 rounded-full font-medium ${categoryColor(fila.categoria)}`}>{fila.categoria}</span>
          {fila.eliminado_en && <span className="text-[0.65rem] text-muted-foreground/70">Eliminado {fila.eliminado_en}</span>}
        </div>
      </div>
      <span className={`font-semibold text-sm shrink-0 ${fila.monto < 0 ? "text-success" : ""}`}>{fmtPesos(fila.monto)}</span>
      {!sinRestaurar && <Button size="icon-sm" variant="ghost" onClick={onRestaurar} disabled={busy} aria-label="Restaurar"><RotateCcw className="h-3.5 w-3.5" /></Button>}
    </div>
  );
}

// Mails y cargas manuales van por día; los consumos de Tarjeta, por tarjeta
// (los importados del PDF antes del 8-dic-26 no tienen día guardado).
function agrupar(filas) {
  const dias = new Map();
  const tarjetas = new Map();
  for (const f of filas) {
    const [mapa, clave] = esTarjeta(f) ? [tarjetas, f.medio || "Tarjeta"] : [dias, f.fecha || ""];
    if (!mapa.has(clave)) mapa.set(clave, []);
    mapa.get(clave).push(f);
  }
  const porFecha = (a, b) => (b.fecha || "").localeCompare(a.fecha || "");
  const grupos = [...dias.entries()]
    .sort(([a], [b]) => (!a ? 1 : !b ? -1 : b.localeCompare(a)))
    .map(([dia, filasDia]) => ({ clave: `d-${dia}`, titulo: dia ? etiquetaDia(dia) : "Sin día", filas: filasDia }));
  for (const [tarjeta, filasTarjeta] of [...tarjetas.entries()].sort(([a], [b]) => a.localeCompare(b))) {
    grupos.push({ clave: `t-${tarjeta}`, titulo: `Resumen ${tarjeta}`, tarjeta: true, filas: [...filasTarjeta].sort(porFecha) });
  }
  return grupos;
}

export default function MovimientosTab() {
  const [mes, setMes] = useState(() => localStorage.getItem("fincheck-movimientos-mes") || mesActual());
  // Siempre abre en "Todo" (decisión de Martin, 8-dic-26); antes recordaba la fuente.
  const [fuente, setFuente] = useState("todas");
  const [filtro, setFiltro] = useState(null);
  const [filas, setFilas] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [busqueda, setBusqueda] = useState(() => localStorage.getItem("fincheck-movimientos-busqueda") || "");
  const [buscando, setBuscando] = useState(() => Boolean(localStorage.getItem("fincheck-movimientos-busqueda")));
  const [busquedaHistorica, setBusquedaHistorica] = useState(false);
  const [resumenHistorico, setResumenHistorico] = useState(null);
  const [categorias, setCategorias] = useState([]);
  const [errorCategorias, setErrorCategorias] = useState(null);
  const [relaciones, setRelaciones] = useState([]);
  const [mesesDisponibles, setMesesDisponibles] = useState(null);
  const [editando, setEditando] = useState(null);
  const [seleccion, setSeleccion] = useState(null); // Set de ids, o null fuera del modo selección
  const [aplicando, setAplicando] = useState(false);
  const [destacada, setDestacada] = useState(null);
  const reqRef = useRef(0);
  const errorRef = useRef(null);
  const enfocarErrorRef = useRef(false);
  const reintentarRef = useRef(() => {});
  const destacadaTimer = useRef(null);
  const toast = useToast();
  useEffect(() => () => clearTimeout(destacadaTimer.current), []);

  const cargarCategorias = useCallback(() => {
    setErrorCategorias(null);
    api.categorias()
      .then((r) => { setCategorias(r.categorias); setErrorCategorias(null); })
      .catch(() => setErrorCategorias("No se pudieron cargar las categorías; reintentá."));
  }, []);

  const pedir = (mesBuscado, fuenteBuscada) => (
    fuenteBuscada === "todas" ? api.buscarMovimientos({ mes: mesBuscado, fuente: "todas" }).then((r) => r.resultados)
      : fuenteBuscada === "tc" ? api.listarGastosTC(mesBuscado)
        : fuenteBuscada === "mails" ? api.listarMails(mesBuscado)
          : fuenteBuscada === "fijos" ? api.misPagos(mesBuscado).then(pagosFijosComoFilas)
            : fuenteBuscada === "papelera" ? api.listarPapelera() : api.listarGastos(mesBuscado));

  // `silencioso` (después de guardar): refresca sin vaciar la lista, para no
  // perder el lugar en pantalla.
  const cargar = async (mesBuscado = mes, fuenteBuscada = fuente, { enfocarError = false, silencioso = false } = {}) => {
    const idPedido = ++reqRef.current;
    enfocarErrorRef.current = enfocarError;
    reintentarRef.current = () => cargar(mesBuscado, fuenteBuscada, { enfocarError: true });
    if (!silencioso) {
      setLoading(true);
      setFilas([]);
    }
    setError(null);
    setBusquedaHistorica(false);
    setResumenHistorico(null);
    try {
      const data = await pedir(mesBuscado, fuenteBuscada);
      if (reqRef.current === idPedido) setFilas(data);
    } catch (e) {
      if (reqRef.current === idPedido) setError(e.message);
    } finally {
      if (reqRef.current === idPedido) setLoading(false);
    }
  };

  const buscarEnHistorial = async (enfocarError = false) => {
    const texto = busqueda.trim();
    reintentarRef.current = () => buscarEnHistorial(true);
    if (texto.length < 2) {
      enfocarErrorRef.current = enfocarError;
      setError("Escribí al menos 2 caracteres para buscar en todo el historial.");
      return;
    }
    const idPedido = ++reqRef.current;
    enfocarErrorRef.current = enfocarError;
    setLoading(true);
    setError(null);
    setFilas([]);
    try {
      const resultado = await api.buscarMovimientos({ texto, fuente: "todas" });
      if (reqRef.current !== idPedido) return;
      setFilas(resultado.resultados);
      setResumenHistorico(resultado);
      setBusquedaHistorica(true);
    } catch (e) {
      if (reqRef.current === idPedido) setError(e.message);
    } finally {
      if (reqRef.current === idPedido) setLoading(false);
    }
  };

  useEffect(() => {
    if (!error || !enfocarErrorRef.current) return;
    enfocarErrorRef.current = false;
    errorRef.current?.focus();
  }, [error]);

  useEffect(() => {
    const idPedido = ++reqRef.current;
    // Drill-down desde Dashboard (categoría exacta, bug real 26-oct-26) o
    // búsqueda histórica pedida por otra pantalla.
    const autoCategoria = localStorage.getItem("fincheck-movimientos-categoria-auto") === "1" && busqueda.trim().length >= 1;
    if (autoCategoria) localStorage.removeItem("fincheck-movimientos-categoria-auto");
    const autoHistorico = !autoCategoria
      && localStorage.getItem("fincheck-movimientos-busqueda-auto") === "1" && busqueda.trim().length >= 2;
    if (autoHistorico) localStorage.removeItem("fincheck-movimientos-busqueda-auto");
    const inicial = autoCategoria ? api.buscarMovimientos({ categoria: busqueda.trim(), fuente: "todas" })
      : autoHistorico ? api.buscarMovimientos({ texto: busqueda.trim(), fuente: "todas" })
        : pedir(mes, fuente);
    inicial
      .then((data) => {
        if (reqRef.current !== idPedido) return;
        if (autoCategoria || autoHistorico) {
          setFilas(data.resultados);
          setResumenHistorico(data);
          setBusquedaHistorica(true);
        } else {
          setFilas(data);
        }
      })
      .catch((e) => {
        if (reqRef.current !== idPedido) return;
        reintentarRef.current = autoHistorico ? () => buscarEnHistorial(true) : () => cargar(mes, fuente, { enfocarError: true });
        setError(e.message);
      })
      .finally(() => { if (reqRef.current === idPedido) setLoading(false); });
    api.categorias().then((r) => setCategorias(r.categorias))
      .catch(() => setErrorCategorias("No se pudieron cargar las categorías; reintentá."));
    api.ledgerRelaciones().then((r) => setRelaciones(r.relaciones || [])).catch(() => setRelaciones([]));
    api.mesesDisponibles().then((r) => setMesesDisponibles(r.meses || [])).catch(() => setMesesDisponibles(null));
    // Solo al montar: después cada acción (mes, fuente, búsqueda) pide lo suyo.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => { localStorage.setItem("fincheck-movimientos-mes", mes); }, [mes]);
  useEffect(() => { localStorage.setItem("fincheck-movimientos-busqueda", busqueda); }, [busqueda]);

  const nombreDe = (userId) => {
    const r = relaciones.find((x) => (x.user_id || x.id) === userId);
    return r?.first_name || r?.full_name || r?.nombre || "otra persona";
  };

  const irA = (nuevoMes) => { setMes(nuevoMes); cargar(nuevoMes); };
  const cambiarFuente = (nueva) => { setFuente(nueva); setSeleccion(null); cargar(mes, nueva); };
  const refrescar = () => (busquedaHistorica ? buscarEnHistorial() : cargar(mes, fuente, { silencioso: true }));

  const destacar = (id) => {
    setDestacada(id);
    clearTimeout(destacadaTimer.current);
    destacadaTimer.current = setTimeout(() => setDestacada(null), 700);
  };

  const enPapelera = fuente === "papelera";
  const principales = useMemo(() => filas.filter((f) => !f.reemplazado_por_resumen), [filas]);
  const visibles = useMemo(() => {
    const q = busqueda.trim().toLowerCase();
    return principales.filter((f) => (!q || f.descripcion.toLowerCase().includes(q) || f.categoria.toLowerCase().includes(q))
      && (enPapelera || !filtro || FILTROS[filtro][1](f)));
  }, [principales, busqueda, filtro, enPapelera]);
  const reemplazados = useMemo(() => filas.filter((f) => f.reemplazado_por_resumen), [filas]);
  const grupos = useMemo(() => agrupar(visibles), [visibles]);

  const total = busquedaHistorica && resumenHistorico
    ? Number(resumenHistorico.total || 0)
    : principales.reduce((acc, f) => acc + Number(f.monto || 0), 0);
  const parteOtros = principales.reduce((acc, f) => acc + parteCompartida(f), 0);

  const guardado = (fila, deshacer, recargar) => {
    setEditando(null);
    refrescar();
    destacar(fila.fila);
    if (!deshacer) return;
    toast(recargar ? `"${fila.descripcion}" pasó a otro mes.` : "Guardado", "success", {
      label: "Deshacer",
      onClick: async () => {
        const fallas = await deshacer();
        refrescar();
        if (fallas.length) toast(`No se pudo deshacer todo: ${fallas.join("; ")}`, "error");
      },
    });
  };

  const eliminar = async (fila) => {
    setEditando(null);
    try {
      await accionesDe(fila).eliminar(fila.fila);
      refrescar();
      toast(`"${fila.descripcion}" eliminado.`, "success", {
        label: "Deshacer",
        onClick: async () => {
          try { await restaurar(fila); refrescar(); } catch (e) { toast(`No se pudo restaurar: ${e.message}`, "error"); }
        },
      });
    } catch (e) {
      toast(`Error al eliminar: ${e.message}`, "error");
    }
  };

  // Selección múltiple: aplica a cada fila con los mismos endpoints que el
  // panel; lo que falla (ej. mes cerrado) se informa y el resto queda hecho.
  const aplicarALaSeleccion = async (etiqueta, hacer, deshacer) => {
    const elegidas = principales.filter((f) => seleccion.has(f.fila));
    setAplicando(true);
    const hechas = [];
    const fallas = [];
    for (const f of elegidas) {
      try { await hacer(f); hechas.push(f); } catch (e) { fallas.push(`${f.descripcion}: ${e.message}`); }
    }
    setAplicando(false);
    setSeleccion(null);
    refrescar();
    if (hechas.length) {
      toast(`${etiqueta} · ${hechas.length} movimiento${hechas.length !== 1 ? "s" : ""}`, "success", {
        label: "Deshacer",
        onClick: async () => {
          const fallas = await deshacerTodo(hechas.map((f) => async () => {
            try { await deshacer(f); } catch (e) { throw new Error(`${f.descripcion}: ${e.message}`); }
          }));
          refrescar();
          if (fallas.length) toast(`No se pudieron deshacer ${fallas.length}: ${fallas.join("; ")}`, "error");
        },
      });
    }
    if (fallas.length) toast(`No se pudieron cambiar ${fallas.length}: ${fallas.join("; ")}`, "error");
  };

  const categorizarSeleccion = (categoria) => aplicarALaSeleccion(
    `Categoría: ${categoria}`,
    (f) => (f.categoria === categoria ? Promise.resolve() : accionesDe(f).modificar(f.fila, "categoria", categoria)),
    (f) => accionesDe(f).modificar(f.fila, "categoria", f.categoria),
  );
  const compartirSeleccion = (userId) => aplicarALaSeleccion(
    userId ? `Compartido con ${nombreDe(userId)}` : "Sin compartir",
    (f) => accionesDe(f).compartir(f.fila, userId
      ? { compartido: true, compartido_con: userId, compartido_tipo: "%", compartido_valor: 50 }
      : { compartido: false }),
    (f) => accionesDe(f).compartir(f.fila, compartidoGuardado(f)),
  );

  const tocarFila = (f) => {
    if (!seleccion) return setEditando(f);
    const nueva = new Set(seleccion);
    if (nueva.has(f.fila)) nueva.delete(f.fila); else nueva.add(f.fila);
    setSeleccion(nueva);
  };

  const elegidas = seleccion ? principales.filter((f) => seleccion.has(f.fila)) : [];

  return (
    <Card>
      <CardContent className="pt-5">
        <div className="flex items-center gap-1">
          {busquedaHistorica ? (
            <Button variant="outline" size="sm" onClick={() => cargar(mes, fuente)}>Volver a {mes}</Button>
          ) : enPapelera ? (
            <h2 className="text-lg font-semibold">Papelera</h2>
          ) : (
            <>
              <Button size="icon-xs" variant="ghost" onClick={() => irA(sumarMes(mes, -1))} aria-label="Mes anterior"><ChevronLeft className="h-4 w-4" /></Button>
              <SelectMes value={mes} onValueChange={irA} className="h-9 w-26 shrink-0 border-0 pl-2 pr-1.5 text-base font-semibold shadow-none" mesesDisponibles={mesesDisponibles} />
              <Button size="icon-xs" variant="ghost" onClick={() => irA(sumarMes(mes, 1))} aria-label="Mes siguiente"><ChevronRight className="h-4 w-4" /></Button>
            </>
          )}
          <div className="ml-auto flex shrink-0">
            <Button size="icon-sm" variant={buscando ? "secondary" : "ghost"} aria-label="Buscar" aria-pressed={buscando}
                    onClick={() => { if (buscando) setBusqueda(""); setBuscando(!buscando); }}>
              <Search className="h-4 w-4" />
            </Button>
            {/* Fijos son de solo lectura (FilaFijo): no hay nada que seleccionar. */}
            {!enPapelera && fuente !== "fijos" && (
              <Button size="icon-sm" variant={seleccion ? "secondary" : "ghost"} aria-label="Seleccionar varios" aria-pressed={Boolean(seleccion)}
                      onClick={() => setSeleccion(seleccion ? null : new Set())}>
                <CheckCheck className="h-4 w-4" />
              </Button>
            )}
            <Button size="icon-sm" variant={enPapelera ? "secondary" : "ghost"} aria-label="Ver papelera" aria-pressed={enPapelera}
                    onClick={() => cambiarFuente(enPapelera ? "todas" : "papelera")}>
              <Trash2 className="h-4 w-4" />
            </Button>
          </div>
        </div>

        {buscando && (
          <div className="mt-2 flex gap-2">
            <div className="relative flex-1">
              <Input value={busqueda} onChange={(e) => setBusqueda(e.target.value)} autoFocus
                     placeholder="Rappi, Coto, Hogar…" aria-label="Filtrar por descripción o categoría" className="pr-9" />
              {busqueda && (
                <button type="button" aria-label="Limpiar filtro" className="absolute right-3 top-1/2 -translate-y-1/2 text-muted-foreground"
                        onClick={() => { setBusqueda(""); if (busquedaHistorica) cargar(mes, fuente); }}>
                  <X className="h-4 w-4" />
                </button>
              )}
            </div>
            <Button variant="outline" onClick={() => buscarEnHistorial()} disabled={loading || busqueda.trim().length < 2 || enPapelera}>
              Buscar en todo
            </Button>
          </div>
        )}

        {!enPapelera && !busquedaHistorica && (
          <dl className="mt-3 grid grid-cols-3 gap-2">
            {[["Gastaste", total], ["Tu parte", total - parteOtros], ["Parte de otros", parteOtros]].map(([t, v]) => (
              <div key={t} className="rounded-lg bg-muted/50 px-2.5 py-2">
                <dt className="text-[0.7rem] text-muted-foreground">{t}</dt>
                <dd className="text-sm font-semibold tabular-nums">{fmtPesos(v)}</dd>
              </div>
            ))}
          </dl>
        )}

        {!enPapelera && (
          <div ref={fadeScrollRef} className="fade-scroll-x mt-3 flex gap-1.5 overflow-x-auto pb-1" role="group" aria-label="Filtros">
            {FUENTES.map(([valor, etiqueta]) => (
              <button key={valor} type="button" className={chip(fuente === valor)} aria-pressed={fuente === valor}
                      onClick={() => cambiarFuente(valor)}>{etiqueta}</button>
            ))}
            <span className="mx-1 w-px shrink-0 bg-border" aria-hidden="true" />
            {Object.entries(FILTROS).map(([clave, [etiqueta]]) => (
              <button key={clave} type="button" className={chip(filtro === clave)} aria-pressed={filtro === clave}
                      onClick={() => setFiltro(filtro === clave ? null : clave)}>{etiqueta}</button>
            ))}
          </div>
        )}

        {error && (
          <div ref={errorRef} role="alert" tabIndex={-1} className="mt-3 flex items-center justify-between gap-2 text-sm text-destructive outline-none">
            <span>{error}</span>
            <Button variant="outline" size="sm" onClick={() => reintentarRef.current()}>Reintentar</Button>
          </div>
        )}
        {errorCategorias && (
          <div role="alert" className="mt-3 flex items-center justify-between gap-2 text-sm text-destructive">
            <span>{errorCategorias}</span>
            <Button variant="outline" size="sm" onClick={cargarCategorias}>Reintentar</Button>
          </div>
        )}

        {(enPapelera || busquedaHistorica) && principales.length > 0 && (
          <div className="mt-3 flex justify-between px-1 text-sm text-muted-foreground">
            <span>{busquedaHistorica ? resumenHistorico?.cantidad : principales.length} movimiento{(busquedaHistorica ? resumenHistorico?.cantidad : principales.length) !== 1 ? "s" : ""}</span>
            <span className="font-semibold text-foreground">{fmtPesos(total)}</span>
          </div>
        )}
        {resumenHistorico?.truncado && <div className="mt-2 text-xs text-warning">Mostrando los primeros 200 resultados; el total incluye todas las coincidencias.</div>}

        <div className={seleccion ? "mt-2 pb-40" : "mt-2"}>
          {loading && filas.length === 0 && Array.from({ length: 5 }).map((_, i) => <FilaSkeleton key={i} />)}
          {enPapelera
            ? visibles.map((f) => <FilaPapelera key={`${f.hoja}-${f.fila}`} fila={f} onRestaurado={() => cargar(mes, fuente)} />)
            : grupos.map((g) => (
              <section key={g.clave} aria-label={g.titulo}>
                <div className="flex justify-between px-2 pt-3 pb-1 text-xs text-muted-foreground">
                  <span className="flex items-center gap-1.5">
                    {g.tarjeta && <CreditCard className="h-3 w-3" aria-hidden="true" />}{g.titulo}
                    {g.tarjeta && ` · ${g.filas.length} consumo${g.filas.length !== 1 ? "s" : ""}`}
                  </span>
                  <span className="tabular-nums">{fmtPesos(g.filas.reduce((a, f) => a + Number(f.monto || 0), 0))}</span>
                </div>
                {g.filas.map((f) => f.fijo ? <FilaFijo key={f.fila} fila={f} /> : (
                  <FilaMovimiento key={`${f.hoja}-${f.fila}`} fila={f} nombreDe={nombreDe}
                                  seleccionando={Boolean(seleccion)} seleccionada={Boolean(seleccion?.has(f.fila))}
                                  destacada={destacada === f.fila} onTocar={() => tocarFila(f)} />
                ))}
              </section>
            ))}
          {!loading && !error && principales.length === 0 && (
            <EmptyState icon={CreditCard} title={busquedaHistorica ? "Sin resultados" : "Sin movimientos"}
                        description={busquedaHistorica ? `No encontré “${busqueda.trim()}” en el historial.`
                          : enPapelera ? "No hay nada eliminado." : `No hay nada cargado para ${mes}.`} />
          )}
          {!loading && principales.length > 0 && visibles.length === 0 && (
            <EmptyState icon={Search} title="Sin resultados" description="Nada coincide con el filtro." />
          )}
          {reemplazados.length > 0 && (
            <details className="mt-3 rounded-xl border border-border p-3 text-sm">
              <summary className="cursor-pointer eyebrow">Reemplazados por el resumen ({reemplazados.length})</summary>
              <p className="mt-2 text-xs text-muted-foreground">
                Mails que el PDF del resumen reemplazó por su consumo de Tarjeta. Ya están contados ahí, así que no se restauran: cualquier cambio hacelo sobre el consumo de Tarjeta.
              </p>
              <div className="mt-1">
                {reemplazados.map((f) => <FilaPapelera key={`${f.hoja}-${f.fila}`} fila={f} sinRestaurar onRestaurado={() => cargar(mes, fuente)} />)}
              </div>
            </details>
          )}
        </div>

        {seleccion && (
          <div className="fixed inset-x-3 bottom-20 z-40 mx-auto max-w-md rounded-xl border border-border bg-card p-3 shadow-lg">
            <div className="flex items-center justify-between text-sm">
              <span>{elegidas.length ? `${elegidas.length} seleccionado${elegidas.length !== 1 ? "s" : ""} · ${fmtPesos(elegidas.reduce((a, f) => a + Number(f.monto || 0), 0))}` : "Tocá los movimientos a cambiar"}</span>
              <Button size="sm" variant="ghost" onClick={() => setSeleccion(null)}>Listo</Button>
            </div>
            {elegidas.length > 0 && (
              <>
                <div className="mt-2 flex gap-1.5 overflow-x-auto pb-1" role="group" aria-label="Poner categoría">
                  {categorias.map((c) => (
                    <button key={c} type="button" className={chip(false)} disabled={aplicando} onClick={() => categorizarSeleccion(c)}>{c}</button>
                  ))}
                </div>
                <div className="mt-1 flex gap-1.5 overflow-x-auto pb-1" role="group" aria-label="Compartir">
                  {relaciones.map((r) => (
                    <button key={r.user_id || r.id} type="button" className={chip(false)} disabled={aplicando}
                            onClick={() => compartirSeleccion(r.user_id || r.id)}>{r.first_name || r.nombre} 50%</button>
                  ))}
                  <button type="button" className={chip(false)} disabled={aplicando} onClick={() => compartirSeleccion(null)}>No compartir</button>
                </div>
              </>
            )}
          </div>
        )}
      </CardContent>

      {editando && (
        <EditarMovimiento fila={editando} mes={mes} categorias={categorias} relaciones={relaciones} nombreDe={nombreDe}
                          onCerrar={() => setEditando(null)} onGuardado={guardado} onEliminar={eliminar}
                          onRefrescar={refrescar} />
      )}
    </Card>
  );
}
