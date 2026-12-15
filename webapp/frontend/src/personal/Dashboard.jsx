import { useCallback, useEffect, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { Loader2, RefreshCw } from "lucide-react";
import { api, esRespuestaStale } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { PagosWorkspace } from "./Pagos";
import { SubirResumenCards, HistorialMovimientosCard, LedgerPendientesBanner } from "./Registros";
import { ParaHoyCard } from "./DashboardParaHoy";
import { recalcularAccionables, recalcularTotal } from "./paraHoyTotal";
import ProyeccionTab from "./Proyeccion";
import { ResumenSegment } from "./DashboardResumen";
import { CuotasSegment } from "./DashboardCuotas";
import { CategoriasSegment } from "./DashboardCategorias";
import { FinanzasPillNav, CollapsibleCard } from "./DashboardShared";
import { AnimatedTab } from "@/common/AnimatedTab";
import { SEG_POR_PATH, PATH_POR_SEG, useColapsadas } from "./dashboardRouting";
import { Skeleton } from "@/components/ui/skeleton";

// ─────────────────────────────────────────────────────────────────────────────
// DASHBOARD -- orquesta las sub-vistas de "Hoy" (para_hoy, sin sub-nav
// propia) y "Finanzas" (resumen/cuotas/categorias/proyeccion/pagos, con
// FinanzasPillNav), cada una en su propio archivo (DashboardParaHoy/
// DashboardResumen/DashboardCuotas/DashboardCategorias/Proyeccion, más
// Pagos.jsx que ya era archivo aparte). Este componente se queda con:
// routing de segmento, fetch de datos, y el estado que se comparte entre
// sub-vistas (mesSel persiste al cambiar de segmento a propósito, mismo
// criterio que ya tenían mesActivoPagos/desdeTraslado).
// ─────────────────────────────────────────────────────────────────────────────

function DashboardTab({ perfil, onPendientesChange }) {
  const tieneFamilia = perfil?.tiene_familia !== false;
  const location = useLocation();
  const navigate = useNavigate();
  const seg = SEG_POR_PATH[location.pathname] || "para_hoy";
  const setSeg = (nuevoSeg) => navigate(PATH_POR_SEG[nuevoSeg] || "/");
  // dataCache (ago-11): antes cada cambio de segmento pedía todo de nuevo
  // por red, aunque ya se hubiera visto hace 10 segundos -- ida y vuelta
  // Resumen→Cuotas→Resumen disparaba 2 requests de más y un parpadeo de
  // "Cargando..." cada vez. Ahora se guarda el último dato bueno POR
  // segmento; si ya está, se muestra al instante mientras se refresca en
  // segundo plano (sin loading), en vez de re-derivar "data" desde un
  // único state compartido entre 3 formas distintas de respuesta (eso sí
  // hubiera sido un riesgo real: un re-render con el "seg" ya cambiado
  // pero el "data" todavía con la forma del segmento anterior).
  const [dataCache, setDataCache] = useState({}); // { resumen, cuotas, categorias }
  const data = dataCache[seg];
  const [error, setError] = useState(null);
  // staleError (hallazgo real, auditoría 18-sep): antes, si ya había datos
  // cacheados, una falla del refresh en segundo plano se descartaba en
  // silencio -- la pantalla seguía mostrando el dato viejo como si fuera
  // vigente, sin aviso ni forma de reintentar. Separado de `error` (que
  // sigue tapando toda la pantalla cuando NO hay ningún dato todavía).
  const [staleError, setStaleError] = useState(null);
  const [loading, setLoading] = useState(true);
  const [recargarToken, setRecargarToken] = useState(0);
  // segActualRef: el efecto de abajo dispara un fetch por cada "seg" pero no
  // los cancela -- si el usuario navega rápido (resumen→cuotas→resumen), una
  // respuesta vieja puede resolver después de la nueva y pisar loading/error
  // del segmento que se está viendo ahora. dataCache sí se puede actualizar
  // siempre (está indexado por seg, no hay pisada posible), pero loading/error
  // son compartidos entre los 3 segmentos, así que solo se tocan si el efecto
  // que resuelve sigue siendo el del segmento actual.
  const segActualRef = useRef(seg);
  useEffect(() => { segActualRef.current = seg; }, [seg]);
  // Scroll a top en cada cambio de segmento (hallazgo real): <main> en
  // App.jsx es el único elemento que scrollea (nunca el documento) y nunca
  // remonta entre Resumen/Cuotas/Categorías/Proyección/Pagos -- sin esto,
  // el scroll de la sección anterior se arrastraba a la nueva (ej. abrir
  // "Cuotas activas" al fondo de Cuotas y tocar "Categ." aterrizaba a mitad
  // de scroll, con el hero y el toggle fuera de vista).
  useEffect(() => {
    // scrollTop directo, no .scrollTo() (jsdom no lo implementa y rompía
    // los tests) -- mismo efecto, más compatible.
    const main = document.querySelector("main");
    if (main) main.scrollTop = 0;
  }, [seg]);
  const [mesSel, setMesSel] = useState(null);
  const [colapsadas, toggleColapsada] = useColapsadas();
  const [verTotalGeneralCuotas, setVerTotalGeneralCuotas] = useState(false);
  const [paraHoy, setParaHoy] = useState(null);
  const [loadingParaHoy, setLoadingParaHoy] = useState(false);
  const [errorParaHoy, setErrorParaHoy] = useState(null);
  const [ledgerRefresh, setLedgerRefresh] = useState(0);
  // advertidos ("Hoy confiable", ago-26): ids de movimientos donde
  // aceptarMovimiento devolvió advertencia -- defensa adicional en la
  // sesión (el backend ya tiene su propio guard de idempotencia
  // persistente, el upsert de Postgres por (user_id, source, external_ref),
  // ver services/personal_data_db.py::upsert_transaccion_con_resultado),
  // para que la fila no vuelva a ofrecer "Cargar" aunque un refetch la
  // traiga de nuevo como PENDIENTE. Se pierde en un refresh de página a
  // propósito -- ver conversación de diseño, no se persiste en localStorage.
  const [advertidos, setAdvertidos] = useState(() => new Set());

  // Sub-pestañas de Categorías: "actual" (un mes, ranking de siempre) vs.
  // "comparar" (dos meses lado a lado). mesComp1Sel/mesComp2Sel arrancan en
  // null y se resuelven contra data.meses más abajo, mismo patrón que
  // mesSel/mesElegido.
  const [catModo, setCatModo] = useState("actual");
  const [mesComp1Sel, setMesComp1Sel] = useState(null);
  const [mesComp2Sel, setMesComp2Sel] = useState(null);

  // Adicionales de la tarjeta compartida (antes PagosTab, fusionado acá
  // jul-26; ago-26 simplificado a solo el monto informativo, ver
  // services/adicionales.py) -- se trae en paralelo al resumen, no solo
  // cuando seg==="pagos", para no tener que mostrar un loading nuevo la
  // primera vez que se toca esa sub-vista. mesPagos arranca en null: se
  // completa recién con la respuesta de /api/mes-activo (el mes YA
  // cargado en RESUMEN, no la fecha calendario -- distinto de
  // mesActual(), ver services/adicionales.py::mes_mas_reciente_en_resumen).
  const [mesPagos, setMesPagos] = useState(null);
  const [mesActivoPagos, setMesActivoPagos] = useState(null);
  // Meses reales de RESUMEN para acotar el selector de Mis Pagos -- mismo
  // hallazgo que en Movimientos.jsx (5-sep-26): tras el corte de RESUMEN a
  // partir de ago-26, elegir un mes viejo en este selector tiraba abajo la
  // pantalla con el error crudo del backend ("El mes X no existe en
  // RESUMEN") en vez de no ofrecerlo. null mientras carga o si falla, y
  // SelectMes cae a su rango de calendario de siempre.
  const [mesesDisponiblesPagos, setMesesDisponiblesPagos] = useState(null);
  const [adicionales, setAdicionales] = useState(null);
  const [loadingPagos, setLoadingPagos] = useState(true);
  const [errorPagos, setErrorPagos] = useState(null);

  // Preview de la próxima Visa/Mastercard (mails del BNA ya detectados +
  // cuotas ya sabidas), ANTES de que llegue el resumen oficial en PDF --
  // RESUMEN_PROYECTADO existía como Sheet desde jul-26 sin forma de verlo
  // sin abrirlo a mano (jul-29). Dani (sin MAILS_BNA) recibe
  // disponible=false -- la card ni se muestra en ese caso.
  const [proyectado, setProyectado] = useState(null);
  const [proyectadoError, setProyectadoError] = useState(null);

  // Reintentar (auditoría UX 19-28 nov-26): las cards de Resumen con error
  // no ofrecían volver a consultar sin recargar la app.
  const cargarProyectado = useCallback(() => {
    setProyectadoError(null);
    api.proyectado().then(setProyectado).catch((e) => { setProyectado(null); setProyectadoError(e.message); });
  }, []);

  useEffect(() => {
    if (seg !== "cuotas" && seg !== "resumen") return;
    queueMicrotask(cargarProyectado);
  }, [seg, cargarProyectado]);

  const [resumenSemanal, setResumenSemanal] = useState(null);
  const [resumenSemanalError, setResumenSemanalError] = useState(null);

  const cargarResumenSemanal = useCallback(() => {
    setResumenSemanalError(null);
    api.resumenSemanal()
      .then((dato) => { setResumenSemanal(dato); setResumenSemanalError(null); })
      .catch((e) => { setResumenSemanal(null); setResumenSemanalError(e.message); });
  }, []);

  useEffect(() => {
    if (seg !== "resumen") return;
    queueMicrotask(cargarResumenSemanal);
  }, [seg, cargarResumenSemanal]);

  // adicionalesReqRef (code review, 4-sep-26): mismo patrón que reqRef en
  // Movimientos.jsx -- cambiar de mes rápido en el selector de Pagos podía
  // dejar visibles los adicionales de un mes que ya no es el elegido, si la
  // respuesta de ese mes viejo llegaba después que la del nuevo.
  const adicionalesReqRef = useRef(0);
  const buscarAdicionales = async (mesBuscado = mesPagos) => {
    const idPedido = ++adicionalesReqRef.current;
    setLoadingPagos(true);
    setErrorPagos(null);
    try {
      const r = await api.adicionales(mesBuscado);
      if (adicionalesReqRef.current === idPedido) setAdicionales(r.adicionales);
    } catch (e) {
      if (adicionalesReqRef.current === idPedido) setErrorPagos(e.message);
    } finally {
      if (adicionalesReqRef.current === idPedido) setLoadingPagos(false);
    }
  };

  // Badge de pendientes en la tab bar (mockup del reorg ago-11, aprobado por
  // Martin): "Hoy" pasó de sub-vista a destino de nivel superior, así que el
  // contador ya no puede vivir en el nav interno de Dashboard -- se lo pasa
  // a App.jsx, que sí renderiza la tab bar. Se notifica junto con setParaHoy
  // (no en un efecto aparte reaccionando a paraHoy) para no disparar un
  // setState encadenado en cada fetch.
  const cargarParaHoy = (enfocarError = false) => {
    enfocarErrorParaHoyRef.current = enfocarError;
    // Reintento manual: limpiar el error para que un segundo fallo con el
    // MISMO mensaje vuelva a disparar el efecto de foco (si no, setState con
    // el mismo string no cambia nada y el foco cae a <body>).
    if (enfocarError) setErrorParaHoy(null);
    setLoadingParaHoy(true);
    return api.paraHoy()
      .then((d) => { setParaHoy(d); setErrorParaHoy(null); onPendientesChange?.(recalcularAccionables(d)); })
      .catch((e) => setErrorParaHoy(e.message))
      .finally(() => setLoadingParaHoy(false));
  };

  // Foco tras reintento fallido (mismo patrón que Movimientos.jsx): el
  // botón "Reintentar" se desmonta al pasar por loading y vuelve a aparecer
  // en un nodo nuevo -- sin esto, el foco se perdía y volvía a <body>.
  // enfocarErrorParaHoyRef solo se pone en true desde los botones de
  // Reintentar, nunca desde la carga inicial ni los refrescos silenciosos
  // (onResuelto/onRefresh/onSubido) para no robar el foco sin que el
  // usuario lo pida.
  const errorParaHoyRef = useRef(null);
  const enfocarErrorParaHoyRef = useRef(false);
  useEffect(() => {
    if (!errorParaHoy || !enfocarErrorParaHoyRef.current) return;
    enfocarErrorParaHoyRef.current = false;
    errorParaHoyRef.current?.focus();
  }, [errorParaHoy]);

  // Mismo patrón para el error de carga de Resumen/Cuotas/Categorías
  // (auditoría UI 28-oct-26): el bloque `error && !data` se desmonta al pasar
  // por el skeleton y, si el reintento vuelve a fallar, el foco caía a <body>.
  const errorRef = useRef(null);
  const enfocarErrorRef = useRef(false);
  useEffect(() => {
    if (!error || !enfocarErrorRef.current) return;
    enfocarErrorRef.current = false;
    errorRef.current?.focus();
  }, [error]);

  // quitarMovimientoLocal ("Hoy confiable", ago-26): retira un movimiento
  // resuelto SIN volver a pedir /api/para-hoy -- la mutación (aceptar/
  // rechazar) ya invalidó la caché GET entera (ver api.js), así que la
  // próxima navegación real trae la fuente fresca sola; no hace falta un
  // refetch inmediato solo para esta pantalla.
  const [historialVersion, setHistorialVersion] = useState(0);
  const quitarMovimientoLocal = (id) => {
    // Una aceptación compartida puede haber quedado CARGADO_SIN_LEDGER.
    // Al terminar la confirmación inline, refrescamos el banner durable.
    setLedgerRefresh((valor) => valor + 1);
    setHistorialVersion((valor) => valor + 1);
    setParaHoy((prev) => {
      if (!prev) return prev;
      const siguiente = { ...prev, movimientos: (prev.movimientos || []).filter((m) => m.id !== id) };
      const total = recalcularTotal(siguiente);
      onPendientesChange?.(recalcularAccionables(siguiente));
      return { ...siguiente, total };
    });
  };
  const marcarAdvertenciaLocal = (id) => setAdvertidos((prev) => new Set(prev).add(id));

  useEffect(() => {
    const necesitaResumen = ["resumen", "cuotas", "categorias"].includes(seg);
    if (necesitaResumen) {
      const yaCacheado = seg in dataCache;
      if (!yaCacheado) queueMicrotask(() => setLoading(true));
      queueMicrotask(() => setStaleError(null));
      const cargarDatos = seg === "cuotas"
        ? api.cuotas
        : seg === "categorias" ? api.dashboardCategorias : api.resumen;
      cargarDatos()
        .then((d) => {
          setDataCache((prev) => ({ ...prev, [seg]: d }));
          if (segActualRef.current !== seg) return;
          // Bug real (auditoría 19-sep): request() puede resolver con el
          // último dato cacheado cuando el refresh falla (429/502/503/504)
          // -- indistinguible de un éxito real si no se chequea el flag.
          // Antes esto limpiaba el aviso como si la actualización hubiera
          // funcionado, mostrando cifras viejas como si fueran actuales.
          if (esRespuestaStale(d)) {
            setStaleError("No se pudo actualizar. Mostrando el último dato disponible.");
          } else {
            setError(null);
            setStaleError(null);
          }
        })
        // Si ya había datos cacheados, una falla del refresh en segundo
        // plano no borra lo que se está mostrando -- se queda con el
        // último dato bueno en vez de tirar la pantalla abajo, pero SÍ
        // avisa (staleError) y ofrece reintentar -- antes se descartaba en
        // silencio, dejando el dato viejo presentado como vigente (hallazgo
        // real, auditoría 18-sep). El chequeo contra segActualRef evita
        // además que una respuesta tardía de un segmento del que ya te
        // fuiste pise el loading/error del segmento que estás viendo ahora
        // (ver comentario en la declaración del ref).
        .catch((e) => {
          if (segActualRef.current !== seg) return;
          if (yaCacheado) setStaleError(e.message);
          else setError(e.message);
        })
        .finally(() => { if (segActualRef.current === seg) setLoading(false); });
    } else {
      // Mismo motivo que el queueMicrotask de arriba: evitar un setState
      // sincrónico dentro del cuerpo del efecto.
      queueMicrotask(() => setLoading(false));
    }

    if (["para_hoy", "pagos"].includes(seg)) {
      queueMicrotask(() => setLoadingPagos(true));
      api.mesActivo()
        .then(({ mes }) => {
          setMesActivoPagos(mes);
          setMesPagos(mes);
          return seg === "pagos" ? api.adicionales(mes) : null;
        })
        .then((r) => { if (r) setAdicionales(r.adicionales); })
        .catch((e) => { setAdicionales(null); setErrorPagos(e.message); })
        .finally(() => setLoadingPagos(false));
    }
    if (seg === "pagos" && mesesDisponiblesPagos === null) {
      api.mesesDisponibles().then((r) => setMesesDisponiblesPagos(r.meses || [])).catch(() => {});
    }
    // El contador debe seguir visible desde cualquier segmento. El endpoint
    // y sus lecturas de Sheets tienen caché, por lo que navegar no multiplica
    // lecturas remotas dentro de la ventana vigente.
    queueMicrotask(cargarParaHoy);
    // dataCache a propósito fuera de deps: solo se LEE (yaCacheado) para
    // decidir si mostrar loading, nunca dispara el efecto de nuevo -- igual
    // que si dependiera de sí mismo, entraría en loop (el efecto escribe
    // dataCache, dataCache en deps dispararía el efecto de nuevo).
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [seg, recargarToken]);

  // "Hoy" (reorg ago-11): fusión de la ex-"Para hoy" + ex-"Registros" --
  // ParaHoyCard ya cubre la lista de movimientos pendientes Y las conexiones
  // MP/Gmail (misma fuente, /api/para-hoy), así que Registros no necesita
  // repetirlas -- lo único que aportaba de más eran los dos importadores de
  // PDF (SubirResumenCards), que quedan siempre visibles debajo, sin
  // depender de si hay conexiones o pendientes. Sin sub-nav propia: es un
  // destino de nivel superior, no un grupo con más pestañas adentro.
  if (seg === "para_hoy") return (
    <div className="space-y-4">
      <LedgerPendientesBanner key={ledgerRefresh} onResuelto={cargarParaHoy} />
      {loadingParaHoy && !paraHoy
        ? (
          <div className="space-y-3 rounded-3xl bg-card p-5 ring-1 ring-foreground/[0.06] shadow-sm">
            <Skeleton className="h-5 w-40" />
            {Array.from({ length: 3 }).map((_, i) => (
              <div key={i} className="flex items-center justify-between gap-3 py-1">
                <Skeleton className="h-4 w-2/3" />
                <Skeleton className="h-4 w-14 shrink-0" />
              </div>
            ))}
          </div>
        )
        : errorParaHoy && !paraHoy
        ? (
          <div ref={errorParaHoyRef} tabIndex={-1} role="alert" className="space-y-3 py-10 text-center text-sm outline-none rounded-md focus-visible:ring-[3px] focus-visible:ring-ring/50">
            <p className="text-destructive">Error: {errorParaHoy}</p>
            <Button size="sm" variant="outline" onClick={() => cargarParaHoy(true)} disabled={loadingParaHoy}>
              {loadingParaHoy ? <Loader2 className="h-4 w-4 animate-spin" /> : <RefreshCw className="h-4 w-4" />} Reintentar
            </Button>
          </div>
        )
        : <>
            {errorParaHoy && (
              <div ref={errorParaHoyRef} tabIndex={-1} role="alert" className="flex items-center justify-between gap-3 rounded-2xl bg-card p-3 text-sm ring-1 ring-foreground/[0.06] outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50">
                <p className="text-destructive">No pude actualizar Hoy; estás viendo datos anteriores. ({errorParaHoy})</p>
                <Button size="sm" variant="outline" onClick={() => cargarParaHoy(true)} disabled={loadingParaHoy}>
                  {loadingParaHoy ? <Loader2 className="h-4 w-4 animate-spin" /> : <RefreshCw className="h-4 w-4" />} Reintentar
                </Button>
              </div>
            )}
            <ParaHoyCard data={paraHoy} mesActivoPagos={mesActivoPagos} onRefresh={cargarParaHoy}
                        onQuitarMovimiento={quitarMovimientoLocal} onAdvertencia={marcarAdvertenciaLocal}
                        advertidos={advertidos} colapsadas={colapsadas} toggleColapsada={toggleColapsada} />
          </>}
      <SubirResumenCards onSubido={cargarParaHoy} />
      <CollapsibleCard
        id="para-hoy-historial" colapsadas={colapsadas} onToggle={toggleColapsada} defaultCollapsed
        title="Avisos resueltos" description="Qué pasó con cada aviso de Mercado Pago y los mails. Los gastos están en Movs"
      >
        <HistorialMovimientosCard onResuelto={cargarParaHoy} version={historialVersion} />
      </CollapsibleCard>
    </div>
  );

  if (seg === "proyeccion") return (
    <div className="space-y-4">
      <FinanzasPillNav seg={seg} setSeg={setSeg} />
      <ProyeccionTab colapsadas={colapsadas} toggleColapsada={toggleColapsada} irAPagos={() => navigate(`${PATH_POR_SEG.pagos || "/pagos"}?concepto=__nuevo__`)} />
    </div>
  );

  if (seg === "pagos") return (
    <div className="space-y-4">
      <FinanzasPillNav seg={seg} setSeg={setSeg} />
      <PagosWorkspace mes={mesPagos}
                       onMesChange={(v) => { setMesPagos(v); buscarAdicionales(v); }}
                       mesesDisponibles={mesesDisponiblesPagos}
                       adicionales={adicionales} loading={loadingPagos} error={errorPagos} />
    </div>
  );

  // Skeleton en vez de spinner (efecto puntual, pedido de Martin) -- forma
  // genérica de "card hero + 2 stats" que se parece a las tres sub-vistas
  // (Resumen/Cuotas/Categorías comparten ese patrón), en vez de una pantalla
  // en blanco con un ícono girando.
  // loading && !data (hallazgo de Codex, code review): `loading` es
  // compartido entre los 3 segmentos (ver comentario de segActualRef en el
  // efecto de arriba) -- cambiar rápido a un segmento YA cacheado mientras
  // el anterior seguía en vuelo podía dejar `loading` en true un rato más,
  // tapando con el skeleton datos que en realidad ya estaban disponibles en
  // dataCache. Mismo criterio que MisPagosCard/CompartidoCard: el loading
  // state solo importa cuando todavía no hay ningún dato que mostrar.
  if (loading && !data) return (
    <div className="space-y-4">
      <div className="space-y-4 rounded-3xl bg-card p-5 ring-1 ring-foreground/[0.06] shadow-sm">
        <Skeleton className="h-3 w-24" />
        <Skeleton className="h-9 w-40" />
        <div className="grid grid-cols-2 gap-4 pt-2">
          <Skeleton className="h-10 w-full" />
          <Skeleton className="h-10 w-full" />
        </div>
      </div>
      <Skeleton className="h-24 w-full rounded-3xl" />
    </div>
  );
  // && !data, mismo motivo que arriba: un error de un segmento abandonado
  // (uno del que ya te fuiste) no debe tapar datos cacheados del segmento
  // actual, que sí están disponibles y son válidos.
  if (error && !data) return (
    <div ref={errorRef} tabIndex={-1} role="alert" className="space-y-3 py-10 text-center text-sm outline-none rounded-md focus-visible:ring-[3px] focus-visible:ring-ring/50">
      <p className="text-destructive">Error: {error}</p>
      <Button size="sm" variant="outline" onClick={() => { enfocarErrorRef.current = true; setError(null); setRecargarToken((v) => v + 1); }} disabled={loading}>
        {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <RefreshCw className="h-4 w-4" />} Reintentar
      </Button>
    </div>
  );
  if (!data) return null;

  const meses = [...data.meses].reverse();
  const ultimoMes = data.meses[data.meses.length - 1];
  const mesElegido = mesSel && data.meses.includes(mesSel) ? mesSel : ultimoMes;

  return (
    <div className="space-y-4">
      <FinanzasPillNav seg={seg} setSeg={setSeg} />

      {staleError && (
        <div role="status" aria-live="polite" className="flex items-center justify-between gap-3 rounded-2xl border border-warning/40 bg-warning/10 px-3 py-2 text-xs">
          <span>No se pudo actualizar. Mostrando el último dato disponible.</span>
          <Button size="sm" variant="outline" className="shrink-0" onClick={() => setRecargarToken((v) => v + 1)} disabled={loading}>
            {loading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />} Reintentar
          </Button>
        </div>
      )}

      {/* key={seg} remonta al cambiar de sub-tab (Resumen/Cuotas/Categorías),
          así el fade-in+slide se retriggerea -- único momento animado acá
          a propósito (ver craft-floor: "un momento autorizado, no efectos
          dispersos"), no se animan filas/números individuales. */}
      <AnimatedTab key={seg}>
        {seg === "resumen" && (
          <ResumenSegment
            data={data} mesElegido={mesElegido} meses={meses} setMesSel={setMesSel} tieneFamilia={tieneFamilia}
            proyectado={proyectado} proyectadoError={proyectadoError} onReintentarProyectado={cargarProyectado}
            resumenSemanal={resumenSemanal} resumenSemanalError={resumenSemanalError} onReintentarSemanal={cargarResumenSemanal}
            colapsadas={colapsadas} toggleColapsada={toggleColapsada} navigate={navigate}
          />
        )}

        {seg === "cuotas" && (
          <CuotasSegment
            data={data} mesElegido={mesElegido} meses={meses} setMesSel={setMesSel}
            colapsadas={colapsadas} toggleColapsada={toggleColapsada}
            verTotalGeneralCuotas={verTotalGeneralCuotas} setVerTotalGeneralCuotas={setVerTotalGeneralCuotas}
          />
        )}

        {seg === "categorias" && (
          <CategoriasSegment
            data={data} mesElegido={mesElegido} meses={meses} setMesSel={setMesSel}
            catModo={catModo} setCatModo={setCatModo}
            mesComp1Sel={mesComp1Sel} setMesComp1Sel={setMesComp1Sel}
            mesComp2Sel={mesComp2Sel} setMesComp2Sel={setMesComp2Sel}
            colapsadas={colapsadas} toggleColapsada={toggleColapsada}
          />
        )}
      </AnimatedTab>
    </div>
  );
}

export default DashboardTab;
