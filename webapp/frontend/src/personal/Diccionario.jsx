import { useEffect, useMemo, useRef, useState } from "react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Popover, PopoverContent, PopoverDescription, PopoverHeader, PopoverTitle, PopoverTrigger } from "@/components/ui/popover";
import { ConfirmDialog } from "@/components/ConfirmDialog";
import { EmptyState } from "@/components/EmptyState";
import { ArrowLeft, BookOpen, Check, ChevronRight, Loader2, Plus, Search, Trash2 } from "lucide-react";
import { api } from "@/lib/api";
import { useToast } from "@/components/toast-context";
import { categoryColor } from "@/common/format";

// ─────────────────────────────────────────────────────────────────────────────
// DICCIONARIO DE CLASIFICACIÓN
// ─────────────────────────────────────────────────────────────────────────────

function FilaPalabra({ item, categorias, onGuardado, onEliminado, onRestaurada }) {
  const [editando, setEditando] = useState(false);
  const [categoria, setCategoria] = useState(item.categoria);
  const [busy, setBusy] = useState(false);
  const [confirmando, setConfirmando] = useState(false);
  const toast = useToast();
  // Distingue "el Select se cerró porque se eligió una categoría" de "se
  // cerró por Escape/click afuera sin elegir nada" -- un ref (no state)
  // porque Radix dispara onOpenChange(false) casi en el mismo tick que
  // onValueChange, antes de que un setBusy(true) por setState llegue a
  // re-renderizar (hallazgo real, auditoría 18-sep: cancelar sin elegir
  // dejaba la fila trabada mostrando el <Select> crudo para siempre).
  const guardandoRef = useRef(false);

  const guardar = async (nuevaCategoria) => {
    guardandoRef.current = true;
    setBusy(true);
    try {
      await api.modificarPalabra(item.palabra, nuevaCategoria);
      setCategoria(nuevaCategoria);
      setEditando(false);
      onGuardado?.();
      // La fila sale de la categoría abierta al recargar: sin aviso parecía borrada.
      toast(`"${item.palabra}" ahora está en ${nuevaCategoria}.`, "success");
    } catch (e) {
      toast(`Error al modificar: ${e.message}`, "error");
    } finally {
      setBusy(false);
      guardandoRef.current = false;
    }
  };

  const borrar = async () => {
    setConfirmando(false);
    setBusy(true);
    try {
      await api.eliminarPalabra(item.palabra);
      onEliminado?.();
      toast(`"${item.palabra}" eliminada del diccionario.`, "success", {
        label: "Deshacer",
        onClick: async () => {
          try {
            await api.restaurarPalabra(item.palabra);
            onRestaurada?.();
            toast(`"${item.palabra}" restaurada.`, "success");
          } catch (e) {
            toast(`No se pudo deshacer: ${e.message}`, "error");
          }
        },
      });
    } catch (e) {
      toast(`Error al eliminar: ${e.message}`, "error");
    } finally {
      // Si la recarga posterior falla la fila sigue visible: no dejarla muerta.
      setBusy(false);
    }
  };

  return (
    <div className="flex items-center gap-2 sm:gap-3 py-2 px-2 -mx-2 rounded-xl border-b last:border-0 text-sm hover:bg-muted/50 transition-colors">
      <div className="flex-1 min-w-0 truncate font-medium">{item.palabra}</div>
      <div className="w-28 sm:w-40 shrink-0">
        {editando ? (
          <Select
            value={categoria}
            onValueChange={guardar}
            disabled={busy}
            onOpenChange={(open) => { if (!open && !guardandoRef.current) setEditando(false); }}
          >
            {/* h-11 (44px, no h-7): mínimo táctil del proyecto, mismo que
                Input/Button "default" (hallazgo real, auditoría 18-sep). */}
            <SelectTrigger className="w-full h-11" aria-label={`Cambiar categoría de ${item.palabra}`}><SelectValue /></SelectTrigger>
            <SelectContent>
              {/* Categoría archivada: sigue siendo el valor actual de la palabra,
                  sin esta opción el Select quedaba en blanco. */}
              {!categorias.includes(item.categoria) && (
                <SelectItem value={item.categoria} disabled>{item.categoria} (archivada)</SelectItem>
              )}
              {categorias.map((c) => <SelectItem key={c} value={c}>{c}</SelectItem>)}
            </SelectContent>
          </Select>
        ) : (
          <button
            type="button"
            onClick={() => setEditando(true)}
            // min-h-11 (44px, hallazgo real 18-sep): py-1.5 solo llegaba a
            // ~32px de alto -- es la ÚNICA forma de editar la categoría de
            // una palabra, difícil de tocar bien en un iPhone.
            className={`text-left truncate w-full min-h-11 flex items-center px-2 py-1.5 rounded-full font-medium hover:opacity-80 ${categoryColor(categoria)}`}
          >
            {categoria}
          </button>
        )}
      </div>
      <div className="w-8 sm:w-12 text-xs text-muted-foreground text-right shrink-0">{item.veces_usada}x</div>
      <Button size="icon" variant="ghost" onClick={() => setConfirmando(true)} disabled={busy} className="shrink-0" aria-label={`Eliminar ${item.palabra}`}>
        <Trash2 className="h-3.5 w-3.5 text-destructive" />
      </Button>

      <ConfirmDialog
        open={confirmando}
        title="Eliminar palabra"
        description={`¿Eliminar "${item.palabra}" del diccionario?`}
        confirmLabel="Eliminar"
        danger
        onConfirm={borrar}
        onCancel={() => setConfirmando(false)}
      />
    </div>
  );
}

