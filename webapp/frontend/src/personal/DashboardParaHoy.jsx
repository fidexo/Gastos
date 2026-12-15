import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ConfirmDialog";
import { AlertTriangle, CalendarClock, Check, PlusCircle, WifiOff } from "lucide-react";
import { api } from "@/lib/api";
import { useToast } from "@/components/toast-context";
import { fmtPesos } from "@/common/format";
import { mesActual, sumarMes } from "@/common/dates";
import { MovimientoPendienteRow } from "./Registros";
import { CollapsibleCard } from "./DashboardShared";
import { MarcarPagadoForm } from "./Pagos";
import { esVencimientoUrgente, esVencimientoProximo, esVencimientoInformativo, recalcularAccionables, nombreConcepto } from "./paraHoyTotal";

function textoFechaAlerta({ dias }) {
  if (dias === 0) return "hoy";
  if (dias === 1) return "mañana";
  if (dias > 1) return `en ${dias} días`;
  return `hace ${Math.abs(dias)} día${dias === -1 ? "" : "s"}`;
}

// Corregido (1-sep-26, pedido de Martin): antes esto vivía solo en Ajustes
// y solo Martin se enteraba por Telegram (avisar_conexion_gmail_job en
// services/scheduler.py) -- para cualquier otro usuario, una conexión rota
// era invisible: sus gastos detectados por Gmail/MP dejaban de entrar sin
// ningún aviso. `data.conexiones_rotas` (backend) solo lista lo que
// dejó de funcionar (reauth_required) -- "nunca conectaste" no aparece acá,
// eso sigue siendo una elección tranquila desde Ajustes, no una urgencia.
const NOMBRE_CONEXION = { mp: "Mercado Pago", gmail: "Gmail" };
function ConexionesRotasCard({ rotas, navigate }) {
  if (!rotas?.length) return null;
  return <Card className="border-destructive/40">
    <CardHeader><CardTitle className="flex items-center gap-2 text-destructive"><WifiOff className="h-4 w-4" />Dejamos de leer tus gastos</CardTitle></CardHeader>
    <CardContent className="space-y-3">
      <p className="text-sm text-muted-foreground">
        {rotas.map((r) => NOMBRE_CONEXION[r] || r).join(" y ")} se desconectó y no estamos detectando movimientos nuevos ahí. Reconectá para no perderte gastos.
      </p>
      <Button size="sm" variant="destructive" onClick={() => navigate("/ajustes")}>Reconectar</Button>
    </CardContent>
  </Card>;
}

