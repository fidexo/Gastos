import { useCallback, useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { buttonVariants } from "@/components/ui/button-variants";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import {
  AlertTriangle, ArrowDownLeft, ArrowUpRight, Check, ChevronDown, ChevronRight, CreditCard, History, Layers, Link2, Loader2,
  Plus, RefreshCw, Star, Undo2, User, Users, Wallet, X,
} from "lucide-react";
import { api } from "@/lib/api";
import { PanelHoja } from "@/components/PanelHoja";
import { useToast } from "@/components/toast-context";
import { cn } from "@/lib/utils";
import { fmtPesos } from "@/common/format";
import { mesActual, mesesCercanos } from "@/common/dates";
import { ConfirmDialog } from "@/components/ConfirmDialog";
import { EmptyState } from "@/components/EmptyState";
import { Skeleton } from "@/components/ui/skeleton";
import { splitsInvalidos } from "@/compartido/ledgerHelpers";

// "Hoy confiable" (ago-26): confirmación inline en la MISMA fila (no solo
// un toast) antes de retirarla -- Codex/Martin, para que quien mira la fila
// (no el toast) vea la confirmación donde tocó. Mismos tiempos que ya usa
// Toast.jsx (fade/slide con tw-animate-css) para la salida.
const DURACION_CONFIRMACION_MS = 1400;
const DURACION_SALIDA_MS = 180;
// Ignorar deja la fila con "Deshacer" este tiempo antes de retirarla.
const DURACION_DESHACER_MS = 5000;
const CLASES_SALIDA = "motion-safe:animate-out motion-safe:fade-out motion-safe:slide-out-to-right-4 motion-safe:duration-200";

// ─────────────────────────────────────────────────────────────────────────────
// REGISTROS (jul-30, Fase C): equivalente en la webapp de los botones
// Cargar/Ignorar del bot por Telegram, para un usuario sin chat propio (ej.
// Dani) -- Mercado Pago detecta el movimiento (services/mp_watcher_webapp.py,
// scheduler local), esta pestaña lo muestra en MOVIMIENTOS DETECTADOS.
// MovimientoPendienteRow se usa desde acá y desde ParaHoyCard (Hoy, reorg
// ago-11); SubirResumenCards (los dos importadores de PDF) vive en "Hoy"
// junto a ParaHoyCard -- la lista de pendientes y las conexiones MP/Gmail
// ya las cubre ParaHoyCard, no hace falta una segunda pantalla propia.
// ─────────────────────────────────────────────────────────────────────────────

const CATEGORIA_OTRA = "__otra__";

const COMPARTIDO_NO = "__no__";

const CATEGORIAS_VISIBLES = 8;

export function MovimientoPendienteRow({ mov, categorias, onResuelto, onVinculado, onAdvertencia, advertido, mes }) {
  // categoria_sugerida (ago-10): ya la calculó clasificar_gasto al detectar
  // el movimiento (diccionario/Claude) -- antes se ignoraba acá y siempre
  // defaulteaba al primer ítem de la lista, aunque el diccionario ya supiera
  // la categoría correcta (bug real reportado por Martin). Sin sugerencia,
  // arranca VACÍO a propósito (24-ago-26, pedido explícito de Martin): un
  // default a categorias[0] (ej. "Ajustes", la primera alfabética) dejaba
  // pasar el chequeo de "categoría requerida" de `aceptar()` sin que nadie
  // la hubiera elegido de verdad -- bug real, ya documentado a medias en
  // Skills/mp-watcher/SKILL.md.
  const [categoria, setCategoria] = useState(mov.categoria_sugerida || "");
  const [categoriaNueva, setCategoriaNueva] = useState("");
  // ago-17: mp_watcher/gmail_watcher_webapp guardan tipo "recibida"/"enviada"
  // a secas (sin el prefijo "transferencia_") -- un .includes("transferencia")
  // nunca matcheaba esos movimientos, así que perdían el campo de
  // descripción editable Y no se distinguían visualmente de una compra
  // (pedido real de Martin: "parecen compras si no [se aclara]"). endsWith
  // cubre las dos convenciones (bare y con prefijo, esta última solo en
  // filas viejas ya cargadas) -- mismo criterio que ya usa el backend para
  // el signo (webapp/backend/main.py, mov["tipo"].endswith("recibida")).
  const tipoNorm = mov.tipo?.toLowerCase() || "";
  const esRecibida = tipoNorm.endsWith("recibida");
  const esTransferencia = esRecibida || tipoNorm.endsWith("enviada");
  const [descripcion, setDescripcion] = useState(mov.detalle || "");
  const [mesCarga, setMesCarga] = useState(() => (
    mov.mes_sugerido || (mesesCercanos(0, 2).includes(mes) ? mes : mesActual())
  ));
  const [compartidoCon, setCompartidoCon] = useState(COMPARTIDO_NO);
  // Modelo de reparto de 3 pestañas (26-ago-26, pedido de Martin: "el
  // modelo que ya mejoramos en GC" -- ver GastoLedgerForm en
  // compartido/CompartidoCard.jsx) -- reemplaza al viejo toggle %/$ con un
  // solo valor. Con 2 participantes fijos (quien acepta + compartidoCon),
  // "splits" solo necesita esas dos claves; "igual" no muestra inputs (el
  // backend ya resuelve 50/50 con compartido_tipo="%"/compartido_valor=50,
  // ver _compartido_final en webapp/backend/main.py).
  const [modo, setModo] = useState("igual");
  const [splits, setSplits] = useState({});
  // Cuotas (25-ago-26, pedido de Martin): un consumo detectado por mail en
  // N cuotas ya trae ese dato (mov.cuotas) -- si además se comparte, tiene
  // sentido que la modalidad arranque en "En cuotas" con la cantidad real
  // precargada, en vez de "Gasto único" + que la persona tenga que
  // acordarse de cambiarlo a mano.
  const [recurrenciaTipo, setRecurrenciaTipo] = useState(mov.cuotas > 1 ? "fija" : "unico");
  const [recurrenciaCantidad, setRecurrenciaCantidad] = useState(mov.cuotas > 1 ? String(mov.cuotas) : "2");
  // es_compra_cuotas: NO es lo mismo que recurrenciaTipo/recurrenciaCantidad
  // de arriba (esos son la recurrencia del LEDGER compartido, un concepto
  // distinto). Es la decisión real de "¿esto es una compra en cuotas de mi
  // tarjeta?".
  //
  // Default real "No" (10-sep-26, pedido explícito de Martin, revierte el
  // "sin preseleccionar" del 9-sep-26): entre el 9 y el 10-sep-26 arrancaba
  // en `null` y bloqueaba "Cargar" hasta elegir Sí/No a mano -- ese fix
  // evitaba el bug real de CINE FAN BLACK (un código de promo que el banco
  // imprime igual que una cuota real, quedaba marcado "Sí" sin que nadie lo
  // eligiera). Martin pidió volver a un default real sabiendo que reabre ese
  // mismo tipo de riesgo (confirmado explícitamente, no un descuido).
  //
  // Sin cuota_actual/cuotas_total (10-sep-26, migración 0053, pedido de
  // Martin: "el toggle debería ser solo Sí/No"): antes había que tipearlos
  // a mano acá -- pero para mail (BNA/Santander) el PDF real los pisa
  // igual cuando llega (Fase 5), y para MP ahora hay reconciliación propia
  // (services/pdf_estado_cuenta.py::_reconciliar_cuotas_mp). Tipearlos acá
  // era en buena parte esfuerzo desperdiciado. El backend tolera
  // es_compra_cuotas=true sin números (queda "confirmado, pendiente de la
  // fuente real" -- ver PersonalDataStore.reemplazar_plan_cuotas).
  const [esCompraCuotas, setEsCompraCuotas] = useState(false);
  const [enviando, setEnviando] = useState(null); // "aceptar" | "rechazar" | null
  const [error, setError] = useState(null);
  // resultado ("Hoy confiable", ago-26): reemplaza el formulario por una
  // confirmación breve en la MISMA fila antes de salir -- null mientras
  // está en reposo/enviando, { tipo: "aceptado"|"rechazado", texto } tras
  // un éxito normal. La advertencia NO pasa por acá -- ver `advertido`.
  const [resultado, setResultado] = useState(null);
  const [saliendo, setSaliendo] = useState(false);
  // Cerrojo síncrono además de `disabled` (que reacciona un render
  // después): dos clicks en el mismo tick de evento no deben disparar dos
  // requests. Se libera solo en el catch -- en éxito la fila ya está
  // camino a salir (o bloqueada por advertencia) y no tiene sentido
  // volver a habilitarla en esos 1.4-1.6s.
  const enviandoRef = useRef(false);
  const timersSalidaRef = useRef([]);
  const toast = useToast();
  // Integrantes reales de Gastos Compartidos (25-ago-26, migración del
  // ledger a Postgres) -- reemplaza a PERSONAS_LEDGER (lista hardcodeada
  // de 4 nombres fijos, ya borrada): esa lista no reflejaba a
  // quién tenías realmente agregado en GC, y nunca se excluía a uno mismo
  // (bug real, "Compartido con Martin" dejaba compartir un gasto con vos
  // mismo). api.ledgerRelaciones() ya excluye al usuario logueado por
  // construcción (join contra co-miembros del mismo grupo, nunca
  // uno mismo) -- mismo patrón que ya usa TarjetaPendienteRow acá abajo.
  const [relaciones, setRelaciones] = useState(null);

  useEffect(() => {
    api.ledgerRelaciones().then((r) => setRelaciones(r.relaciones || [])).catch(() => setRelaciones([]));
  }, []);


  // "+ Otra categoría..." (jul-30, Fase D): así una persona sin las
  // categorías de Martin (ej. Dani) puede ir armando las suyas propias
  // directo desde acá, en vez de quedar atada a una lista fija.
  const categoriaFinal = categoria === CATEGORIA_OTRA ? categoriaNueva.trim() : categoria;
  const totalSplits = Number(splits.__vos__ || 0) + Number(splits[compartidoCon] || 0);
  // Contra el valor absoluto, igual que el backend: una transferencia
  // recibida llega con monto negativo (Codex, 11-dic-26). Cada parte además
  // tiene que caer entre 0 y el total (o 0 y 100).
  const topeSplit = modo === "porcentaje" ? 100 : Math.abs(Number(mov.monto) || 0);
  const splitsInvalido = splitsInvalidos(modo, totalSplits, Math.abs(Number(mov.monto) || 0))
    || (modo !== "igual" && ["__vos__", compartidoCon].some((k) => Number(splits[k] || 0) < 0 || Number(splits[k] || 0) > topeSplit));

  useEffect(() => () => {
    timersSalidaRef.current.forEach(clearTimeout);
    timersSalidaRef.current = [];
  }, []);

  const programarSalida = (despues) => {
    timersSalidaRef.current = [
      setTimeout(() => setSaliendo(true), DURACION_CONFIRMACION_MS),
      setTimeout(() => { onResuelto?.(mov.id); despues?.(); }, DURACION_CONFIRMACION_MS + DURACION_SALIDA_MS),
    ];
  };

  // Unos segundos con "Deshacer" visible antes de retirar la fila.
  const programarVentanaDeshacer = () => {
    timersSalidaRef.current = [
      setTimeout(() => setSaliendo(true), DURACION_DESHACER_MS),
      setTimeout(() => onResuelto?.(mov.id), DURACION_DESHACER_MS + DURACION_SALIDA_MS),
    ];
  };

  // Deshacer que falla (auditoría UX 14-dic-26): si el error es definitivo
  // (ya no se puede deshacer: confirmado por el resumen, no está cargado...)
  // la fila se retira; si es momentáneo (Compartido ocupado, red, 5xx) se
  // queda con "Deshacer" para reintentar, en vez de irse sin opción.
  const fallaDeshacer = (e, prefijo) => {
    toast(`${prefijo}: ${e.message}`, "error");
    const definitivo = e.status === 404 || (e.status === 409 && e.detail?.codigo !== "ocupado");
    if (definitivo) programarSalida();
    else programarVentanaDeshacer();
  };

  const aceptar = async () => {
    if (enviandoRef.current) return;
    setError(null);
    if (!categoriaFinal) {
      setError(categoria === CATEGORIA_OTRA ? "Escribí el nombre de la categoría nueva." : "Elegí una categoría.");
      return;
    }
    if (esTransferencia && !descripcion.trim()) {
      setError("La descripción no puede quedar vacía.");
      return;
    }
    if (compartidoCon !== COMPARTIDO_NO && recurrenciaTipo === "fija"
        && (!Number.isInteger(Number(recurrenciaCantidad)) || Number(recurrenciaCantidad) < 1)) {
      setError("Indicá una cantidad válida de cuotas.");
      return;
    }
    if (compartidoCon !== COMPARTIDO_NO && modo !== "igual" && splitsInvalido) {
      setError(modo === "porcentaje" ? "Los porcentajes deben sumar 100%." : "Los montos deben sumar el total del gasto.");
      return;
    }
    enviandoRef.current = true;
    setEnviando("aceptar");
    try {
      const compartido = compartidoCon !== COMPARTIDO_NO;
      // "igual" resuelve 50/50 del lado del backend (_compartido_final,
      // webapp/backend/main.py); "exacto"/"porcentaje" mandan el valor de
      // compartidoCon ya cargado en `splits` -- el mismo backend calcula
      // lo que le queda a quien acepta (monto_total - valor_compartido).
      const compartidoTipo = modo === "exacto" ? "$" : "%";
      const compartidoValor = modo === "igual" ? 50 : Number(splits[compartidoCon] || 0);
      const res = await api.aceptarMovimiento(mov.id, {
        mes: mesCarga, categoria: categoriaFinal,
        // Transferencias no pasan por el toggle de cuotas (esTransferencia
        // ya las excluye de la UI) -- mandar false explícito, el backend
        // lo exige siempre, sin default (ver MovimientoAceptar). Los
        // números de cuota ya no se piden acá (ver comentario junto a
        // esCompraCuotas) -- el backend tolera es_compra_cuotas=true sin
        // ellos.
        es_compra_cuotas: esTransferencia ? false : !!esCompraCuotas,
        ...(esTransferencia ? { descripcion: descripcion.trim() } : {}),
        // Fase 5 del ledger (jul-31): compartir desde Registros crea la
        // entrada del LEDGER_COMPARTIDO además de GASTOS BOT.
        compartido_con: compartido ? compartidoCon : undefined,
        compartido_tipo: compartido ? compartidoTipo : undefined,
        compartido_valor: compartido ? compartidoValor : undefined,
        recurrencia_tipo: compartido ? recurrenciaTipo : undefined,
        recurrencia_cantidad: compartido && recurrenciaTipo === "fija"
          ? Number(recurrenciaCantidad) : undefined,
      });
      toast(`Cargado: ${res.descripcion} — ${categoriaFinal} — ${fmtPesos(res.monto)}`);
      if (res.ledger_pendiente) {
        toast("El gasto personal se cargó, pero falta compartirlo. Vas a poder reintentarlo arriba.", "warning");
      }
      if (res.advertencia) {
        // Bug real "Emova subte" (commit 8172b97): el backend ya tiene un
        // guard de idempotencia persistente para esto (el upsert de
        // Postgres por (user_id, source, external_ref), ver services/
        // personal_data_db.py::upsert_transaccion_con_resultado) -- esta
        // fila bloqueada es defensa adicional en la sesión, no la única
        // barrera contra el duplicado. No se programa salida: se queda
        // visible hasta que Martin lo resuelva a mano.
        toast(res.advertencia, "warning");
        setResultado({ tipo: "advertencia", texto: res.advertencia });
        onAdvertencia?.(mov.id);
        return;
      }
      setResultado({ tipo: "aceptado", texto: `Cargado · ${fmtPesos(res.monto)} · ${categoriaFinal}` });
      // Unos segundos con "Deshacer" antes de retirarse (11-dic-26): deshace
      // la carga completa y la fila vuelve con lo elegido para corregirlo.
      programarVentanaDeshacer();
    } catch (e) {
      // 409 (auditoría UX 21-oct-26): otro dispositivo/pestaña ya resolvió
      // este movimiento mientras esta fila seguía abierta -- antes quedaba
      // trabada mostrando el formulario + el error, invitando a reintentar
      // contra el mismo 409 en bucle. Se trata como un desenlace resuelto
      // (igual que "aceptado"): se muestra el motivo real y la fila se va.
      if (e.status === 409) {
        setResultado({ tipo: "ya_resuelto", texto: e.message });
        programarSalida();
        return;
      }
      // 500 con el gasto YA cargado (falló el diccionario, ver
      // aceptar_movimiento en webapp/backend/main.py; auditoría UX 4-dic-26):
      // antes volvía al formulario con "Cargar" habilitado mientras el
      // texto decía "no lo vuelvas a cargar". Se trata igual que una
      // advertencia: la fila queda bloqueada con el motivo real.
      if (e.status === 500 && (e.message || "").startsWith("El gasto se cargó")) {
        toast(e.message, "warning");
        setResultado({ tipo: "advertencia", texto: e.message });
        onAdvertencia?.(mov.id);
        return;
      }
      setError(e.message);
      enviandoRef.current = false;
    } finally {
      setEnviando(null);
    }
  };

  // Vínculo con un gasto fijo ya cargado en Mis Pagos (22-oct-26, pedido de
  // Martin): aceptar el movimiento como gasto contaría el fijo dos veces en
  // el resumen. "Vincular" lo resuelve sin sumar nada (mismo estado que
  // Ignorar); si el monto difiere, elige cuál valor queda en Mis Pagos.
  const [esOtroGasto, setEsOtroGasto] = useState(false);
  // Carrera no atómica (hallazgo real, auditorías 25-oct-26): "Usar {monto}"
  // hace 2 llamadas -- reemplazar el monto en Mis Pagos, después rechazar
  // el movimiento. Si la primera ya aplicó y la segunda falla por algo
  // que no sea 409, Mis Pagos quedó actualizado pero el movimiento sigue
  // pendiente -- "Es otro gasto" lo cargaría TAMBIÉN como gasto manual,
  // reabriendo el doble conteo que esta función existe para evitar. Este
  // flag oculta esa salida hasta que el rechazo se confirme.
  const [montoYaActualizadoEnMisPagos, setMontoYaActualizadoEnMisPagos] = useState(false);
  const vinculo = mov.vinculo_fijo;
  const vincular = async (usarNuevo) => {
    if (enviandoRef.current) return;
    enviandoRef.current = true;
    setError(null);
    setEnviando("vincular");
    try {
      if (usarNuevo) {
        await api.cargarManual({
          concepto: vinculo.concepto, mes: vinculo.mes, monto: String(mov.monto), accion: "reemplazar",
        });
        setMontoYaActualizadoEnMisPagos(true);
      }
      // El backend marca el pago en Mis Pagos (si no estaba) y deja el
      // movimiento VINCULADO, no "Rechazado" (pedido de Martin, 10-dic-26).
      const res = await api.vincularMovimiento(mov.id, { concepto: vinculo.concepto, mes: vinculo.mes });
      const texto = res?.pago_registrado
        ? `Vinculado a ${vinculo.label} (${vinculo.mes}) y marcado pagado`
        : `Vinculado a ${vinculo.label} (${vinculo.mes})`;
      toast(texto);
      setResultado({ tipo: "rechazado", texto });
      // Hoy vuelve a pedir sus datos: la tarjeta de Mis Pagos tiene que
      // mostrar el pago sin recargar la página.
      programarSalida(onVinculado);
    } catch (e) {
      if (e.status === 409) {
        setResultado({ tipo: "ya_resuelto", texto: e.message });
        programarSalida();
        return;
      }
      setError(e.message);
      enviandoRef.current = false;
    } finally {
      setEnviando(null);
    }
  };

  // Ignorar con Deshacer en la fila (11-dic-26, rediseño de pendientes):
  // reemplaza al ConfirmDialog previo. /reabrir devuelve un IGNORADO a
  // PENDIENTE (el backend lo prohíbe para CARGADO, ver main.py), así que el
  // deshacer es exacto para este movimiento y no depende de la pila global
  // de /deshacer.
  const rechazar = async () => {
    if (enviandoRef.current) return;
    enviandoRef.current = true;
    setError(null);
    setEnviando("rechazar");
    try {
      await api.rechazarMovimiento(mov.id);
      setAbierto(false);
      setResultado({ tipo: "ignorado", texto: mov.detalle });
      programarVentanaDeshacer();
    } catch (e) {
      // Mismo caso que en aceptar() -- ver comentario ahí.
      if (e.status === 409) {
        setAbierto(false);
        setResultado({ tipo: "ya_resuelto", texto: e.message });
        programarSalida();
        return;
      }
      setError(e.message);
      enviandoRef.current = false;
    } finally {
      setEnviando(null);
    }
  };

  const deshaciendoRef = useRef(false);
  const deshacerIgnorar = async () => {
    // Cerrojo propio: enviandoRef sigue tomado desde el rechazo. Sin esto,
    // un doble toque mandaba dos /reabrir y el 409 del segundo retiraba una
    // fila que ya había vuelto a PENDIENTE (Codex, 11-dic-26).
    if (deshaciendoRef.current) return;
    deshaciendoRef.current = true;
    timersSalidaRef.current.forEach(clearTimeout);
    timersSalidaRef.current = [];
    setEnviando("deshacer");
    try {
      await api.reabrirMovimiento(mov.id);
      setResultado(null);
      setSaliendo(false);
      enviandoRef.current = false;
    } catch (e) {
      fallaDeshacer(e, "No se pudo deshacer");
    } finally {
      setEnviando(null);
      deshaciendoRef.current = false;
    }
  };

  const deshacerCarga = async () => {
    if (deshaciendoRef.current) return;
    deshaciendoRef.current = true;
    timersSalidaRef.current.forEach(clearTimeout);
    timersSalidaRef.current = [];
    setEnviando("deshacer");
    try {
      const res = await api.deshacerCargaMovimiento(mov.id);
      setResultado(null);
      setSaliendo(false);
      enviandoRef.current = false;
      toast(`Carga deshecha: corregí lo que haga falta y volvé a cargarla.${textoAjustes(res)}`);
    } catch (e) {
      fallaDeshacer(e, "No pude deshacer la carga");
    } finally {
      setEnviando(null);
      deshaciendoRef.current = false;
    }
  };

  const [abierto, setAbierto] = useState(false);
  const [menuCompartir, setMenuCompartir] = useState(false);
  const [verTodasCategorias, setVerTodasCategorias] = useState(false);
  const compartido = compartidoCon !== COMPARTIDO_NO;
  const montoAbs = Math.abs(Number(mov.monto) || 0);
  const nombreDe = (id) => {
    const r = relaciones?.find((x) => (x.user_id || x.id) === id);
    return r?.first_name || r?.nombre || "";
  };
  const vos = Number(splits.__vos__ || 0);
  const parteMia = !compartido ? montoAbs
    : modo === "igual" ? montoAbs / 2
    : modo === "exacto" ? Math.min(vos, montoAbs)
    : montoAbs * Math.min(vos, 100) / 100;
  const vinculoActivo = !!vinculo && !esOtroGasto;
  // Qué falta para poder cargar: mismo criterio que las validaciones de
  // aceptar(), dicho como texto del botón en vez de un error a posteriori.
  const falta = !categoriaFinal ? (categoria === CATEGORIA_OTRA ? "Escribí la categoría nueva" : "Elegí una categoría")
    : esTransferencia && !descripcion.trim() ? "Contá qué fue"
    : compartido && recurrenciaTipo === "fija"
      && (!Number.isInteger(Number(recurrenciaCantidad)) || Number(recurrenciaCantidad) < 1) ? "Indicá cuántos meses"
    : compartido && modo !== "igual" && splitsInvalido
      ? (modo === "porcentaje" ? "Los % tienen que sumar 100" : "Los montos tienen que sumar el total")
    : null;
  // Cargar de un toque solo cuando no queda nada por decidir (Codex,
  // 11-dic-26): cuotas sugeridas, transferencias y pagos de Mis Pagos se
  // revisan en el panel -- "Sugiere N cuotas" es información, no decisión
  // (ver el comentario de esCompraCuotas).
  const aviso = vinculoActivo ? { texto: `¿Pago de ${vinculo.label}?`, icono: Link2, tono: "text-success" }
    : mov.cuotas > 1 ? { texto: `Sugiere ${mov.cuotas} cuotas`, icono: Layers, tono: "text-warning" }
    : esTransferencia ? { texto: `Transferencia ${esRecibida ? "recibida" : "enviada"}`, icono: esRecibida ? ArrowDownLeft : ArrowUpRight, tono: "text-warning" }
    : falta ? { texto: falta, icono: AlertTriangle, tono: "text-warning" }
    : null;
  const IconoFuente = esTransferencia ? (esRecibida ? ArrowDownLeft : ArrowUpRight) : mov.fuente === "MP" ? Wallet : CreditCard;
  const fuente = etiquetaFuente(mov.fuente);

  const elegirCompartido = (id) => {
    setCompartidoCon(id);
    setSplits({});
    setMenuCompartir(false);
  };

  // Bloqueo por advertencia (defensa en sesión, ver punto de arriba):
  // `advertido` llega del padre y gana incluso si esta fila se remonta
  // con datos frescos del servidor (el mismo id_mov todavía PENDIENTE) --
  // nunca vuelve a ofrecer "Cargar" mientras dure la sesión.
  if (advertido || resultado?.tipo === "advertencia") {
    return (
      <div className="border-b last:border-0 py-3 flex items-start gap-3 text-sm">
        <AlertTriangle className="h-4 w-4 shrink-0 text-warning mt-0.5" />
        <div className="min-w-0">
          <div className="truncate font-medium">{mov.detalle} · {fmtPesos(mov.monto)}</div>
          <div className="text-xs text-warning">
            {resultado?.texto || "Carga registrada, actualización pendiente — avisale a Martin."}
          </div>
        </div>
      </div>
    );
  }

  if (resultado?.tipo === "ignorado") {
    return (
      <div className={cn("border-b last:border-0 flex min-h-14 items-center gap-2 text-sm text-muted-foreground", saliendo && CLASES_SALIDA)}>
        <span className="min-w-0 flex-1 truncate"><s>{resultado.texto}</s> · ignorado</span>
        <Button type="button" variant="ghost" className="h-11 text-primary" onClick={deshacerIgnorar} disabled={!!enviando}>
          {enviando === "deshacer" ? <Loader2 className="h-4 w-4 animate-spin" /> : <Undo2 className="h-4 w-4" />} Deshacer
        </Button>
      </div>
    );
  }

  if (resultado) {
    return (
      <div className={cn("border-b last:border-0 flex min-h-14 items-center gap-2 text-sm", saliendo && CLASES_SALIDA)}>
        <Check className="h-4 w-4 shrink-0 text-success" />
        <span className="min-w-0 flex-1 truncate text-muted-foreground">{resultado.texto}</span>
        {resultado.tipo === "aceptado" && (
          <Button type="button" variant="ghost" className="h-11 text-primary" onClick={deshacerCarga} disabled={!!enviando}>
            {enviando === "deshacer" ? <Loader2 className="h-4 w-4 animate-spin" /> : <Undo2 className="h-4 w-4" />} Deshacer
          </Button>
        )}
      </div>
    );
  }

  const chip = (activo) => cn(
    "h-10 rounded-full px-3.5 text-sm font-medium transition-colors",
    activo ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground hover:text-foreground");
  // La elegida primero y, con ~25 categorías, solo unas pocas hasta tocar
  // "Ver todas": el panel no arranca con media pantalla de chips.
  const todasCategorias = [...new Set([categoria, mov.categoria_sugerida, ...categorias])]
    .filter((c) => c && c !== CATEGORIA_OTRA);
  const opcionesCategoria = verTodasCategorias ? todasCategorias : todasCategorias.slice(0, CATEGORIAS_VISIBLES);
  const mesesOpciones = [...mesesCercanos(0, 2)].reverse();
  if (!mesesOpciones.includes(mesCarga)) mesesOpciones.unshift(mesCarga);
  const tituloId = `pendiente-${mov.id}-titulo`;

  return (
    <div className="border-b last:border-0 py-4">
      <div className="grid grid-cols-[2.5rem_1fr_auto] gap-x-3">
        <span className={cn("row-span-2 flex h-10 w-10 items-center justify-center rounded-xl",
          esTransferencia ? "bg-warning-bg text-warning" : "bg-accent text-accent-foreground")}>
          <IconoFuente className="h-[18px] w-[18px]" aria-hidden="true" />
        </span>
        <button type="button" onClick={() => setAbierto(true)} className="min-w-0 truncate text-left font-medium">
          {mov.detalle}
        </button>
        <span className="self-center text-right text-base font-semibold tabular-nums">{fmtPesos(montoAbs)}</span>
        <div className="col-span-2 flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[13px] text-muted-foreground">
          <span>{[categoriaFinal, fuente, mov.fecha_real].filter(Boolean).join(" · ")}</span>
          {aviso && (
            <span className={cn("inline-flex items-center gap-1 font-medium", aviso.tono)}>
              <aviso.icono className="h-3.5 w-3.5" aria-hidden="true" />{aviso.texto}
            </span>
          )}
        </div>
        {error && !abierto && (
          <div role="alert" className="col-start-2 col-span-2 mt-2.5 flex items-center gap-2 rounded-xl bg-destructive/10 px-3 py-2 text-[13px] text-destructive">
            <AlertTriangle className="h-4 w-4 shrink-0" /><span className="flex-1">{error}</span>
            {!aviso && (
              <button type="button" className="inline-flex h-9 items-center gap-1 font-semibold" onClick={aceptar}>
                <RefreshCw className="h-3.5 w-3.5" /> Reintentar
              </button>
            )}
          </div>
        )}
        <div className="col-start-2 col-span-2 mt-2.5 flex items-center justify-between gap-2">
          {vinculoActivo ? <span /> : (
            <Popover open={menuCompartir} onOpenChange={setMenuCompartir}>
              <PopoverTrigger asChild>
                <button type="button" disabled={relaciones === null}
                  aria-label={compartido ? `Compartido con ${nombreDe(compartidoCon)}, cambiar` : `Compartir ${mov.detalle}`}
                  className={cn("inline-flex h-9 min-w-0 items-center gap-1.5 rounded-full pl-2.5 pr-2 text-[13px] font-medium transition-colors disabled:opacity-50",
                    compartido ? "bg-[var(--seccion-splitwise-bg)] text-[var(--seccion-splitwise)]" : "bg-muted text-muted-foreground")}>
                  {compartido ? <Users className="h-4 w-4 shrink-0" /> : <User className="h-4 w-4 shrink-0" />}
                  <span className="truncate">{compartido
                    ? <><b className="font-semibold">{nombreDe(compartidoCon)}</b> · tu parte {fmtPesos(parteMia)}</>
                    : "Solo yo"}</span>
                  <ChevronDown className="h-3.5 w-3.5 shrink-0 opacity-70" />
                </button>
              </PopoverTrigger>
              <PopoverContent align="start" className="w-56 gap-0 p-1.5">
                {[[COMPARTIDO_NO, "Solo yo"], ...(relaciones || []).map((r) => [r.user_id || r.id, `Con ${r.first_name || r.nombre}`])].map(([id, label]) => (
                  <button key={id} type="button" onClick={() => elegirCompartido(id)} aria-pressed={compartidoCon === id}
                    className={cn("flex h-11 w-full items-center gap-2.5 rounded-lg px-2.5 text-left text-sm hover:bg-muted",
                      compartidoCon === id && "font-semibold text-[var(--seccion-splitwise)]")}>
                    <span className={cn("flex h-6 w-6 items-center justify-center rounded-full text-[11px] font-bold",
                      id === COMPARTIDO_NO ? "bg-muted text-muted-foreground" : "bg-[var(--seccion-splitwise-bg)] text-[var(--seccion-splitwise)]")}>
                      {id === COMPARTIDO_NO ? <User className="h-3.5 w-3.5" /> : label.slice(4, 5)}
                    </span>
                    {label}
                    {compartidoCon === id && <Check className="ml-auto h-4 w-4" />}
                  </button>
                ))}
                <div className="my-1 border-t" />
                <button type="button" onClick={() => { setMenuCompartir(false); setAbierto(true); }}
                  className="flex h-11 w-full items-center justify-between rounded-lg px-2.5 text-sm text-muted-foreground hover:bg-muted">
                  Montos, % o varios meses <ChevronRight className="h-4 w-4" />
                </button>
              </PopoverContent>
            </Popover>
          )}
          <div className="flex shrink-0 items-center gap-1.5">
            <Button type="button" variant="ghost" onClick={rechazar} disabled={!!enviando}
                    className="h-11 w-11 p-0 text-muted-foreground" aria-label={`Ignorar ${mov.detalle}`}>
              {enviando === "rechazar" ? <Loader2 className="h-5 w-5 animate-spin" /> : <X className="h-5 w-5" />}
            </Button>
            {aviso ? (
              <Button type="button" variant="secondary" onClick={() => setAbierto(true)} className="h-11 rounded-full pl-4 pr-2.5 text-primary"
                      aria-label={`Revisar ${mov.detalle}`}>
                Revisar <ChevronRight className="h-4 w-4" />
              </Button>
            ) : (
              <Button type="button" onClick={aceptar} disabled={!!enviando} className="h-11 w-11 rounded-full p-0"
                      aria-label={`Cargar ${mov.detalle}`}>
                {enviando === "aceptar" ? <Loader2 className="h-5 w-5 animate-spin" /> : <Check className="h-5 w-5" />}
              </Button>
            )}
          </div>
        </div>
      </div>

      {abierto && (
        <PanelHoja tituloId={tituloId} onCerrar={() => setAbierto(false)}
          pie={vinculoActivo ? (
            <Button type="button" variant="secondary" className="h-12 flex-1 rounded-2xl" onClick={() => setAbierto(false)}>Cerrar</Button>
          ) : (
            <>
              <Button type="button" variant="secondary" className="h-12 rounded-2xl px-5 text-muted-foreground" onClick={rechazar} disabled={!!enviando}>
                {enviando === "rechazar" ? <Loader2 className="h-4 w-4 animate-spin" /> : "Ignorar"}
              </Button>
              <Button type="button" className="h-12 flex-1 rounded-2xl text-[15px]" onClick={aceptar} disabled={!!enviando || !!falta}>
                {enviando === "aceptar" ? <Loader2 className="h-5 w-5 animate-spin" /> : falta || `Cargar ${fmtPesos(montoAbs)}`}
              </Button>
            </>
          )}>
          <div className="flex items-center gap-3">
            <span className={cn("flex h-11 w-11 shrink-0 items-center justify-center rounded-xl",
              esTransferencia ? "bg-warning-bg text-warning" : "bg-accent text-accent-foreground")}>
              <IconoFuente className="h-5 w-5" aria-hidden="true" />
            </span>
            <div className="min-w-0">
              <h2 id={tituloId} className="truncate text-[17px] font-semibold">{mov.detalle}</h2>
              <p className="text-[13px] text-muted-foreground">
                {[mov.fecha_real, fuente, esTransferencia && `Transferencia ${esRecibida ? "recibida" : "enviada"}`].filter(Boolean).join(" · ")}
              </p>
            </div>
          </div>
          <div className="mt-3 text-[34px] font-semibold leading-tight tracking-tight tabular-nums">{fmtPesos(montoAbs)}</div>

          {vinculoActivo ? (
            <div className="mt-4 space-y-2">
              <p role="status" className="flex gap-2.5 rounded-2xl bg-success-bg p-3.5 text-sm text-success">
                <Link2 className="mt-0.5 h-4 w-4 shrink-0" />
                <span>
                  {montoYaActualizadoEnMisPagos
                    // Fallo parcial de "Usar": Mis Pagos ya quedó con el monto nuevo,
                    // preguntar "¿Qué valor dejamos?" contradecía el único botón.
                    ? <>Ya actualicé <strong>{vinculo.label}</strong> ({vinculo.mes}) en Mis Pagos a {fmtPesos(mov.monto)}. Falta terminar de vincular este movimiento.</>
                    : vinculo.exacto
                    ? <>Parece el pago de <strong>{vinculo.label}</strong> ({vinculo.mes}), que ya cargaste en Mis Pagos por el mismo monto. Si lo cargás como gasto, se cuenta dos veces.</>
                    : <>Parece el pago de <strong>{vinculo.label}</strong> ({vinculo.mes}), pero en Mis Pagos figura otro monto. ¿Cuál queda?</>}
                </span>
              </p>
              {vinculo.exacto || montoYaActualizadoEnMisPagos ? (
                // Tras un fallo parcial de "Usar", Mis Pagos ya tiene el monto
                // nuevo: "Dejar {cargado}" mentiría -- solo queda reintentar.
                <Button type="button" className="h-12 w-full rounded-2xl" disabled={!!enviando} onClick={() => vincular(false)}>
                  {enviando === "vincular" ? <Loader2 className="h-4 w-4 animate-spin" />
                    : montoYaActualizadoEnMisPagos ? "Reintentar vincular" : `Vincular con ${vinculo.label}`}
                </Button>
              ) : (
                <>
                  <button type="button" disabled={!!enviando} onClick={() => vincular(false)}
                    className="block w-full rounded-2xl p-3.5 text-left ring-1 ring-border transition-shadow hover:ring-2 hover:ring-primary disabled:opacity-60">
                    <span className="text-[13px] text-muted-foreground">Dejar lo que cargaste en Mis Pagos</span>
                    <b className="block text-xl font-semibold tabular-nums">{fmtPesos(vinculo.monto_cargado)}</b>
                  </button>
                  <button type="button" disabled={!!enviando} onClick={() => vincular(true)}
                    className="block w-full rounded-2xl p-3.5 text-left ring-1 ring-border transition-shadow hover:ring-2 hover:ring-primary disabled:opacity-60">
                    <span className="text-[13px] text-muted-foreground">Usar lo que salió de tu cuenta</span>
                    <b className="block text-xl font-semibold tabular-nums">{fmtPesos(mov.monto)}</b>
                  </button>
                </>
              )}
              {!montoYaActualizadoEnMisPagos && (
                <Button type="button" variant="ghost" className="h-11 w-full text-primary" disabled={!!enviando} onClick={() => setEsOtroGasto(true)}>
                  No, es otro gasto
                </Button>
              )}
              {error && (
                <p role="alert" className="text-sm text-destructive">
                  {error}
                  {montoYaActualizadoEnMisPagos && " Ya actualicé Mis Pagos -- reintentá vincular, no lo cargues como otro gasto."}
                </p>
              )}
            </div>
          ) : (
            <>
              {esTransferencia && (
                <Campo titulo="¿Qué fue?" htmlFor={`descripcion-${mov.id}`}>
                  <Input id={`descripcion-${mov.id}`} value={descripcion} placeholder="Ej.: alquiler, regalo, devolución"
                         onChange={(e) => setDescripcion(e.target.value)} className="h-11 rounded-xl" />
                </Campo>
              )}
              <Campo titulo="Categoría">
                <div className="flex flex-wrap gap-2" role="group" aria-label={`Categoría de ${mov.detalle}`}>
                  {opcionesCategoria.map((c) => (
                    <button key={c} type="button" className={chip(categoria === c)} aria-pressed={categoria === c} onClick={() => setCategoria(c)}>{c}</button>
                  ))}
                  {todasCategorias.length > opcionesCategoria.length && (
                    <button type="button" className={cn(chip(false), "bg-transparent text-primary ring-1 ring-border")} onClick={() => setVerTodasCategorias(true)}>
                      Ver todas ({todasCategorias.length})
                    </button>
                  )}
                  <button type="button" aria-pressed={categoria === CATEGORIA_OTRA} onClick={() => setCategoria(CATEGORIA_OTRA)}
                    className={cn(chip(categoria === CATEGORIA_OTRA), "inline-flex items-center gap-1", categoria !== CATEGORIA_OTRA && "bg-transparent ring-1 ring-border")}>
                    <Plus className="h-4 w-4" /> Otra
                  </button>
                </div>
                {categoria === CATEGORIA_OTRA && (
                  <Input value={categoriaNueva} onChange={(e) => setCategoriaNueva(e.target.value)} autoFocus
                         aria-label="Nombre de la categoría nueva" placeholder="Nombre de la categoría nueva" className="mt-2 h-11 rounded-xl" />
                )}
              </Campo>
              {/* es_compra_cuotas: decisión explícita, solo Sí/No (10-sep-26,
                  ver el comentario junto al estado). Una transferencia nunca
                  es "en cuotas". */}
              {!esTransferencia && (
                <Campo titulo="¿Compra en cuotas?">
                  <Segmentado ariaLabel={`Compra en cuotas: ${mov.detalle}`} valor={esCompraCuotas ? "si" : "no"}
                    onCambiar={(v) => setEsCompraCuotas(v === "si")} opciones={[["si", "Sí"], ["no", "No"]]} />
                  {mov.cuotas > 1 && (
                    <p className="mt-2 text-[13px] text-warning">
                      El resumen sugiere {mov.cuota_actual || 1}/{mov.cuotas} cuotas
                      {mov.monto_total ? ` (total ${fmtPesos(Number(mov.monto_total))})` : ""}. Confirmalo: a veces es un código del comercio.
                    </p>
                  )}
                </Campo>
              )}
              <Campo titulo="Mes" extra={mov.mes_sugerido && <span className="inline-flex items-center gap-1"><Star className="h-3 w-3 fill-warning text-warning" />sugerido por el cierre</span>}>
                <Segmentado ariaLabel="Mes de carga" valor={mesCarga} onCambiar={setMesCarga}
                  opciones={mesesOpciones.map((m) => [m, <>{m.replace("-", " ")}{m === mov.mes_sugerido && <Star className="h-3 w-3 fill-warning text-warning" aria-label="sugerido" />}</>])} />
              </Campo>
              <Campo titulo="Compartido">
                <div className="flex flex-wrap gap-2" role="group" aria-label={`Compartido con, para ${mov.detalle}`}>
                  {[[COMPARTIDO_NO, "Solo yo"], ...(relaciones || []).map((r) => [r.user_id || r.id, `Con ${r.first_name || r.nombre}`])].map(([id, label]) => (
                    <button key={id} type="button" aria-pressed={compartidoCon === id} onClick={() => elegirCompartido(id)}
                      className={cn(chip(false), compartidoCon === id && (id === COMPARTIDO_NO
                        ? "bg-primary text-primary-foreground hover:text-primary-foreground"
                        : "bg-[var(--seccion-splitwise-bg)] text-[var(--seccion-splitwise)] hover:text-[var(--seccion-splitwise)]"))}>
                      {label}
                    </button>
                  ))}
                </div>
                {compartido && (
                  <div className="mt-4 space-y-4">
                    <div>
                      <div className="flex h-2.5 overflow-hidden rounded-full bg-muted" aria-hidden="true">
                        <i className="block bg-primary transition-[width] duration-300" style={{ width: `${montoAbs ? parteMia / montoAbs * 100 : 0}%` }} />
                        <i className="block flex-1 bg-[var(--seccion-splitwise)] opacity-80" />
                      </div>
                      <div className="mt-1.5 flex justify-between text-[13px] text-muted-foreground">
                        <span>Vos <b className="font-semibold text-foreground tabular-nums">{fmtPesos(parteMia)}</b></span>
                        <span>{nombreDe(compartidoCon)} <b className="font-semibold text-[var(--seccion-splitwise)] tabular-nums">{fmtPesos(montoAbs - parteMia)}</b></span>
                      </div>
                    </div>
                    <Segmentado ariaLabel={`División de ${mov.detalle}`} valor={modo} onCambiar={setModo}
                      opciones={[["igual", "Mitad"], ["exacto", "Montos"], ["porcentaje", "Porcentaje"]]} />
                    {modo !== "igual" && (
                      <div className="space-y-2">
                        <div className="grid grid-cols-2 gap-2">
                          {[["__vos__", "Vos"], [compartidoCon, nombreDe(compartidoCon) || "La otra persona"]].map(([key, label]) => (
                            <label key={key} className="text-xs text-muted-foreground">
                              {label}
                              <Input type="number" inputMode="decimal" min="0" max={topeSplit} className="mt-1 h-11 rounded-xl"
                                     aria-label={`${modo === "porcentaje" ? "Porcentaje" : "Monto"} para ${label}`}
                                     value={splits[key] ?? ""} placeholder={modo === "porcentaje" ? "%" : "$"}
                                     onChange={(e) => setSplits((prev) => ({ ...prev, [key]: e.target.value }))} />
                            </label>
                          ))}
                        </div>
                        <div className={cn("text-xs", splitsInvalido ? "text-destructive" : "text-muted-foreground")}>
                          {modo === "porcentaje"
                            ? `Suman ${totalSplits}% (tienen que sumar 100%)`
                            : `Suman ${fmtPesos(totalSplits)} de ${fmtPesos(montoAbs)}`}
                        </div>
                      </div>
                    )}
                    <Campo titulo="¿Se repite?" sinMargen>
                      <Segmentado ariaLabel={`Modalidad de ${mov.detalle}`} valor={recurrenciaTipo} onCambiar={setRecurrenciaTipo}
                        opciones={[["unico", "Solo esta vez"], ["fija", "Varios meses"], ["mensual", "Cada mes"]]} />
                      {recurrenciaTipo === "fija" && (
                        <label className="mt-2 block text-xs text-muted-foreground" htmlFor={`recurrencia-cantidad-${mov.id}`}>
                          ¿Cuántos meses?
                          <Input id={`recurrencia-cantidad-${mov.id}`} type="number" min="1" inputMode="numeric" className="mt-1 h-11 rounded-xl"
                                 value={recurrenciaCantidad} onChange={(e) => setRecurrenciaCantidad(e.target.value)} />
                        </label>
                      )}
                    </Campo>
                  </div>
                )}
              </Campo>
              {error && <div role="alert" className="mt-4 rounded-xl bg-destructive/10 px-3 py-2 text-sm text-destructive">{error}</div>}
            </>
          )}
        </PanelHoja>
      )}
    </div>
  );
}

function etiquetaFuente(fuente = "") {
  if (fuente === "MP") return "Mercado Pago";
  if (fuente.startsWith("mails_")) return `Mail ${fuente.slice(6).toUpperCase()}`;
  return fuente;
}

function Campo({ titulo, extra, htmlFor, sinMargen, children }) {
  const Etiqueta = htmlFor ? "label" : "div";
  return (
    <div className={sinMargen ? "" : "mt-5"}>
      <div className="mb-2 flex items-baseline justify-between text-[13px] font-semibold text-muted-foreground">
        <Etiqueta htmlFor={htmlFor}>{titulo}</Etiqueta>
        {extra && <span className="text-xs font-medium">{extra}</span>}
      </div>
      {children}
    </div>
  );
}

function Segmentado({ opciones, valor, onCambiar, ariaLabel }) {
  return (
    <div role="group" aria-label={ariaLabel} className="flex gap-0.5 rounded-2xl bg-muted p-[3px]">
      {opciones.map(([v, label]) => (
        <button key={v} type="button" aria-pressed={valor === v} onClick={() => onCambiar(v)}
          className={cn("flex h-10 min-w-0 flex-1 items-center justify-center gap-1 rounded-xl px-2 text-sm font-medium text-muted-foreground transition-colors",
            valor === v && "bg-card text-foreground shadow-sm")}>
          {label}
        </button>
      ))}
    </div>
  );
}

const PERSONA_NUEVA = "__nueva__";

// Selector "¿de quién es esta tarjeta?" (26-ago-26, extraído de
// TarjetaPendienteRow) -- reusado también por CardSignatureRow para
// CAMBIAR una tarjeta ya tageada (pedido de Martin: "si hoy me confundo
// no hay vuelta atrás", toda función tiene que poder modificarse, no solo
// cargarse una vez). Solo la UI de elegir + `onElegido(body, etiqueta)` --
// el padre decide qué hacer con el resultado (queda en la lista, o sale
// con la animación de "Hoy confiable").
function SelectorPersonaTarjeta({ onElegido, enviando }) {
  const [relaciones, setRelaciones] = useState(null);
  const [personaElegida, setPersonaElegida] = useState("");
  const [nombreNuevo, setNombreNuevo] = useState("");
  const [error, setError] = useState(null);

  useEffect(() => {
    api.ledgerRelaciones().then((r) => setRelaciones(r.relaciones || [])).catch(() => setRelaciones([]));
  }, []);

  const confirmar = () => {
    if (!personaElegida) {
      setError("Elegí a quién le pertenece.");
      return;
    }
    if (personaElegida === PERSONA_NUEVA) {
      if (!nombreNuevo.trim()) {
        setError("Escribí el nombre.");
        return;
      }
      onElegido({ persona_nombre_nueva: nombreNuevo.trim() }, nombreNuevo.trim());
      return;
    }
    const persona = relaciones?.find((r) => r.id === personaElegida);
    onElegido({ persona_user_id: personaElegida }, persona?.first_name || "esa persona");
  };

  return (
    <div className="space-y-1">
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" variant="outline" disabled={enviando} onClick={() => onElegido({}, "vos")}>Es mía</Button>
        <Select value={personaElegida} onValueChange={setPersonaElegida} disabled={enviando || relaciones === null}>
          <SelectTrigger className="h-8 w-44"><SelectValue placeholder="Es de..." /></SelectTrigger>
          <SelectContent>
            {relaciones?.map((r) => <SelectItem key={r.user_id || r.id} value={r.user_id || r.id}>{r.first_name || r.nombre}</SelectItem>)}
            <SelectItem value={PERSONA_NUEVA}>Otra persona...</SelectItem>
          </SelectContent>
        </Select>
        {personaElegida === PERSONA_NUEVA && (
          <Input className="h-8 w-32" placeholder="Nombre" aria-label="Nombre de la nueva persona" value={nombreNuevo}
                 onChange={(e) => setNombreNuevo(e.target.value)} disabled={enviando} />
        )}
        {personaElegida && (
          <Button size="sm" disabled={enviando} onClick={confirmar}>
            {enviando && <Loader2 className="h-4 w-4 animate-spin" />} Confirmar
          </Button>
        )}
      </div>
      {error && <div className="text-xs text-destructive">{error}</div>}
    </div>
  );
}

// TarjetaPendienteRow (ago-26): reemplaza a la heurística vieja de
// "adivinar quién es el titular" (finance/bna_visa_pdf_parser.py::
// es_titular, borrada) -- ahora se lo preguntamos una vez al usuario. Un
// identificador (número de tarjeta o nombre truncado, según el banco) que
// todavía no está tageado en fincheck.card_signatures aparece acá; la
// respuesta queda guardada para siempre (ver POST /api/tarjetas/clasificar,
// y CardSignatureRow más abajo para cambiarla después).
function TarjetaPendienteRow({ pendiente, onResuelto }) {
  const [enviando, setEnviando] = useState(false);
  const [error, setError] = useState(null);
  // Confirmación inline (mismo patrón que MovimientoPendienteRow, "Hoy
  // confiable"): un toast solo no alcanzaba -- Martin reportó que después
  // de tocar "Confirmar" no quedaba claro si había andado. Muestra el
  // texto en la MISMA fila un rato antes de sacarla, en vez de confiar
  // en que se note un toast que puede aparecer lejos del dedo/mouse.
  const [resultado, setResultado] = useState(null);
  const [saliendo, setSaliendo] = useState(false);
  const toast = useToast();

  useEffect(() => {
    if (!resultado) return;
    const t1 = setTimeout(() => setSaliendo(true), DURACION_CONFIRMACION_MS);
    const t2 = setTimeout(() => onResuelto(), DURACION_CONFIRMACION_MS + DURACION_SALIDA_MS);
    return () => { clearTimeout(t1); clearTimeout(t2); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [resultado]);

  const elegir = async (body, etiqueta) => {
    setEnviando(true);
    setError(null);
    try {
      await api.tarjetasClasificar({ banco: pendiente.banco, identificador: pendiente.identificador, ...body });
      const mensaje = etiqueta === "vos"
        ? `"${pendiente.nombre_pdf}" marcada como tuya.`
        : `"${pendiente.nombre_pdf}" asignada a ${etiqueta}.`;
      toast(mensaje);
      setResultado(mensaje);
    } catch (e) {
      setError(e.message);
    } finally {
      setEnviando(false);
    }
  };

  if (resultado) {
    return (
      <div className={cn("flex items-center gap-2 rounded-xl border border-border p-3 text-sm", saliendo && CLASES_SALIDA)}>
        <Check className="h-4 w-4 shrink-0 text-success" />
        <span className="text-muted-foreground truncate">{resultado}</span>
      </div>
    );
  }

  return (
    <div className="space-y-2 rounded-xl border border-border p-3">
      <div className="text-sm">
        Encontramos <span className="font-medium">"{pendiente.nombre_pdf}"</span> ({pendiente.banco}, {fmtPesos(Number(String(pendiente.monto_texto).replace(/\./g, "").replace(",", ".")))} este mes) -- ¿de quién es?
      </div>
      <SelectorPersonaTarjeta onElegido={elegir} enviando={enviando} />
      {error && <div className="text-sm text-destructive">{error}</div>}
    </div>
  );
}

// CardSignatureRow (26-ago-26, pedido de Martin: "si hoy me confundo no
// hay vuelta atrás" -- toda función debe poder modificarse) -- lista
// TODAS las tarjetas ya tageadas (propias incluidas) con un "Cambiar" que
// reabre el mismo selector. tagear_card_signature ya hace upsert, así que
// reasignar reusa el mismo POST de siempre, sin endpoint nuevo de edición.
function CardSignatureRow({ signature, onCambiado }) {
  const [editando, setEditando] = useState(false);
  const [enviando, setEnviando] = useState(false);
  const [error, setError] = useState(null);
  const toast = useToast();

  const elegir = async (body, etiqueta) => {
    setEnviando(true);
    setError(null);
    try {
      await api.tarjetasClasificar({ banco: signature.banco, identificador: signature.identificador, ...body });
      toast(`Tarjeta ${signature.identificador} (${signature.banco}) reasignada a ${etiqueta === "vos" ? "vos" : etiqueta}.`);
      setEditando(false);
      onCambiado();
    } catch (e) {
      setError(e.message);
    } finally {
      setEnviando(false);
    }
  };

  return (
    <div className="space-y-2 rounded-lg border border-border/60 p-2.5 text-sm">
      <div className="flex items-center justify-between gap-2">
        <span className="min-w-0 truncate">
          Tarjeta {signature.identificador} ({signature.banco}) → <span className="font-medium">{signature.first_name || signature.persona_nombre}</span>
        </span>
        <Button size="sm" variant="outline" className="shrink-0" onClick={() => setEditando((v) => !v)}>
          {editando ? "Cancelar" : "Cambiar"}
        </Button>
      </div>
      {editando && <SelectorPersonaTarjeta onElegido={elegir} enviando={enviando} />}
      {error && <div className="text-xs text-destructive">{error}</div>}
    </div>
  );
}

// Reorganización ago-26 (auditoría de Gemini): antes vivía escondida en un
// <details> dentro de "Subir resumen de tarjeta" (Registros/Herramientas) --
// es configuración de metadatos ("qué persona es cada tarjeta"), no una
// tarea del flujo diario de carga, así que se mudó a Ajustes.
export function TarjetasIdentificadasCard() {
  const [signatures, setSignatures] = useState(null);

  // catch silencioso -> vacío (mismo patrón que ledgerRelaciones en
  // CargarGasto/Movimientos/Registros y MisTarjetasCard más abajo): es
  // metadata secundaria, no bloquea con un error como sí hace la categoría
  // obligatoria (ver categoriasError en CargarGasto.jsx). Indistinguible de
  // un "no tenés nada" real -- si eso deja de ser aceptable, agregar un
  // estado de error explícito en vez de tratarlo como bug aislado acá.
  const cargarSignatures = () => {
    api.tarjetasSignatures().then((r) => setSignatures(r.signatures || [])).catch(() => setSignatures([]));
  };

  useEffect(() => { cargarSignatures(); }, []);

  return (
    <div className="space-y-2">
      {signatures === null && <div className="text-sm text-muted-foreground">Cargando...</div>}
      {signatures?.length === 0 && <div className="text-sm text-muted-foreground">Todavía no identificaste ninguna tarjeta.</div>}
      {signatures?.map((s) => (
        <CardSignatureRow key={`${s.banco}-${s.identificador}`} signature={s} onCambiado={cargarSignatures} />
      ))}
    </div>
  );
}

function TarjetaPropiaRow({ tarjeta, onCambiado }) {
  const [editando, setEditando] = useState(false);
  const [valor, setValor] = useState(tarjeta.nickname || "");
  const [enviando, setEnviando] = useState(false);
  const [error, setError] = useState(null);
  const toast = useToast();

  const guardar = async () => {
    setEnviando(true);
    setError(null);
    try {
      await api.tarjetasRenombrar(tarjeta.id, valor.trim());
      toast(`Tarjeta renombrada a "${valor.trim() || tarjeta.etiqueta}".`);
      setEditando(false);
      onCambiado();
    } catch (e) {
      setError(e.message);
    } finally {
      setEnviando(false);
    }
  };

  return (
    <div className="space-y-2 rounded-lg border border-border/60 p-2.5 text-sm">
      <div className="flex items-center justify-between gap-2">
        <span className="min-w-0 truncate">
          <span className="font-medium">{tarjeta.etiqueta}</span>
          {tarjeta.last4 && <span className="text-muted-foreground"> ···{tarjeta.last4}</span>}
        </span>
        <Button size="sm" variant="outline" className="shrink-0" onClick={() => setEditando((v) => !v)}>
          {editando ? "Cancelar" : "Renombrar"}
        </Button>
      </div>
      {editando && (
        <div className="flex items-center gap-2">
          <Input
            value={valor}
            onChange={(e) => setValor(e.target.value)}
            placeholder={`${tarjeta.issuer || ""} ${tarjeta.network}`.trim()}
            aria-label={`Nuevo nombre para ${tarjeta.etiqueta}`}
            className="h-8"
          />
          <Button size="sm" onClick={guardar} disabled={enviando}>
            {enviando && <Loader2 className="h-3.5 w-3.5 animate-spin" />} Guardar
          </Button>
        </div>
      )}
      {error && <div className="text-xs text-destructive">{error}</div>}
    </div>
  );
}

// Pedido de Martin (2-sep-26): poder ponerle un nombre propio a cada
// tarjeta ("Visa BNA") para distinguirla de la de otro usuario del mismo
// grupo con la misma red (Dani también tiene una "VISA", de Santander) --
// antes Cuotas/Vencimientos/Registros solo mostraban la red pelada.
export function MisTarjetasCard() {
  const [tarjetas, setTarjetas] = useState(null);

  // catch silencioso -> vacío: mismo patrón que cargarSignatures arriba.
  const cargarTarjetas = () => {
    api.tarjetasPropias().then((r) => setTarjetas(r.tarjetas || [])).catch(() => setTarjetas([]));
  };

  useEffect(() => { cargarTarjetas(); }, []);

  return (
    <div className="space-y-2">
      {tarjetas === null && <div className="text-sm text-muted-foreground">Cargando...</div>}
      {tarjetas?.length === 0 && <div className="text-sm text-muted-foreground">Todavía no tenés tarjetas propias identificadas.</div>}
      {tarjetas?.map((t) => (
        <TarjetaPropiaRow key={t.id} tarjeta={t} onCambiado={cargarTarjetas} />
      ))}
    </div>
  );
}

function ResultadoImportacionPdf({ resultado }) {
  const fecha = (valor) => valor ? valor.split("-").reverse().join("/") : "No detectada";
  // Santander (a diferencia de Visa/Mastercard/MP del BNA) nunca calcula
  // cierre/vencimiento -- "solo itemiza consumos" a propósito (ver
  // services/pdf_estado_cuenta.py::procesar_pdf_santander). Su resultado
  // ni siquiera trae esas claves, así que se pueden ocultar en vez de
  // mostrar "No informado"/"No detectada" como si fuera un dato que
  // debería estar y faltó.
  const trackeaPeriodo = "fecha_cierre" in resultado;
  const resueltos = (resultado.resueltos_por_mail?.length || 0) + (resultado.resueltos_por_cuota?.length || 0);
  const faltantes = Object.entries(resultado.campos_completos || {})
    .filter(([, ok]) => !ok)
    .map(([campo]) => campo.replaceAll("_", " "));
  const conObservaciones = resultado.reconciliado === false
    || resultado.vencimiento_actualizado === false
    || resultado.todo_reconocido === false
    || resultado.titular_coincide === false;

  return (
    <div className={cn("rounded-xl border p-3 text-xs", conObservaciones ? "border-warning/50 bg-warning/5" : "border-success/40 bg-success/5")} role="status">
      <div className="flex items-center gap-2 text-sm font-semibold">
        {conObservaciones
          ? <AlertTriangle className="h-4 w-4 text-warning" />
          // Pop sutil solo en el éxito limpio (efecto puntual, pedido de
          // Martin) -- una observación/advertencia no merece el mismo refuerzo.
          : <Check className="h-4 w-4 text-success motion-safe:animate-in motion-safe:zoom-in-50 motion-safe:duration-300" />}
        {conObservaciones ? "Resumen procesado con observaciones" : "Resumen procesado correctamente"}
      </div>
      <dl className="mt-2 grid grid-cols-2 gap-x-4 gap-y-1 text-muted-foreground">
        <div><dt className="inline font-medium text-foreground">Tarjeta: </dt><dd className="inline">{resultado.tipo}</dd></div>
        {trackeaPeriodo && (
          <>
            <div><dt className="inline font-medium text-foreground">Período: </dt><dd className="inline">{resultado.mes || "No informado"}</dd></div>
            <div><dt className="inline font-medium text-foreground">Cierre: </dt><dd className="inline">{fecha(resultado.fecha_cierre)}</dd></div>
            <div><dt className="inline font-medium text-foreground">Vencimiento: </dt><dd className="inline">{fecha(resultado.fecha_vencimiento)}</dd></div>
          </>
        )}
        <div><dt className="inline font-medium text-foreground">Total: </dt><dd className="inline">{fmtPesos(resultado.saldo_actual ?? resultado.total_declarado ?? 0)}</dd></div>
        <div><dt className="inline font-medium text-foreground">Consumos nuevos: </dt><dd className="inline">{resultado.consumos || 0}</dd></div>
        <div><dt className="inline font-medium text-foreground">Resueltos solos: </dt><dd className="inline">{resueltos}</dd></div>
        <div><dt className="inline font-medium text-foreground">Suma del PDF: </dt><dd className="inline">{resultado.reconciliado ? "Coincide" : "No coincide"}</dd></div>
      </dl>
      {resultado.titular_coincide === false && (
        <p className="mt-2 font-medium text-destructive">Ojo: el resumen es de "{resultado.titular}", no coincide con tu cuenta. Revisá antes de aceptar los pendientes.</p>
      )}
      {resultado.vencimiento_actualizado === false && (
        <p className="mt-2 font-medium text-warning">No se actualizó el vencimiento en Hoy.</p>
      )}
      {faltantes.length > 0 && (
        <p className="mt-1 text-muted-foreground">Campos no reconocidos: {faltantes.join(", ")}.</p>
      )}
    </div>
  );
}

export function SubirResumenCards({ onSubido }) {
  const [subiendoPdf, setSubiendoPdf] = useState(false);
  const [fasePdf, setFasePdf] = useState(null);
  // "Seguir usando la app" (28-nov-26, pedido de Martin): en cola/procesando
  // el job ya está a salvo en el servidor -- el cartel deja de bloquear y
  // queda un aviso chico; el resultado se presenta igual al terminar.
  const [pdfEnSegundoPlano, setPdfEnSegundoPlano] = useState(false);
  const seguirUsandoRef = useRef(null);
  // Foco (auditorías UI 29-nov/2-dic-26): el cartel se enfoca una sola vez al
  // abrirse (un ref inline lo re-enfocaba en cada render, sacándole el foco a
  // "Seguir usando la app"), y al pasar a segundo plano el foco va al aviso
  // chico en vez de caer al <body>.
  const enfocarCartel = useCallback((el) => el?.focus(), []);
  const avisoSegundoPlanoRef = useRef(null);
  const enfocarAvisoRef = useRef(false);
  const [jobFallido, setJobFallido] = useState(null);
  const [jobEnProceso, setJobEnProceso] = useState(null);
  // 24-ago-26 (pedido real de Martin, con poca señal en el celular): si la
  // subida falla, guardamos el File ya elegido para poder reintentar con
  // un botón, sin obligar a volver al selector de archivos del celular.
  const [archivoFallido, setArchivoFallido] = useState(null);
  // Reemplaza a window.confirm() (hallazgo real: un confirm nativo del
  // navegador no puede seguir ningún token de DESIGN.md, y el resto de la
  // app ya usa ConfirmDialog para todo lo demás -- esta era la única
  // excepción). Guarda el archivo pendiente de consentimiento.
  const [pidiendoConsentimiento, setPidiendoConsentimiento] = useState(null);
  const [resultadoPdf, setResultadoPdf] = useState(null);
  // ago-26: tarjetas del PDF sin tagear todavía (ver TarjetaPendienteRow) --
  // solo Visa/Mastercard lo llenan, Santander/MP quedan siempre en [].
  // Persistido en fincheck.card_pending (26-ago-26, bug real reportado por
  // Martin: antes solo vivía en la respuesta de ESE upload puntual, en
  // memoria -- salir de Registros y volver la hacía desaparecer sin forma
  // de retomarla salvo resubir el mismo PDF). Se recarga del servidor (no
  // se arma a mano con la respuesta del upload) para que sea siempre un
  // espejo fiel de lo que de verdad sigue pendiente en la base.
  const [pendientesClasificar, setPendientesClasificar] = useState([]);
  const toast = useToast();
  const montadoRef = useRef(true);

  useEffect(() => {
    if (pdfEnSegundoPlano && enfocarAvisoRef.current) {
      enfocarAvisoRef.current = false;
      avisoSegundoPlanoRef.current?.focus();
    }
  }, [pdfEnSegundoPlano]);

  useEffect(() => {
    montadoRef.current = true;
    return () => { montadoRef.current = false; };
  }, []);

  const cargarPendientes = useCallback(() => {
    api.tarjetasPendientes().then((r) => setPendientesClasificar(r.pendientes || []))
      // Antes tragaba el error en silencio -- una falla transitoria (cold
      // start de Cloud Run, 429/500) dejaba la lista en [] sin ningún aviso
      // (hallazgo real, auditoría UX 21-sep-26). Solo notifica: no hay un
      // estado de error dedicado para esta lista chica dentro del PDF.
      .catch((e) => toast(`No pude cargar las tarjetas pendientes de clasificar: ${e.message}`, "error"));
  }, [toast]);

  useEffect(() => {
    cargarPendientes();
  }, [cargarPendientes]);

  const presentarResultado = useCallback((r, archivoOrigen = null) => {
    setJobEnProceso(null);
    cargarPendientes();
    if (r.requiere_consentimiento) {
      if (archivoOrigen) setPidiendoConsentimiento(archivoOrigen);
      else toast("El banco no fue reconocido. Volvé a elegir el PDF para autorizar su revisión.", "warning");
      return;
    }
    setResultadoPdf(r);
    const resueltos = (r.resueltos_por_mail?.length || 0) + (r.resueltos_por_cuota?.length || 0);
    if (!r.titular_coincide) {
      toast(`Ojo: el resumen es de "${r.titular}", no coincide con tu cuenta. Revisá antes de aceptar los pendientes.`, "error");
    } else if (r.consumos > 0 && !r.reconciliado) {
      toast(`${r.consumos} consumo(s) de ${r.tipo} quedaron pendientes, pero la suma (${fmtPesos(r.total_parseado)}) no coincide con el total del PDF (${fmtPesos(r.total_declarado)}). Puede faltar o sobrar algo -- revisá antes de aceptar todo.`, "warning");
    } else if (r.consumos > 0 && resueltos > 0) {
      toast(`${r.consumos} consumo(s) de ${r.tipo} quedaron pendientes en Registros (${resueltos} más ya se completaron solos).`);
    } else if (r.consumos > 0) {
      toast(`${r.consumos} consumo(s) de ${r.tipo} quedaron pendientes en Registros.`);
    } else if (resueltos > 0) {
      toast(`Los ${resueltos} consumo(s) de ${r.tipo} ya se completaron solos -- no quedó nada pendiente.`);
    } else {
      toast("No encontré consumos nuevos en ese resumen.", "warning");
    }
    onSubido();
  }, [cargarPendientes, onSubido, toast]);
  const presentarResultadoRef = useRef(presentarResultado);
  const toastRef = useRef(toast);

  useEffect(() => {
    presentarResultadoRef.current = presentarResultado;
    toastRef.current = toast;
  }, [presentarResultado, toast]);

  useEffect(() => {
    let vigente = true;
    const recuperar = () => api.reanudarPdfResumen?.((estado) => {
      if (vigente) { setSubiendoPdf(true); setFasePdf(estado); setPdfEnSegundoPlano(Boolean(api.pdfEnSegundoPlano?.())); }
    })
      .then((r) => {
        if (vigente && r) {
          presentarResultadoRef.current(r);
          api.confirmarPdfResumenVisto?.();
        }
      })
      .catch((e) => {
        if (!vigente) return;
        if (e.pdfJobFailed) {
          setJobFallido(e.pdfJobId);
          toastRef.current(`No pude recuperar la importación: ${e.message}`, "error");
        } else if (e.pdfJobPending) {
          setJobEnProceso(e.pdfJobId);
          toastRef.current("El resumen sigue procesándose. No hace falta volver a subirlo.", "warning");
        } else {
          toastRef.current(`No pude recuperar la importación: ${e.message}`, "error");
        }
      })
      .finally(() => { if (vigente) { setSubiendoPdf(false); setFasePdf(null); } });
    recuperar();
    const sincronizar = (e) => { if (e.key === "fincheck-pdf-import-job" && e.newValue) recuperar(); };
    window.addEventListener("storage", sincronizar);
    return () => { vigente = false; window.removeEventListener("storage", sincronizar); };
  }, []);

  // Único botón para cualquier resumen (ago-14, pedido de Martin: "que no
  // haya una opción para Santander y otra para BNA y MP") -- el backend ya
  // auto-detecta el banco/tarjeta por contenido del PDF.
  const procesarArchivo = async (archivo) => {
    setSubiendoPdf(true);
    setPdfEnSegundoPlano(false);
    setFasePdf("uploading");
    setJobFallido(null);
    setJobEnProceso(null);
    setArchivoFallido(null);
    setResultadoPdf(null);
    try {
      const r = await api.importarPdfResumen(archivo, undefined, setFasePdf);
      if (!montadoRef.current) return;
      presentarResultado(r, archivo);
      api.confirmarPdfResumenVisto?.();
    } catch (e2) {
      if (!montadoRef.current) return;
      if (e2.pdfJobPending) {
        setJobEnProceso(e2.pdfJobId);
        toast("El resumen sigue procesándose. No hace falta volver a subirlo.", "warning");
      } else {
        toast(`No pude leer el PDF: ${e2.message}`, "error");
        if (e2.pdfJobFailed) setJobFallido(e2.pdfJobId);
        else if (!e2.pdfJobId) setArchivoFallido(archivo);
      }
    } finally {
      if (montadoRef.current) {
        setSubiendoPdf(false);
        setFasePdf(null);
      }
    }
  };

  const reintentarJob = async () => {
    if (!jobFallido) return;
    setSubiendoPdf(true);
    setPdfEnSegundoPlano(false);
    setFasePdf("queued");
    try {
      const r = await api.reintentarPdfResumen(jobFallido, setFasePdf);
      if (!montadoRef.current) return;
      setJobFallido(null);
      presentarResultado(r);
      api.confirmarPdfResumenVisto?.(jobFallido);
    } catch (e) {
      if (!montadoRef.current) return;
      if (e.pdfJobPending) {
        setJobFallido(null);
        setJobEnProceso(e.pdfJobId);
        toast("El resumen sigue procesándose. No hace falta volver a subirlo.", "warning");
      } else {
        toast(`No pude reintentar el resumen: ${e.message}`, "error");
        if (e.pdfJobFailed) setJobFallido(e.pdfJobId);
      }
    } finally {
      if (montadoRef.current) {
        setSubiendoPdf(false);
        setFasePdf(null);
      }
    }
  };

  const subirPdf = (e) => {
    const archivo = e.target.files?.[0];
    e.target.value = ""; // permite volver a elegir el mismo archivo si hay que reintentar
    if (!archivo) return;
    procesarArchivo(archivo);
  };

  const confirmarConsentimiento = async () => {
    const archivo = pidiendoConsentimiento;
    setPidiendoConsentimiento(null);
    setSubiendoPdf(true);
    setFasePdf("uploading");
    try {
      const r = await api.importarPdfResumen(archivo, true, setFasePdf);
      toast(
        r.enviado_para_revision
          ? "Gracias, lo vamos a revisar para sumar tu banco. Volvé a subirlo en unos días."
          : "No pude enviarlo para revisión, probá de nuevo en un rato.",
        "warning",
      );
      // Único de los 4 caminos que resuelven un job de PDF (subida normal,
      // reintento, recuperación y este) que no llamaba confirmarPdfResumenVisto
      // (23-sep-26, gap real encontrado al investigar la recuperación de
      // estado): si el envío a revisión pasó por la cola async (job_id en
      // localStorage), quedaba sin ack -- la próxima vez que se abría
      // Registros, reanudarPdfResumen lo re-presentaba como si fuera un
      // resumen nuevo sin consumos ("No encontré consumos nuevos"), pisando
      // el mensaje correcto de "lo vamos a revisar".
      api.confirmarPdfResumenVisto?.();
    } catch (e2) {
      if (e2.pdfJobPending) {
        setJobEnProceso(e2.pdfJobId);
        toast("El resumen sigue procesándose. No hace falta volver a subirlo.", "warning");
      } else {
        toast(`No pude leer el PDF: ${e2.message}`, "error");
        if (e2.pdfJobFailed) setJobFallido(e2.pdfJobId);
        else if (!e2.pdfJobId) setArchivoFallido(archivo);
      }
    } finally {
      setSubiendoPdf(false);
      setFasePdf(null);
    }
  };

  return (
    <div className="space-y-2 rounded-xl border border-border p-3">
      <div className="text-sm font-semibold">Subir resumen de tarjeta</div>
      <div className="text-xs text-muted-foreground">Formatos actuales: BNA, Santander, MP. Si tenés otro, subilo así lo sumamos -- cada consumo queda pendiente acá abajo para revisar.</div>
      <div className="flex items-center gap-2">
        {/* input real oculto con sr-only, no `hidden`/display:none (hallazgo
            de accesibilidad real): display:none saca el input del tab order
            por completo -- un usuario de teclado no podía ni llegar a esta
            acción, la única de la card. sr-only lo mantiene focuseable;
            focus-within en el label lleva el anillo de foco al botón
            visible en vez de a un elemento invisible. */}
        <label className={buttonVariants({ variant: "outline", size: "sm", className: `focus-within:ring-3 focus-within:ring-ring/50 ${subiendoPdf ? "pointer-events-none opacity-60" : ""}` })}>
          {subiendoPdf && <Loader2 className="h-4 w-4 animate-spin" />} Elegir PDF
          <input type="file" accept="application/pdf" className="sr-only" onChange={subirPdf} disabled={subiendoPdf} />
        </label>
        {(jobFallido || archivoFallido) && !subiendoPdf && (
          jobFallido
            ? <Button size="sm" variant="outline" onClick={reintentarJob}>Reintentar</Button>
            :
          <Button size="sm" variant="outline" onClick={() => procesarArchivo(archivoFallido)}>
            Reintentar
          </Button>
        )}
      </div>
      {/* Etapa 3 del checklist de completitud (26-ago-26, pedido de Martin):
          un cartel BLOQUEANTE, no solo un texto bajo el botón (24-ago-26,
          primer intento -- insuficiente, el resto de la pantalla seguía
          usable y una demora real por Etapa 2 -- Claude aprendiendo un
          campo de un formato nuevo, ver _resolver_campo_faltante en
          services/pdf_estado_cuenta.py -- se podía confundir con que "no
          pasó nada"). No se puede saber ANTES de la respuesta si esta
          subida en particular va a necesitar el fallback a Claude (todo
          pasa en el mismo request síncrono) -- el mensaje es honesto sobre
          eso: cubre el caso común (rápido) y el de un formato nuevo (más
          lento) sin prometer de más. Mismo overlay que ConfirmDialog. Mientras
          sube no es dismisseable; en cola/procesando ofrece "Seguir usando
          la app" (28-nov-26), porque el texto ya decía "Podés cerrar". */}
      {subiendoPdf && !pdfEnSegundoPlano && (
        <div className="fixed inset-0 z-[120] bg-black/40 backdrop-blur-[2px] flex items-end sm:items-center justify-center p-4 animate-in fade-in duration-150">
          {/* role/aria (auditoría a11y 30-oct-26): el overlay copiaba el look
              de ConfirmDialog sin su semántica -- un lector de pantalla no
              anunciaba el progreso de la subida. */}
          <div role="dialog" aria-modal="true" aria-labelledby="subir-pdf-estado" aria-describedby="subir-pdf-detalle" tabIndex={-1} ref={enfocarCartel}
               // Retener Tab acá evita que el teclado salga a la pantalla de
               // atrás (auditoría a11y 13/17-nov-26); el único control es
               // "Seguir usando la app", cuando está.
               onKeyDown={(e) => { if (e.key === "Tab") { e.preventDefault(); seguirUsandoRef.current?.focus(); } }}
               className="w-full max-w-md rounded-2xl bg-card text-card-foreground shadow-2xl ring-1 ring-foreground/10 p-6 text-center outline-none animate-in fade-in zoom-in-95 slide-in-from-bottom-2 duration-200">
            <Loader2 className="h-6 w-6 mx-auto animate-spin text-primary" aria-hidden="true" />
            <div id="subir-pdf-estado" role="status" aria-live="polite" className="mt-3 text-sm font-semibold">
              {fasePdf === "uploading" ? "Subiendo el resumen..." : fasePdf === "queued" ? "Resumen en cola..." : "Procesando el resumen..."}
            </div>
            <p id="subir-pdf-detalle" className="mt-1.5 text-sm text-muted-foreground leading-relaxed">
              {fasePdf === "uploading"
                ? "No cierres esta pantalla todavía. Te avisaremos apenas el archivo quede guardado de forma segura."
                : fasePdf === "queued"
                  ? "Ya quedó encolado de forma segura. Podés cerrar: el procesamiento continuará."
                  : "El servidor está leyendo y conciliando el PDF. Podés cerrar y recuperaremos el resultado cuando vuelvas."}
            </p>
            {fasePdf !== "uploading" && (
              <Button ref={seguirUsandoRef} variant="outline" className="mt-4 w-full" onClick={() => { enfocarAvisoRef.current = true; setPdfEnSegundoPlano(true); api.marcarPdfEnSegundoPlano?.(); }}>
                Seguir usando la app
              </Button>
            )}
          </div>
        </div>
      )}
      {subiendoPdf && pdfEnSegundoPlano && (
        <div ref={avisoSegundoPlanoRef} tabIndex={-1} role="status" aria-live="polite" className="outline-none flex items-center gap-2 rounded-lg border border-border bg-muted/40 p-3 text-xs text-muted-foreground">
          <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin" aria-hidden="true" />
          Procesando el resumen en segundo plano. Te avisamos acá cuando termine.
        </div>
      )}
      {archivoFallido && !subiendoPdf && (
        <div className="text-xs text-muted-foreground">"{archivoFallido.name}" quedó listo -- probá Reintentar antes de volver a elegirlo.</div>
      )}
      {jobEnProceso && !subiendoPdf && (
        <div role="status" aria-live="polite" className="rounded-lg border border-warning/40 bg-warning/10 p-3 text-xs text-muted-foreground">
          Seguimos procesando tu resumen. No hace falta volver a subirlo; recuperaremos el resultado cuando vuelvas a esta pantalla.
        </div>
      )}
      {resultadoPdf && <ResultadoImportacionPdf resultado={resultadoPdf} />}
      {pendientesClasificar.map((p) => (
        <TarjetaPendienteRow
          key={`${p.banco}-${p.identificador}`}
          pendiente={p}
          onResuelto={() => setPendientesClasificar((prev) => prev.filter((x) => x !== p))}
        />
      ))}
      <ConfirmDialog
        open={!!pidiendoConsentimiento}
        title="Banco no reconocido"
        description='No reconocemos este formato de resumen (¿es de otro banco?). ¿Autorizás que lo analicemos para sumar soporte? Se comparte solo con el administrador de Fincheck.'
        confirmLabel="Autorizar"
        onConfirm={confirmarConsentimiento}
        onCancel={() => setPidiendoConsentimiento(null)}
      />
    </div>
  );
}

// AVISOS RESUELTOS (ago-14, pedido de Martin: "habría que crear un lugar en
// la webapp donde se pueda ver y editar cada decisión"). Es la lista de
// decisiones sobre los avisos de MP y los mails, no la de gastos (esa es
// Movs): por eso cada fila dice adónde fue a parar (10-dic-26). IGNORADO y
// VINCULADO se pueden reabrir acá (reabrir un vínculo deshace su pago en
// Mis Pagos); CARGADO ya generó un gasto real y se deshace con /deshacer.
const ESTADO_LABEL = {
  PENDIENTE: "Pendiente", CARGADO: "Cargado en Movs", CARGADO_SIN_LEDGER: "Cargado en Movs",
  IGNORADO: "Rechazado", VINCULADO: "Vinculado",
};
const ESTADO_COLOR = {
  PENDIENTE: "text-warning", CARGADO: "text-success", CARGADO_SIN_LEDGER: "text-success",
  IGNORADO: "text-muted-foreground", VINCULADO: "text-success",
};
const REABRIBLE = new Set(["IGNORADO", "VINCULADO"]);

function etiquetaEstado(m) {
  if (m.estado === "VINCULADO" && m.vinculo) {
    return `Vinculado a ${m.vinculo.label || m.vinculo.concepto}${m.vinculo.mes ? ` (${m.vinculo.mes})` : ""} en Mis Pagos`;
  }
  return ESTADO_LABEL[m.estado] || m.estado;
}

export function HistorialMovimientosCard({ onResuelto, version = 0 }) {
  const [items, setItems] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [reabriendo, setReabriendo] = useState(null);
  const [aDeshacer, setADeshacer] = useState(null);
  const toast = useToast();

  // Limpia el error previo (si no, un reintento exitoso seguía mostrando la
  // pantalla de error) y solo muestra skeletons si no hay lista que conservar:
  // reemplazarla en un refresh destruía el botón enfocado (foco perdido).
  const cargar = () => {
    setError(null);
    if (!items.length) setLoading(true);
    api.movimientosHistorial()
      .then(setItems)
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false));
  };

  // `version` sube cada vez que Hoy resuelve un aviso: sin esto la lista
  // quedaba vieja hasta recargar la página.
  // Sin setState sincrónico en el cuerpo del efecto (react-hooks/
  // set-state-in-effect, mismo patrón que Pagos.jsx): el estado se toca
  // solo cuando responde la API.
  useEffect(() => {
    api.movimientosHistorial()
      .then((r) => { setItems(r); setError(null); })
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false));
  }, [version]);

  const reabrir = async (m) => {
    const id = m.id;
    setReabriendo(id);
    try {
      const res = await api.reabrirMovimiento(id);
      toast(m.estado === "VINCULADO"
        ? (res?.pago_quitado
          ? "Aviso devuelto a pendiente; quité su pago de Mis Pagos."
          : "Aviso devuelto a pendiente. Mis Pagos no cambia: ese pago no lo había registrado el vínculo.")
        : "Movimiento devuelto a pendiente.");
      onResuelto?.();
      cargar();
    } catch (e) {
      toast(`No pude reabrirlo: ${e.message}`, "error");
    } finally {
      setReabriendo(null);
    }
  };

  // Deshacer la carga completa (11-dic-26): vuelve a pendientes en Hoy para
  // aprobarlo de nuevo editando. Pide confirmar porque borra el gasto y su
  // parte en Compartido.
  const deshacerCarga = async (m) => {
    setADeshacer(null);
    setReabriendo(m.id);
    try {
      const res = await api.deshacerCargaMovimiento(m.id);
      toast(`Carga deshecha: ${m.detalle} volvió a pendientes.${textoAjustes(res)}`);
      onResuelto?.();
      cargar();
    } catch (e) {
      toast(`No pude deshacer la carga: ${e.message}`, "error");
    } finally {
      setReabriendo(null);
    }
  };

  if (loading) return (
    <div className="divide-y divide-border/60">
      {Array.from({ length: 4 }).map((_, i) => (
        <div key={i} className="flex items-center justify-between gap-3 py-2">
          <div className="min-w-0 flex-1 space-y-1.5">
            <Skeleton className="h-4 w-2/3" />
            <Skeleton className="h-3 w-1/3" />
          </div>
          <Skeleton className="h-4 w-16 shrink-0" />
        </div>
      ))}
    </div>
  );
  if (error) return (
    <div role="alert" className="space-y-2 py-4 text-sm">
      <p className="text-destructive">Error: {error}</p>
      <Button size="sm" variant="outline" onClick={cargar}><RefreshCw className="h-4 w-4" /> Reintentar</Button>
    </div>
  );
  if (!items.length) return <EmptyState icon={History} title="Sin avisos resueltos" description="Acá van quedando las decisiones sobre los avisos de Mercado Pago y los mails. Un rechazado o vinculado se puede volver a pendiente, y uno cargado se puede deshacer para aprobarlo de nuevo." />;

  return (
    <div className="divide-y divide-border/60">
      {items.map((m) => (
        <div key={m.id} className="flex items-center justify-between gap-3 py-2 text-sm">
          <div className="min-w-0">
            <div className="truncate">{m.detalle || "(sin detalle)"}</div>
            <div className="text-xs text-muted-foreground">
              {/* fecha_resolucion/fecha_deteccion (hallazgo real): el backend
                  ya las devuelve pero no se mostraban -- sin fecha, "cuándo
                  pasó esto" no tenía respuesta en una lista de hasta 100
                  ítems mezclados. Se muestra solo el día (los primeros 10
                  caracteres de "DD/MM/YYYY HH:MM:SS"), no la hora. */}
              {(m.fecha_resolucion || m.fecha_deteccion) && <>{(m.fecha_resolucion || m.fecha_deteccion).slice(0, 10)} · </>}
              {m.fuente} · {fmtPesos(Number(m.monto) || 0)} · <span className={ESTADO_COLOR[m.estado] || ""}>{etiquetaEstado(m)}</span>
            </div>
          </div>
          {REABRIBLE.has(m.estado) && (
            <Button size="sm" variant="outline" onClick={() => reabrir(m)} disabled={reabriendo === m.id}>
              {reabriendo === m.id && <Loader2 className="h-4 w-4 animate-spin" />} Volver a pendiente
            </Button>
          )}
          {(m.estado === "CARGADO" || m.estado === "CARGADO_SIN_LEDGER") && (
            <Button size="sm" variant="outline" onClick={() => setADeshacer(m)} disabled={reabriendo === m.id}
                    aria-label={`Deshacer la carga de ${m.detalle || "este aviso"}`}>
              {reabriendo === m.id ? <Loader2 className="h-4 w-4 animate-spin" /> : <Undo2 className="h-4 w-4" />} Deshacer carga
            </Button>
          )}
        </div>
      ))}
      <ConfirmDialog
        open={!!aDeshacer}
        title="¿Deshacer esta carga?"
        description={aDeshacer ? `"${aDeshacer.detalle}" — ${fmtPesos(Number(aDeshacer.monto) || 0)}. Se borran el gasto y lo compartido, y vuelve a pendientes para que lo apruebes de nuevo. Si una parte está en un mes cerrado de Compartido, ese mes no se toca: queda un ajuste en el mes abierto.` : ""}
        confirmLabel="Deshacer carga"
        onConfirm={() => deshacerCarga(aDeshacer)}
        onCancel={() => setADeshacer(null)}
      />
    </div>
  );
}