export default function DiccionarioTab() {
  const [categorias, setCategorias] = useState([]);
  const [palabras, setPalabras] = useState(null);
  const [error, setError] = useState(null);
  const [categoriaActiva, setCategoriaActiva] = useState(null);
  const [busqueda, setBusqueda] = useState("");
  const [busquedaGlobal, setBusquedaGlobal] = useState("");
  const [nuevaPalabra, setNuevaPalabra] = useState("");
  const [agregando, setAgregando] = useState(false);
  // Popover Form (cult-ui.com, adaptado): en vez de un formulario siempre
  // visible ocupando lugar arriba de la lista, un trigger chico que abre un
  // popover con el input -- al guardar, el propio popover pasa a un estado
  // de éxito breve y se cierra solo (sin Toast redundante, la animación ya
  // es la confirmación).
  const [agregarAbierto, setAgregarAbierto] = useState(false);
  const [agregadoOk, setAgregadoOk] = useState(false);
  // Mismo patrón que reqRef en Movimientos.jsx: identifica CUÁL apertura del
  // popover generó un agregar() en curso -- cerrar/reabrir mientras el
  // setTimeout de éxito todavía no disparó (hallazgo real de code review)
  // invalida el pedido viejo, así su callback tardío no pisa el estado del
  // popover nuevo (cerrarlo solo o borrar lo que el usuario ya tecleó ahí).
  const agregarReqRef = useRef(0);
  const toast = useToast();

  // Respuestas fuera de orden (eliminar -> Deshacer rápido): solo la última
  // recarga pisa la lista, si no una vieja borra la palabra restaurada.
  const cargarReqRef = useRef(0);
  const listaRef = useRef(null);
  // errorCargaRef/enfocarErrorCargaRef (hallazgo real, auditoría 25-oct-26):
  // mismo patrón que CompartidoCard.jsx/Movimientos.jsx -- role="status" no
  // interrumpe a un lector de pantalla y, sin foco, "Reintentar" quedaba
  // invisible salvo que se viera la pantalla.
  const errorCargaRef = useRef(null);
  const enfocarErrorCargaRef = useRef(false);
  const cargar = (enfocarError = false) => {
    const id = ++cargarReqRef.current;
    enfocarErrorCargaRef.current = enfocarError;
    setError(null);
    api.listarDiccionario()
      .then((r) => { if (id === cargarReqRef.current) setPalabras(r); })
      .catch((e) => { if (id === cargarReqRef.current) setError(e.message); });
  };
  // La fila que tenía el foco desaparece al recargar: llevarlo a la lista
  // en vez de dejarlo en <body> (teclado/lector de pantalla pierden el lugar).
  const trasCambio = () => {
    cargar();
    listaRef.current?.focus();
  };

  useEffect(() => {
    api.categorias().then((r) => setCategorias(r.categorias))
      .catch((e) => toast(`No se pudieron cargar las categorías: ${e.message}`, "error"));
    api.listarDiccionario().then(setPalabras).catch((e) => setError(e.message));
  }, [toast]);

  useEffect(() => {
    if (!error || !enfocarErrorCargaRef.current) return;
    enfocarErrorCargaRef.current = false;
    errorCargaRef.current?.focus();
  }, [error]);

  const agregar = async () => {
    if (!nuevaPalabra.trim() || !categoriaActiva) {
      toast("Completá la palabra.", "warning");
      return;
    }
    const idPedido = ++agregarReqRef.current;
    setAgregando(true);
    try {
      await api.agregarPalabra(nuevaPalabra.trim().toLowerCase(), categoriaActiva);
      cargar();
      if (agregarReqRef.current !== idPedido) return; // se cerró/reabrió mientras tanto
      setAgregadoOk(true);
      // Se cierra solo tras mostrar el check -- mismo criterio que
      // ConfirmDialog: la acción ya se hizo, no hace falta un segundo click
      // para "aceptar" que funcionó.
      setTimeout(() => {
        if (agregarReqRef.current !== idPedido) return;
        setAgregarAbierto(false);
        setAgregadoOk(false);
        setNuevaPalabra("");
      }, 900);
    } catch (e) {
      if (agregarReqRef.current === idPedido) {
        // categoria_archivada (hallazgo real, auditoría UX 16-oct-26): sin
        // esto, e.message era el detail entero serializado en JSON -- la
        // lista completa de categorías válidas en vez de una explicación.
        if (e.detail?.error === "palabra_en_otra_categoria") {
          // 3-nov-26: antes la palabra se movía de categoría en silencio.
          // Moverla es una acción explícita, como en la fila de la palabra.
          const { palabra, categoria_actual: actual } = e.detail;
          const destino = categoriaActiva;
          toast(`"${palabra}" ya está en ${actual}.`, "warning", {
            label: `Mover a ${destino}`,
            onClick: async () => {
              try {
                await api.modificarPalabra(palabra, destino);
                cargar();
                toast(`"${palabra}" ahora está en ${destino}.`, "success");
              } catch (err) {
                toast(`No se pudo mover: ${err.message}`, "error");
              }
            },
          });
          return;
        }
        const mensaje = e.detail?.error === "categoria_archivada" ? e.detail.mensaje : e.message;
        toast(mensaje, "error");
      }
    } finally {
      setAgregando(false);
    }
  };

  const categoriasAgrupadas = useMemo(() => {
    const cantidades = new Map(categorias.map((categoria) => [categoria, 0]));
    palabras?.forEach(({ categoria }) => {
      cantidades.set(categoria, (cantidades.get(categoria) || 0) + 1);
    });
    return [...cantidades.entries()]
      .map(([categoria, cantidad]) => ({ categoria, cantidad }))
      .sort((a, b) => a.categoria.localeCompare(b.categoria, "es"));
  }, [categorias, palabras]);

  const palabrasCategoria = useMemo(
    () => palabras?.filter((p) => p.categoria === categoriaActiva) || [],
    [palabras, categoriaActiva],
  );

  const filtradas = useMemo(() => {
    const q = busqueda.trim().toLowerCase();
    if (!q) return palabrasCategoria;
    return palabrasCategoria.filter((p) => p.palabra.toLowerCase().includes(q));
  }, [palabrasCategoria, busqueda]);

  // Búsqueda global (hallazgo real): antes la búsqueda solo filtraba dentro
  // de la categoría ya abierta -- para encontrar o corregir una palabra sin
  // recordar su categoría, había que abrir cada una a mano. Filtra sobre
  // TODAS las palabras, no solo `palabrasCategoria`.
  const resultadosGlobales = useMemo(() => {
    const q = busquedaGlobal.trim().toLowerCase();
    if (!q) return [];
    return (palabras || []).filter((p) => p.palabra.toLowerCase().includes(q));
  }, [palabras, busquedaGlobal]);

  const abrirCategoria = (categoria, palabraBuscada = "") => {
    setCategoriaActiva(categoria);
    setBusqueda(palabraBuscada);
    setBusquedaGlobal("");
    setNuevaPalabra("");
    setAgregarAbierto(false);
    agregarReqRef.current++;
    setAgregando(false);
  };

  const volverACategorias = () => {
    setCategoriaActiva(null);
    setBusqueda("");
    setNuevaPalabra("");
    setAgregarAbierto(false);
    agregarReqRef.current++;
    setAgregando(false);
  };

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          {categoriaActiva && (
            <Button variant="ghost" className="-ml-2 mb-1 w-fit" onClick={volverACategorias}>
              <ArrowLeft className="h-4 w-4" /> Volver a categorías
            </Button>
          )}
          <CardTitle>{categoriaActiva || "Diccionario aprendido"}</CardTitle>
          <CardDescription>
            {categoriaActiva
              ? `${palabrasCategoria.length} ${palabrasCategoria.length === 1 ? "palabra" : "palabras"} en esta categoría`
              : palabras
                ? `${palabras.length} palabras en ${categoriasAgrupadas.length} categorías`
                : error ? "No se pudo cargar el diccionario" : "Cargando..."}
          </CardDescription>
        </CardHeader>
        <CardContent>
          {error && (
            <div className="mb-2 flex items-center justify-between gap-2">
              <span
                ref={errorCargaRef} role="alert" tabIndex={-1}
                className="text-sm text-destructive outline-none rounded-md focus-visible:ring-[3px] focus-visible:ring-ring/50"
              >
                Error al cargar: {error}
              </span>
              <Button variant="outline" onClick={() => cargar(true)}>Reintentar</Button>
            </div>
          )}
          {!categoriaActiva ? (
            <div>
              <Input
                value={busquedaGlobal} onChange={(e) => setBusquedaGlobal(e.target.value)}
                aria-label="Buscar en todas las categorías"
                placeholder="Buscar una palabra en todas las categorías..." className="mb-3"
              />
              {busquedaGlobal.trim() ? (
                <div className="divide-y divide-border/60">
                  {resultadosGlobales.map((p) => (
                    <button
                      key={p.palabra} type="button"
                      onClick={() => abrirCategoria(p.categoria, p.palabra)}
                      className="flex w-full min-h-11 items-center gap-3 py-2.5 text-left hover:bg-muted/50 transition-colors rounded-lg px-2 -mx-2"
                    >
                      <span className="min-w-0 flex-1 truncate font-medium text-sm">{p.palabra}</span>
                      <span className={`shrink-0 px-2 py-0.5 rounded-full text-xs font-medium ${categoryColor(p.categoria)}`}>{p.categoria}</span>
                    </button>
                  ))}
                  {resultadosGlobales.length === 0 && (
                    <EmptyState icon={Search} title="Sin resultados" description={`Nada coincide con "${busquedaGlobal}".`} />
                  )}
                </div>
              ) : (
                <div className="divide-y divide-border/60">
                  {categoriasAgrupadas.map(({ categoria, cantidad }) => (
                    <button
                      key={categoria}
                      type="button"
                      onClick={() => abrirCategoria(categoria)}
                      className="flex w-full items-center gap-3 py-3 text-left hover:bg-muted/50 transition-colors rounded-lg px-2 -mx-2"
                    >
                      <span className={`h-2.5 w-2.5 shrink-0 rounded-full ${categoryColor(categoria).split(" ")[0]}`} />
                      <span className="min-w-0 flex-1 truncate font-medium">{categoria}</span>{" "}
                      <span className="shrink-0 text-xs text-muted-foreground">
                        {cantidad} {cantidad === 1 ? "palabra" : "palabras"}
                      </span>
                      <ChevronRight className="h-4 w-4 shrink-0 text-muted-foreground" />
                    </button>
                  ))}
                  {palabras && categoriasAgrupadas.length === 0 && (
                    <EmptyState icon={BookOpen} title="Sin categorías" description="No hay categorías disponibles para el diccionario." />
                  )}
                </div>
              )}
            </div>
          ) : (
            <>
              <Popover
                open={agregarAbierto}
                onOpenChange={(open) => {
                  // Cerrar siempre se permite (Escape incluido) -- un guardado
                  // en curso sigue viajando solo (agregarReqRef lo invalida acá),
                  // en vez de dejar Escape/el trigger sin efecto mientras tanto
                  // (hallazgo real de code review: con eso, un request colgado
                  // dejaba el popover atascado para el teclado).
                  setAgregarAbierto(open);
                  if (!open) {
                    agregarReqRef.current++;
                    setNuevaPalabra("");
                    setAgregadoOk(false);
                    setAgregando(false);
                  }
                }}
              >
                <PopoverTrigger asChild>
                  <Button variant="outline" className="mb-3"><Plus className="h-4 w-4" /> Agregar palabra</Button>
                </PopoverTrigger>
                <PopoverContent align="start">
                  {agregadoOk ? (
                    <div className="flex items-center gap-2 py-1 text-sm font-medium text-success">
                      <Check className="h-4 w-4" /> Agregada
                    </div>
                  ) : (
                    <>
                      <PopoverHeader>
                        <PopoverTitle>Agregar a {categoriaActiva}</PopoverTitle>
                        <PopoverDescription>Los futuros gastos con esta palabra se clasificarán acá.</PopoverDescription>
                      </PopoverHeader>
                      <div className="flex gap-2">
                        {/* Enter para agregar (hallazgo real, se mantiene): antes
                            solo el botón enviaba, obligando a soltar el teclado
                            en cada palabra. */}
                        <Input
                          value={nuevaPalabra} onChange={(e) => setNuevaPalabra(e.target.value)}
                          onKeyDown={(e) => { if (e.key === "Enter" && !agregando) agregar(); }}
                          placeholder="ej. farmacity" autoFocus disabled={agregando}
                        />
                        <Button size="icon" onClick={agregar} disabled={agregando} aria-label="Confirmar palabra">
                          {agregando ? <Loader2 className="h-4 w-4 animate-spin" /> : <Check className="h-4 w-4" />}
                        </Button>
                      </div>
                    </>
                  )}
                </PopoverContent>
              </Popover>
              <Input value={busqueda} onChange={(e) => setBusqueda(e.target.value)} aria-label={`Buscar en ${categoriaActiva}`} placeholder={`Buscar en ${categoriaActiva}...`} className="mb-3" />
              <div ref={listaRef} tabIndex={-1} role="region" aria-label={`Palabras de ${categoriaActiva}`} className="max-h-[28rem] overflow-y-auto outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50 rounded-md">
                {filtradas.map((p) => (
                  <FilaPalabra key={p.palabra} item={p} categorias={categorias} onGuardado={trasCambio} onEliminado={trasCambio} onRestaurada={cargar} />
                ))}
                {palabras && filtradas.length === 0 && (
                  <EmptyState icon={busqueda ? Search : BookOpen} title="Sin resultados" description={busqueda ? `Nada coincide con "${busqueda}".` : "Esta categoría todavía no tiene palabras."} />
                )}
              </div>
            </>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