// Serie recurrente de Compartido que no se puede generar porque su próximo mes
// ya está cerrado (auditoría 8-oct-26): sin aviso quedaba detenida en silencio.
// No se genera deuda sin la decisión de reabrir: se reabre acá mismo (antes solo
// existía como "Deshacer" en la actividad reciente de Compartido, inaccesible
// sin saldo o con el cierre fuera de los últimos eventos; auditoría 9-oct-26).
function RecurrenciasBloqueadasCard({ series, navigate, onRefresh }) {
  const toast = useToast();
  const [reabriendo, setReabriendo] = useState(null);
  const [enCurso, setEnCurso] = useState(false);
  if (!series?.length) return null;
  const reabrir = async () => {
    const s = reabriendo;
    setEnCurso(true);
    try {
      await api.ledgerCerrarMesRevertir({ periodo: s.periodo, persona: s.persona, moneda: s.moneda }, s.persona);
      toast(s.bloqueado
        ? `Se reabrió ${s.periodo}. Ahora ya podés reabrir ${s.bloqueado}.`
        : `Se reabrió ${s.periodo}. Las deudas de ${s.descripcion} se generan en la próxima corrida.`);
      setReabriendo(null);
      onRefresh?.();
    } catch (e) {
      // 409 de revertir_cierre (8-nov-26): el mes siguiente también está
      // cerrado y su snapshot ya incluye el carry. No se reabre en cascada:
      // se ofrece reabrir ese mes primero, con su propia confirmación
      // (auditoría 9-nov-26: antes el aviso no tenía salida desde Hoy).
      if (e.status === 409 && /mes siguiente/i.test(e.message)) {
        setReabriendo({ ...s, periodo: sumarMes(s.periodo, 1), bloqueado: s.periodo });
      } else {
        toast(`No se pudo reabrir ${s.periodo}: ${e.message}`, "error");
        setReabriendo(null);
      }
    } finally { setEnCurso(false); }
  };
  return <Card className="border-warning/40">
    <CardHeader><CardTitle>Gastos recurrentes detenidos</CardTitle></CardHeader>
    <CardContent className="space-y-3">
      {series.map((s) => <div key={s.id} className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm text-muted-foreground">
          <strong className="text-foreground">{s.descripcion}</strong> de {s.periodo} no se generó porque ese mes está cerrado.
          Las siguientes tampoco se generan hasta que lo reabras.
        </p>
        {s.persona && s.moneda && (
          <Button size="sm" variant="outline" disabled={enCurso} onClick={() => setReabriendo(s)}>
            Reabrir {s.periodo}
          </Button>
        )}
      </div>)}
      <Button size="sm" variant="ghost" onClick={() => navigate("/compartido")}>Revisar en Compartido</Button>
      <ConfirmDialog
        open={!!reabriendo}
        title={`¿Reabrir ${reabriendo?.periodo}?`}
        description={reabriendo?.bloqueado
          ? `No se puede reabrir ${reabriendo.bloqueado} porque ${reabriendo.periodo} también está cerrado y ya incluye su saldo trasladado. Reabrí primero ${reabriendo.periodo}; después vas a poder reabrir ${reabriendo.bloqueado}.`
          : "Se revierte el cierre de ese mes (y el saldo trasladado que generó). Después se pueden volver a generar los gastos recurrentes."}
        confirmLabel={reabriendo?.bloqueado ? `Reabrir ${reabriendo.periodo}` : "Reabrir"}
        danger
        onCancel={() => setReabriendo(null)}
        onConfirm={reabrir}
      />
    </CardContent>
  </Card>;
}

// Solicitud de conexión/fusión recibida (auditoría UX 29-sep-26): antes solo
// se veía entrando a Ajustes. Acá solo avisa y lleva a Ajustes -- aceptar o
// rechazar (irreversible) sigue viviendo únicamente en SolicitudesConexionCard.
function SolicitudesConexionCard({ solicitudes, navigate }) {
  if (!solicitudes?.length) return null;
  return <Card>
    <CardHeader><CardTitle>Solicitud de conexión</CardTitle></CardHeader>
    <CardContent className="space-y-3">
      {solicitudes.map((s) => <p key={s.id} className="text-sm text-muted-foreground">
        <strong className="text-foreground">{s.actor_name}</strong> tiene gastos compartidos con vos como <strong className="text-foreground">{s.placeholder_name}</strong>.
      </p>)}
      <Button size="sm" onClick={() => navigate("/ajustes")}>Revisar en Ajustes</Button>
    </CardContent>
  </Card>;
}

function VencimientosCard({ items }) {
  if (!items.length) return null;
  return <Card><CardHeader><CardTitle>Fechas importantes</CardTitle></CardHeader><CardContent className="divide-y divide-border/60">
    {/* El cierre lleva la fecha además del "en N días" (29-oct-26): el
        próximo cierre ahora se muestra siempre, y lo que importa es el día. */}
    {items.map((a, i) => <div key={`${a.tipo}-${a.tarjeta}-${a.fecha}-${i}`} className="flex items-center justify-between gap-3 py-3 text-sm"><div><div className="font-medium">{a.tarjeta} · {a.tipo === "cierre" ? "cierra" : "vence"} {textoFechaAlerta(a)}{a.tipo === "cierre" && ` · ${a.fecha.split("-").reverse().join("/")}`}</div>{a.descripcion && <div className="text-xs text-muted-foreground">{a.descripcion}</div>}</div>{a.tipo === "vencimiento" && <span className="font-semibold whitespace-nowrap tabular-nums">{fmtPesos(a.monto)}</span>}</div>)}
  </CardContent></Card>;
}