// "Quedó un ajuste en dic-26" cuando parte de lo compartido estaba en un mes
// cerrado (ver services/deshacer_carga_db.py).
function textoAjustes(res) {
  const ajustes = res?.ajustes || [];
  if (!ajustes.length) return "";
  const meses = [...new Set(ajustes.map((a) => a.periodo_original))].join(", ");
  const destino = [...new Set(ajustes.map((a) => a.periodo_ajuste))].join(", ");
  return ` Como ${meses} ya estaba cerrado en Compartido, quedó un ajuste en ${destino}.`;
}

export function LedgerPendientesBanner({ onResuelto }) {
  const [items, setItems] = useState([]);
  const [reintentando, setReintentando] = useState(null);
  const [error, setError] = useState(null);
  const toast = useToast();

  const [reconsultando, setReconsultando] = useState(false);
  // Mismo criterio que DeshacerCard (auditoría UX 16-nov-26): el aviso no
  // desaparece mientras se vuelve a consultar, y el botón muestra que está
  // trabajando.
  const cargar = useCallback(() => {
    setReconsultando(true);
    return api.movimientosPendientesLedger()
      .then((r) => { setItems(r); setError(null); })
      .catch((e) => setError(e.message))
      .finally(() => setReconsultando(false));
  }, []);

  useEffect(() => {
    api.movimientosPendientesLedger()
      .then(setItems)
      .catch((e) => setError(e.message));
  }, []);

  const reintentar = async (id) => {
    if (reintentando) return;
    setReintentando(id);
    setError(null);
    try {
      await api.reintentarLedgerMovimiento(id);
      setItems((actuales) => actuales.filter((item) => item.id !== id));
      toast("Gasto compartido correctamente.");
      onResuelto?.();
    } catch (e) {
      setError(e.message);
    } finally {
      setReintentando(null);
    }
  };

  if (error && !items.length) {
    return (
      <div role="alert" className="space-y-3 rounded-xl border border-warning/40 bg-warning/10 p-4">
        <p className="text-sm font-semibold">No se pudo comprobar si hay gastos pendientes de compartir.</p>
        <Button size="sm" variant="outline" onClick={cargar} disabled={reconsultando}>
          {reconsultando && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}
          {reconsultando ? "Consultando..." : "Volver a consultar"}
        </Button>
      </div>
    );
  }

  if (!items.length) return null;

  return (
    <div role="alert" className="space-y-3 rounded-xl border border-warning/40 bg-warning/10 p-4">
      <div className="flex items-start gap-2">
        <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warning" />
        <div>
          <div className="text-sm font-semibold">Hay gastos que no se pudieron compartir</div>
          <p className="text-xs text-muted-foreground">El gasto personal ya está cargado. Reintentá solamente el paso de Compartido.</p>
        </div>
      </div>
      {items.map((item) => (
        <div key={item.id} className="flex items-center justify-between gap-3 rounded-lg bg-card/70 p-3 text-sm">
          <div className="min-w-0">
            <div className="truncate font-medium">{item.detalle || "(sin detalle)"}</div>
            <div className="text-xs text-muted-foreground">{fmtPesos(Number(item.monto) || 0)}</div>
          </div>
          <Button size="sm" variant="outline" onClick={() => reintentar(item.id)} disabled={!!reintentando}>
            {reintentando === item.id ? <Loader2 className="h-4 w-4 animate-spin" /> : <RefreshCw className="h-4 w-4" />}
            Reintentar
          </Button>
        </div>
      ))}
      {error && <p className="text-xs text-destructive">{error}</p>}
    </div>
  );
}
