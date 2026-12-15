import { useEffect, useRef, useState } from "react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Loader2 } from "lucide-react";
import { api } from "@/lib/api";
import { useToast } from "@/components/toast-context";
import { fmtPesos, parseMontoArg } from "@/common/format";
import { mesActual } from "@/common/dates";
import { SelectMes } from "@/common/SelectMes";
import { DeshacerCard } from "@/common/DeshacerCard";
import { ConfirmDialog } from "@/components/ConfirmDialog";

// Medios de pago que ofrece la webapp (el teclado del bot de Telegram que
// los definía se borró el 20-oct-26).
const MEDIOS_PAGO = ["Efectivo", "Débito", "Transferencia", "Tarjeta (Visa)", "Tarjeta (Mastercard)"];

// Medio de pago -> tarjeta para /api/mes-sugerido (mismo criterio que MAILS_BNA).
const TARJETA_POR_MEDIO = { "Tarjeta (Visa)": "VISA", "Tarjeta (Mastercard)": "MASTER" };

export default function CargarGastoTab() {
  const [categorias, setCategorias] = useState([]);
  const [categoriasError, setCategoriasError] = useState(false);
  // Persistido (no solo en memoria, ver auditoría transversal) -- un refresh
  // volvía siempre al mes calendario en vez de mantener el mes que se venía
  // cargando, mismo criterio que useColapsadas en dashboardRouting.js.
  const [mes, setMes] = useState(() => localStorage.getItem("fincheck-cargar-gasto-mes") || mesActual());
  const [medioPago, setMedioPago] = useState("Efectivo");
  const [mesSugerido, setMesSugerido] = useState(null);
  const [descripcion, setDescripcion] = useState("");
  const [monto, setMonto] = useState("");
  const [categoria, setCategoria] = useState("");
  // Categoría archivada que el diccionario eligió para este gasto: se ofrece reactivarla.
  const [categoriaArchivada, setCategoriaArchivada] = useState(null);
  const [compartido, setCompartido] = useState(false);
  const [relaciones, setRelaciones] = useState([]);
  // Auditoría UX 31-oct-26: una falla al pedir las contrapartes se veía
  // igual que "no tenés contrapartes" -- mismo patrón que categoriasError.
  const [relacionesError, setRelacionesError] = useState(false);
  const [compartidoCon, setCompartidoCon] = useState("");
  const [compartidoTipo, setCompartidoTipo] = useState("%");
  const [compartidoValor, setCompartidoValor] = useState("50");
  const [enviando, setEnviando] = useState(false);
  const [error, setError] = useState(null);
  // Cuenta las cargas exitosas de esta sesión -- pasado como refreshSignal
  // a <DeshacerCard/>, así el "último cambio" que muestra se actualiza sin
  // depender de un remount (antes había un botón "↩️ Deshacer" ad-hoc acá
  // mismo, duplicando la única afordancia de deshacer que ya da esa card).
  const [cargas, setCargas] = useState(0);
  const toast = useToast();
  const errorRef = useRef(null);
  // Id de la última petición de mes sugerido -- si el usuario cambia de
  // tarjeta rápido (Visa -> Mastercard) antes de que responda la primera,
  // una respuesta vieja no puede pisar la selección más reciente (carrera
  // real, auditoría ago-26). Se compara al aplicar la respuesta, no al
  // lanzarla.
  const medioPagoReqRef = useRef(0);

  useEffect(() => {
    api.categorias().then((r) => setCategorias(r.categorias)).catch(() => setCategoriasError(true));
    api.ledgerRelaciones()
      .then((r) => {
        const lista = r.relaciones || [];
        setRelaciones(lista);
        const ids = lista.map((relacion) => relacion.user_id).filter(Boolean);
        setCompartidoCon((actual) => ids.includes(actual) ? actual : (ids[0] || ""));
      })
      .catch(() => { setRelaciones([]); setRelacionesError(true); });
  }, []);

  useEffect(() => { localStorage.setItem("fincheck-cargar-gasto-mes", mes); }, [mes]);

  // Auditoría 17-oct-26: el mes persistido es intencional (no se resetea solo
  // al abrir, "un mes elegido a mano no se toca" -- ver cambiarMedioPago), pero
  // eso lo vuelve silencioso: si quedó en un mes pasado y el usuario no mira
  // el selector, un gasto con medio sin tarjeta (Efectivo/Débito/Transferencia,
  // que nunca llama a /api/mes-sugerido) queda anotado en el mes equivocado sin
  // aviso. Avisar una vez al montar, sin forzar el cambio.
  useEffect(() => {
    if (mes !== mesActual()) {
      toast(`El mes elegido sigue en ${mes.toUpperCase()} (el mes actual es ${mesActual().toUpperCase()}). Cambialo si corresponde.`);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Accesibilidad (24-sep-26, hallazgo de auditoría): el error aparecía solo
  // visualmente, sin role="alert"/aria-live ni movimiento de foco -- un
  // lector de pantalla podía no enterarse de nada después de tocar "Cargar
  // gasto". Foco al campo vacío cuando el error es justamente ese (el caso
  // más común), si no al contenedor del mensaje.
  useEffect(() => {
    if (!error) return;
    const idAEnfocar = !descripcion.trim() ? "cargar-gasto-descripcion"
      : !monto.trim() ? "cargar-gasto-monto"
      : null;
    (idAEnfocar && document.getElementById(idAEnfocar) || errorRef.current)?.focus();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [error]);

  // Mes sugerido según el cierre de la tarjeta elegida: respuesta directa
  // al cambio de "Medio de pago" (evento explícito), no una sincronización
  // con un sistema externo -- ver <Select onValueChange={cambiarMedioPago}>.
  const cambiarMedioPago = (valor) => {
    setMedioPago(valor);
    const tarjeta = TARJETA_POR_MEDIO[valor];
    const idPedido = ++medioPagoReqRef.current;
    if (!tarjeta) {
      // Si el mes vigente vino de la sugerencia de una tarjeta, volver al mes
      // actual; un mes elegido a mano no se toca.
      if (mesSugerido && mes === mesSugerido) setMes(mesActual());
      setMesSugerido(null);
      return;
    }
    api.mesSugerido(tarjeta)
      .then((r) => {
        if (medioPagoReqRef.current !== idPedido) return; // respuesta vieja, ignorar
        // Aviso explícito, no solo el texto chico de abajo (hallazgo real):
        // pisar el mes ya elegido a mano en silencio es fácil de no notar.
        if (r.mes !== mes) toast(`Mes actualizado a ${r.mes.toUpperCase()} según el cierre de la tarjeta.`);
        setMesSugerido(r.mes); setMes(r.mes);
      })
      .catch(() => { if (medioPagoReqRef.current === idPedido) setMesSugerido(null); });
  };

  const resetForm = () => {
    setDescripcion("");
    setMonto("");
    setCategoria("");
    // Auditoría Codex/Claude 16-sep-26 (UX, Alta): "compartido" quedaba
    // prendido entre cargas -- el próximo gasto personal podía salir
    // marcado como compartido con la misma persona sin que el usuario lo
    // haya elegido. Cada carga es una decisión independiente.
    setCompartido(false);
    setCompartidoTipo("%");
    setCompartidoValor("50");
  };

  const cambiarCompartidoTipo = (tipo) => {
    setCompartidoTipo(tipo);
    setCompartidoValor("");
  };

  const submit = async (categoriaForzada) => {
    setError(null);
    if (!descripcion.trim() || !monto.trim()) {
      setError("Descripción y monto son obligatorios.");
      return;
    }
    if (compartido && !compartidoCon) {
      setError(relacionesError
        ? "No pude consultar tus contrapartes de Gastos Compartidos — recargá la página e intentá de nuevo."
        : "No tenés contrapartes activas en Gastos Compartidos.");
      return;
    }
    setEnviando(true);
    try {
      const payload = {
        mes,
        medio_pago: medioPago,
        descripcion,
        monto,
        categoria: categoriaForzada || categoria || null,
        compartido,
        compartido_con: compartido ? compartidoCon : null,
        compartido_tipo: compartido ? compartidoTipo : null,
        // parseMontoArg (no Number) en las dos ramas: Number("") da 0, no
        // NaN, y un 0% se guardaría como split válido en vez de rechazarse
        // (23-sep-26, gap real encontrado al auditar el fix de compartido_valor).
        compartido_valor: compartido ? parseMontoArg(compartidoValor) : null,
      };
      const res = await api.crearGasto(payload);
      toast(`Cargado: ${res.categoria} — ${fmtPesos(res.monto)}${res.compartido_valor_final ? ` (compartido ${fmtPesos(res.compartido_valor_final)})` : ""}`);
      if (res.advertencia) toast(res.advertencia, "warning");
      setCargas((n) => n + 1);
      resetForm();
    } catch (e) {
      if (e.status === 422 && e.detail?.error === "sin_categoria") {
        setError(categoriasError
          ? "No reconozco este gasto y no pude cargar la lista de categorías — recargá la página e intentá de nuevo."
          : "No reconozco este gasto — elegí la categoría en el desplegable y volvé a enviar.");
      } else if (e.status === 422 && e.detail?.error === "categoria_archivada") {
        setCategoriaArchivada(e.detail.categoria);
      } else {
        setError(e.message);
      }
    } finally {
      setEnviando(false);
    }
  };

  const reactivarYCargar = async () => {
    const nombre = categoriaArchivada;
    setCategoriaArchivada(null);
    try {
      await api.crearCategoria(nombre); // reactiva la archivada del mismo nombre
      const r = await api.categorias();
      setCategorias(r.categorias);
    } catch (e) {
      setError(`No se pudo reactivar "${nombre}": ${e.message}`);
      return;
    }
    submit(nombre);
  };

  return (
    <div className="space-y-4">
      {/* Cargar gasto va primero (hallazgo real): es la acción más frecuente
          de toda la app, y antes quedaba enterrada como tercera card detrás
          de Deshacer/Carga Manual sin ninguna jerarquía que la marcara como
          la principal. */}
      <Card>
      <CardHeader>
        <CardTitle>Cargar gasto</CardTitle>
        <CardDescription>Se guarda en tus gastos manuales del mes</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4 max-w-lg">
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <div>
            <Label className="mb-1.5">Mes</Label>
            <SelectMes value={mes} onValueChange={setMes} className="w-full" atras={0} adelante={2} />
            {mesSugerido && (
              <p className="mt-1 text-xs text-muted-foreground">⭐ Sugerido según el cierre: {mesSugerido.toUpperCase()}</p>
            )}
          </div>
          <div>
            <Label className="mb-1.5" htmlFor="cargar-gasto-medio-pago">Medio de pago</Label>
            <Select value={medioPago} onValueChange={cambiarMedioPago}>
              <SelectTrigger id="cargar-gasto-medio-pago" className="w-full"><SelectValue /></SelectTrigger>
              <SelectContent>
                {MEDIOS_PAGO.map((m) => <SelectItem key={m} value={m}>{m}</SelectItem>)}
              </SelectContent>
            </Select>
          </div>
        </div>

        <div>
          <Label className="mb-1.5" htmlFor="cargar-gasto-descripcion">Descripción</Label>
          <Input
            id="cargar-gasto-descripcion" value={descripcion} onChange={(e) => setDescripcion(e.target.value)}
            placeholder="¿En qué gastaste?"
            aria-invalid={Boolean(error) && !descripcion.trim()}
            aria-describedby={error ? "cargar-gasto-error" : undefined}
          />
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <div>
            <Label className="mb-1.5" htmlFor="cargar-gasto-monto">Monto</Label>
            <Input
              id="cargar-gasto-monto" value={monto} onChange={(e) => setMonto(e.target.value)}
              placeholder="15000" inputMode="decimal"
              aria-invalid={Boolean(error) && !monto.trim()}
              aria-describedby={error ? "cargar-gasto-error" : undefined}
            />
          </div>
          <div>
            <Label className="mb-1.5" htmlFor="cargar-gasto-categoria">Categoría (opcional)</Label>
            <Select value={categoria} onValueChange={setCategoria}>
              <SelectTrigger id="cargar-gasto-categoria" className="w-full"><SelectValue placeholder="Auto (diccionario)" /></SelectTrigger>
              <SelectContent>
                {categorias.map((c) => <SelectItem key={c} value={c}>{c}</SelectItem>)}
              </SelectContent>
            </Select>
            {categoriasError && <p className="mt-1 text-xs text-destructive">No se pudieron cargar las categorías.</p>}
          </div>
        </div>

        <div className="rounded-lg border p-3 space-y-3">
          <button
            type="button"
            onClick={() => setCompartido((v) => !v)}
            aria-pressed={compartido}
            className={`w-full text-left text-sm font-semibold flex items-center justify-between ${compartido ? "text-primary" : "text-muted-foreground"}`}
          >
            🤝 ¿Es compartido?
            <span className={`text-xs px-2 py-0.5 rounded-full ${compartido ? "bg-primary text-primary-foreground" : "bg-muted"}`}>
              {compartido ? "Sí" : "No"}
            </span>
          </button>

          {compartido && (
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
              <div>
                <Label className="mb-1.5 text-xs" htmlFor="cargar-gasto-compartido-con">Con quién</Label>
                <Select value={compartidoCon} onValueChange={setCompartidoCon}>
                  <SelectTrigger id="cargar-gasto-compartido-con" className="w-full"><SelectValue placeholder={relacionesError ? "No se pudieron cargar" : "Sin contrapartes"} /></SelectTrigger>
                  <SelectContent>
                    {relaciones.map((p) => <SelectItem key={p.user_id} value={p.user_id}>{p.first_name || p.full_name}</SelectItem>)}
                  </SelectContent>
                </Select>
                {relacionesError && <p className="mt-1 text-xs text-destructive">No se pudieron cargar tus contrapartes.</p>}
              </div>
              <div>
                <Label className="mb-1.5 text-xs" htmlFor="cargar-gasto-compartido-tipo">Tipo</Label>
                <Select value={compartidoTipo} onValueChange={cambiarCompartidoTipo}>
                  <SelectTrigger id="cargar-gasto-compartido-tipo" className="w-full"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="%">%</SelectItem>
                    <SelectItem value="$">$</SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <div>
                <Label className="mb-1.5 text-xs" htmlFor="cargar-gasto-compartido-valor">{compartidoTipo === "%" ? "Porcentaje" : "Monto fijo"}</Label>
                <Input id="cargar-gasto-compartido-valor" value={compartidoValor} onChange={(e) => setCompartidoValor(e.target.value)} />
              </div>
            </div>
          )}
        </div>

        {error && (
          <div ref={errorRef} id="cargar-gasto-error" role="alert" tabIndex={-1} className="text-sm text-destructive outline-none rounded-md focus-visible:ring-[3px] focus-visible:ring-ring/50">
            {error}
          </div>
        )}

        <Button onClick={() => submit()} disabled={enviando} className="w-full">
          {enviando && <Loader2 className="h-4 w-4 animate-spin" />} Cargar gasto
        </Button>
      </CardContent>
      </Card>
      <ConfirmDialog
        open={!!categoriaArchivada}
        title="Categoría archivada"
        description={`Este gasto corresponde a "${categoriaArchivada}", que está archivada. ¿Reactivarla y cargar el gasto?`}
        confirmLabel="Reactivar y cargar"
        onConfirm={reactivarYCargar}
        cancelLabel="Elegir otra categoría"
        onCancel={() => {
          setCategoriaArchivada(null);
          // El diálogo devuelve el foco a su disparador al cerrar: se lleva
          // al desplegable después, para que quede ahí.
          setTimeout(() => document.getElementById("cargar-gasto-categoria")?.focus(), 0);
        }}
      />
      <DeshacerCard refreshSignal={cargas} />
    </div>
  );
}