// Cruce con vencimientos de "Mis pagos" (ago-26, ver services/mis_pagos.py):
// a diferencia de VencimientosCard (informativo, cualquier vencimiento
// próximo), esto es accionable -- el vencimiento YA pasó y el concepto
// sigue sin marcarse pagado.
//
// Color + ícono destructive (10-sep-26, crítica UX): DESIGN.md reserva Alert
// Red específicamente para "overdue" -- esta era la única card de la
// pantalla que se llama "vencidos" y no lo usaba en ningún punto (título,
// ícono ni monto).
//
// Form inline en vez de navigate("/pagos") (10-sep-26, misma crítica): la
// acción más frecuente de "Hoy" exigía un salto de pantalla completo para
// reencontrar el concepto entre otros y recién ahí completar el formulario.
// MarcarPagadoForm (Pagos.jsx) ya es portable; `restante` sale directo de
// `a.monto` (mismo cálculo corresponde-pagado que ya trae la alerta, ver
// services/mis_pagos.py::alertas_para_hoy_postgres), así que no hace falta
// pedir /api/mis-pagos de nuevo solo para tener ese número. Al guardar, se
// dispara `onRefresh` (mismo refetch puntual de "Hoy" que ya usan otras
// acciones de esta pantalla, no un reload de toda la app).
function MisPagosVencidosCard({ items, mes, onRefresh }) {
  const [marcando, setMarcando] = useState(null);
  const [enviando, setEnviando] = useState(false);
  if (!items.length) return null;
  return <Card><CardHeader><CardTitle className="flex items-center gap-2 text-destructive">
    <AlertTriangle className="h-4 w-4" />Pagos vencidos
  </CardTitle></CardHeader><CardContent className="divide-y divide-border/60">
    {items.map((a) => <div key={a.concepto} className="py-3 text-sm">
      <div className="flex items-center justify-between gap-3">
        <div className="font-medium">{a.label || nombreConcepto(a.concepto)} · venció {textoFechaAlerta(a)}</div>
        <div className="flex items-center gap-3">
          <span className="font-semibold whitespace-nowrap tabular-nums text-destructive">{fmtPesos(a.monto)}</span>
          <Button size="default" variant="outline"
                  aria-expanded={marcando === a.concepto} aria-controls={`marcar-pagado-form-${a.concepto}`}
                  disabled={enviando}
                  onClick={() => setMarcando(marcando === a.concepto ? null : a.concepto)}>
            Marcar pagado
          </Button>
        </div>
      </div>
      <div id={`marcar-pagado-form-${a.concepto}`} hidden={marcando !== a.concepto}>
        {marcando === a.concepto && (
          <MarcarPagadoForm concepto={a.concepto} label={a.label} mes={mes} restante={a.monto}
                             // Cierra recién cuando Hoy ya muestra el pago (auditoría Codex 12-dic-26):
                             // antes la fila seguía impaga mientras refrescaba y se podía pagar de nuevo.
                             onGuardado={async () => { await onRefresh?.(); setMarcando(null); }}
                             onEnviando={setEnviando}
                             onCancelar={() => setMarcando(null)} />
        )}
      </div>
    </div>)}
  </CardContent></Card>;
}

// Cargas manuales sin cargar este mes -- TODO concepto self-service activo
// del usuario cuenta acá (3-sep-26, pedido de Martin), no una lista fija;
// ver main.py::para_hoy. El fallback `|| c` cubre cualquier concepto nuevo
// que el backend no tenga en este mapa. Enlaza a Mis Pagos (14-sep-26:
// CargarManualCard se mudó de CargarGasto.jsx a Pagos.jsx) en vez de
// duplicar el formulario de carga manual acá.
const NOMBRES_CARGA_MANUAL = {
  sueldo: "Sueldo", depto: "Depto", expensas: "Expensas", garage: "Garage",
  "otros ingresos": "Otros ingresos",
};
function CargasManualesPendientesCard({ conceptos, mes, navigate }) {
  if (!conceptos.length) return null;
  // El mes explícito (31-oct-26): es el mes activo de RESUMEN, que puede ir
  // un mes adelante del calendario -- "este mes" confundía.
  return <Card><CardHeader><CardTitle>{mes ? `Falta cargar en ${mes}` : "Falta cargar este mes"}</CardTitle></CardHeader><CardContent className="space-y-2">
    {conceptos.map((c) => <div key={c} className="flex items-center justify-between gap-3 text-sm">
      <span>{NOMBRES_CARGA_MANUAL[c] || c}</span>
      <Button size="sm" variant="outline" onClick={() => navigate(`/pagos?concepto=${encodeURIComponent(c)}`)}>Cargar</Button>
    </div>)}
  </CardContent></Card>;
}

// GrupoHoy (ago-26, "Hoy confiable"): encabezado único para las 3 secciones
// de Hoy -- Codex pidió patrón consistente de título + badge de estado, acá
// acotado a esta pantalla (headers unificados en el resto de la app quedan
// para otra entrega). `mostrar` lo decide el caller (no inspeccionar
// `children`, que ya llega evaluado -- un array de Card/false/null no dice
// de forma confiable si "hay algo" sin repetir la misma lógica dos veces).
function GrupoHoy({ titulo, variante, cantidad, mostrar, children }) {
  if (!mostrar) return null;
  return <section className="space-y-3">
    <div className="flex items-center justify-between px-1">
      <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">{titulo}</h3>
      {cantidad > 0 && <Badge variant={variante}>{cantidad}</Badge>}
    </div>
    <div className="space-y-3">{children}</div>
  </section>;
}

export function ParaHoyCard({ data, mesActivoPagos, onRefresh, onQuitarMovimiento, onAdvertencia, advertidos, colapsadas, toggleColapsada }) {
  const navigate = useNavigate();
  const toast = useToast();
  const [categorias, setCategorias] = useState([]);
  // Tope + expandir (hallazgo real, P1): sin límite, un atraso de los
  // watchers de MP/Gmail de unos días podía apilar 5+ formularios completos
  // de una -- contradice el propio "quiet until it needs a decision" del
  // sistema de diseño. Mismo patrón "mostrar unos pocos, expandir el resto"
  // que ya usa el resto de la app.
  const [verTodosMovimientos, setVerTodosMovimientos] = useState(false);
  const MAX_MOVIMIENTOS_VISIBLES = 3;
  useEffect(() => {
    // 24-ago-26: el catch quedaba mudo -- si esta llamada fallaba (ej. un
    // cold start de Cloud Run), el desplegable de categoría de cada
    // MovimientoPendienteRow se quedaba con SOLO "+ Otra categoría..." para
    // siempre, sin ningún aviso de que algo salió mal (bug real reportado
    // por Martin). Mismo patrón de aviso que ya usa Diccionario.jsx.
    if ((data?.movimientos || []).length) {
      api.categorias().then((r) => setCategorias(r.categorias))
        .catch((e) => toast(`No pude cargar tus categorías: ${e.message}`, "error"));
    }
  }, [data?.movimientos, toast]);
  // Un cierre que es HOY es el único aviso que la webapp da sin interacción
  // (el recordatorio de Telegram avisa 7 días antes, no el día mismo) --
  // Agenda arranca abierta ese día para no esconder el único canal. Estado
  // LOCAL, no `colapsadas` (persistido): un cierre hoy es un hecho del DATO
  // de hoy, no una preferencia del usuario -- mezclarlo con el set
  // persistido lo invertía para quien hubiera abierto Agenda un día sin
  // cierre (code review, ago-12), y forzar el toggle ahí mismo lo dejaba
  // pegado "abierta" para siempre en los días siguientes.
  //
  // `hayCierreHoy` se recalcula en CADA render (con `data?.` seguro, antes
  // del early-return de más abajo) en vez de fijarse una sola vez al
  // montar -- ParaHoyCard monta con data=null antes de que el primer fetch
  // resuelva, y además puede quedar montado horas/días (sin remontar) si
  // el usuario deja la pestaña abierta y solo dispara un refetch puntual
  // (onRefresh). Ajustar `agendaAbierta` EN EL RENDER (no en un efecto,
  // que dispara un round-trip de más y encima ESLint lo marca como
  // anti-patrón -- react-hooks/set-state-in-effect) comparando contra el
  // valor anterior guardado: solo fuerza apertura cuando hayCierreHoy pasa
  // a true (recién montado, o el día cambió sin remontar), sin pelear con
  // un cierre manual del usuario mientras ese mismo cierre sigue vigente.
  //
  // `agendaAbierta` TAMBIÉN se siembra desde `hayCierreHoy` directo (no
  // solo `false`): al volver a "Hoy" desde otra pestaña, DashboardTab no
  // se desmonta -- `paraHoy` (el estado que guarda `data`) sobrevive ahí,
  // así que ParaHoyCard puede remontar con datos YA cargados desde el
  // primer render (sin pasar por data=null). Sin este seed, la comparación
  // de abajo nunca detecta una "transición" (previo y actual arrancan
  // iguales) y un cierre que ya estaba ahí al montar quedaría plegado.
  const hayCierreHoy = (data?.vencimientos || []).some((v) => v.tipo === "cierre" && v.dias === 0);
  const [agendaAbierta, setAgendaAbierta] = useState(hayCierreHoy);
  const [hayCierreHoyPrevio, setHayCierreHoyPrevio] = useState(hayCierreHoy);
  if (hayCierreHoy !== hayCierreHoyPrevio) {
    setHayCierreHoyPrevio(hayCierreHoy);
    if (hayCierreHoy) setAgendaAbierta(true);
  }
  if (!data) return null;
  const vencimientos = data.vencimientos || [];
  const vencUrgentes = vencimientos.filter(esVencimientoUrgente);
  const vencProximos = vencimientos.filter(esVencimientoProximo);
  const vencInformativos = vencimientos.filter(esVencimientoInformativo);
  const cantidadAgenda = vencProximos.length + vencInformativos.length;
  // Misma función que alimenta el badge "Hoy · N" de la tab bar
  // (Dashboard.jsx) -- una sola fuente para "cuánto es accionable", así el
  // header de acá y el badge nunca pueden mostrar números distintos.
  const cantidadAtencion = recalcularAccionables(data);
  const hayAtencion = cantidadAtencion > 0;
  // Hallazgo de auditoría (11-oct-26): /api/para-hoy degrada en silencio
  // una sección que no se pudo leer (ver main.py::_gather_tolerante) --
  // antes eso se veía EXACTAMENTE igual que "no hay nada pendiente ahí",
  // incluido el caso límite de caer en "Todo al día" sin haber chequeado
  // todo de verdad.
  const seccionesDegradadas = data.secciones_degradadas || [];
  const hayDegradacion = seccionesDegradadas.length > 0;
  const avisoDegradacion = hayDegradacion && (
    <div role="alert" className="flex items-center justify-between gap-2 rounded-xl border border-warning/40 bg-warning/10 p-3 text-sm">
      <span>No pudimos revisar {seccionesDegradadas.length === 1 ? "una sección" : `${seccionesDegradadas.length} secciones`} de Hoy -- puede haber algo pendiente que no se ve acá.</span>
      <Button variant="outline" size="sm" onClick={onRefresh}>Reintentar</Button>
    </div>
  );

  // "Cargar gasto", no "Cargar" a secas (ago-26): cada MovimientoPendienteRow
  // de esta misma pantalla ya tiene su propio botón "Cargar" (aceptar
  // ESE movimiento) -- mismo texto hubiera sido ambiguo para un
  // usuario de teclado/lector de pantalla. Sacado de la tab bar
  // principal (reemplazada por Pagos, que se usa más); Hoy es la
  // apertura diaria, así que un acceso visible acá deja la carga
  // manual a un toque igual -- también con "todo al día" (bug real:
  // quedaba solo en el branch con pendientes, invisible el resto del tiempo).
  const botonCargarGasto = <Button size="default" variant="outline" className="shrink-0" onClick={() => navigate("/cargar")}>
    <PlusCircle className="h-4 w-4" /> Cargar gasto
  </Button>;

  if (cantidadAtencion === 0 && cantidadAgenda === 0 && !hayDegradacion) return <Card><CardContent className="py-10 text-center">
    <Check className="mx-auto mb-3 h-9 w-9 text-success" /><div className="font-semibold">Todo al día</div>
    <div className="mt-1 text-sm text-muted-foreground">No hay asuntos pendientes.</div>
    <div className="mt-4 flex flex-wrap justify-center gap-2">
      {botonCargarGasto}
    </div>
  </CardContent></Card>;

  return <div className="space-y-6">
    {avisoDegradacion}
    <div className="rounded-2xl border border-primary/20 bg-primary/5 p-4">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="text-xs font-medium uppercase tracking-wide text-primary">Tu día financiero</div>
          <h2 className="mt-1 text-2xl font-semibold">
            {cantidadAtencion > 0
              ? `${cantidadAtencion} pendiente${cantidadAtencion === 1 ? "" : "s"} para resolver`
              // "Todo al día" también con agenda (auditoría UX 30-oct-26): el
              // próximo cierre se muestra siempre, así que la tarjeta de
              // "Todo al día" de arriba ya casi nunca aparece.
              : `Todo al día · ${cantidadAgenda} fecha${cantidadAgenda === 1 ? "" : "s"} en agenda`}
          </h2>
        </div>
        {botonCargarGasto}
      </div>
      <p className="mt-1 text-sm text-muted-foreground">Primero las decisiones de hoy. La agenda y las herramientas quedan aparte.</p>
      {cantidadAtencion > 0 && cantidadAgenda > 0 && <div className="mt-3 flex items-center gap-2 text-xs text-muted-foreground"><CalendarClock className="h-4 w-4" />{cantidadAgenda} fecha{cantidadAgenda === 1 ? "" : "s"} en agenda</div>}
    </div>

    <GrupoHoy titulo="Requiere atención" variante="warning" cantidad={cantidadAtencion} mostrar={hayAtencion}>
      <ConexionesRotasCard rotas={data.conexiones_rotas} navigate={navigate} />
      <SolicitudesConexionCard solicitudes={data.solicitudes_conexion} navigate={navigate} />
      <RecurrenciasBloqueadasCard series={data.recurrencias_bloqueadas} navigate={navigate} onRefresh={onRefresh} />
      <VencimientosCard items={vencUrgentes} />
      <MisPagosVencidosCard items={data.mis_pagos_vencidos || []} mes={mesActivoPagos || mesActual()} onRefresh={onRefresh} />
      <CargasManualesPendientesCard conceptos={data.cargas_manuales_pendientes || []} mes={data.cargas_manuales_mes} navigate={navigate} />
      {!!data.movimientos?.length && <Card><CardHeader><CardTitle>Movimientos pendientes</CardTitle></CardHeader><CardContent>
        {(verTodosMovimientos ? data.movimientos : data.movimientos.slice(0, MAX_MOVIMIENTOS_VISIBLES)).map((mov) => <MovimientoPendienteRow
          key={mov.id} mov={mov} categorias={categorias} mes={mesActivoPagos || mesActual()}
          onResuelto={onQuitarMovimiento} onVinculado={() => onRefresh?.()} onAdvertencia={onAdvertencia}
          advertido={advertidos?.has(mov.id)}
        />)}
        {data.movimientos.length > MAX_MOVIMIENTOS_VISIBLES && (
          <Button type="button" variant="outline" size="sm" className="mt-3 w-full" onClick={() => setVerTodosMovimientos((v) => !v)}>
            {verTodosMovimientos ? "Ver menos" : `Ver los ${data.movimientos.length - MAX_MOVIMIENTOS_VISIBLES} restantes`}
          </Button>
        )}
      </CardContent></Card>}
    </GrupoHoy>

    {cantidadAgenda > 0 && (
      <CollapsibleCard
        {...(hayCierreHoy
          ? { open: agendaAbierta, onToggleOpen: () => setAgendaAbierta((v) => !v) }
          : { id: "para-hoy-agenda", colapsadas, onToggle: toggleColapsada, defaultCollapsed: true })}
        title={<><CalendarClock className="h-4 w-4 text-muted-foreground" />Agenda</>}
        description="Próximos vencimientos y cierres informativos"
        summary={cantidadAgenda}
      >
        <div className="space-y-4">
          <GrupoHoy titulo="Próximamente" variante="outline" mostrar={!!vencProximos.length}><VencimientosCard items={vencProximos} /></GrupoHoy>
          <GrupoHoy titulo="Información" variante="secondary" mostrar={!!vencInformativos.length}><VencimientosCard items={vencInformativos} /></GrupoHoy>
        </div>
      </CollapsibleCard>
    )}
  </div>;
}
