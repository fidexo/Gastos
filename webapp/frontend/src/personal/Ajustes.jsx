import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Activity, BookOpen, CheckCircle2, CircleAlert, Eye, Loader2, LogOut, Mail, Moon, Sun, User, Users, ChevronRight, RefreshCw, Pencil, Plus, Tag, Trash2 } from "lucide-react";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api, getVerComo, setVerComo } from "@/lib/api";
import { useToast } from "@/components/toast-context";
import { ConfirmDialog } from "@/components/ConfirmDialog";
import { TarjetasIdentificadasCard, MisTarjetasCard } from "./Registros";

// Ajustes (26-ago-26, auditoría de reorganización de Gemini): centraliza lo
// administrativo que antes vivía disperso mezclado con tareas del día --
// Diccionario y Conexiones estaban en "Herramientas" de Para Hoy, Tarjetas
// identificadas en Registros. "Subir resumen PDF" queda a propósito FUERA
// de acá (Gemini: es el flujo operativo central de "Hoy", moverlo
// empeoraría lo que ya se limpió). "Gestionar integrantes" tampoco se
// duplica acá: su lógica de archivar depende de los saldos que ya calcula
// CompartidoCard (personasPorSaldo) -- reimplementarla en un componente
// aparte es repetir esa cuenta en dos lugares que se pueden desincronizar.
// Se linkea a Compartido en su lugar, que sigue siendo dueño único de esa
// lógica con su chequeo de seguridad intacto (no se archiva a alguien a
// quien todavía le debés).

export function ConexionesCard() {
  const [estado, setEstado] = useState(null);
  const [error, setError] = useState(null);
  // Qué servicio está generando su URL de OAuth en este momento -- sin esto
  // el botón se quedaba igual mientras esperaba, invitando a un segundo
  // click (y un segundo flujo de conexión) antes de que llegara la
  // respuesta del primero.
  const [conectando, setConectando] = useState(null); // "mp" | "gmail" | null
  const toast = useToast();

  const [recargando, setRecargando] = useState(false);
  const raizRef = useRef(null);
  // El error no se limpia hasta que llega la respuesta: así "Reintentar"
  // sigue montado (conserva el foco) mientras carga. Al terminar un
  // reintento manual el foco pasa a la raíz, porque ese botón desaparece.
  const cargar = (manual = false) => {
    setRecargando(true);
    api.conexionesEstado()
      .then((r) => { setError(null); setEstado(r); if (manual) queueMicrotask(() => raizRef.current?.focus()); })
      .catch((e) => setError(e.message))
      .finally(() => setRecargando(false));
  };
  // queueMicrotask (mismo motivo que Dashboard.jsx, pre-existente en este
  // archivo, corregido de paso): cargar() hace un setState sincrónico
  // (setError) -- llamarlo directo en el cuerpo del efecto dispara
  // cascading renders.
  useEffect(() => { queueMicrotask(() => cargar()); }, []);

  // Consume el resultado de volver de /api/mp/callback o /api/gmail/callback
  // (14-sep-26, auditoría cruzada): antes esos query params se ignoraban
  // por completo -- el usuario volvía de MP/Gmail y no veía ninguna
  // confirmación ni error, solo el estado eventual tras un refresh manual.
  // Se limpia la URL después para que un F5 no repita el mensaje.
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const resultados = {
      mp_conectado: () => toast("Mercado Pago conectado."),
      mp_error: () => toast("No se pudo conectar Mercado Pago. Probá de nuevo.", "error"),
      gmail_conectado: () => toast("Gmail conectado."),
      gmail_error: () => toast("No se pudo conectar Gmail. Probá de nuevo.", "error"),
    };
    const clave = Object.keys(resultados).find((k) => params.has(k));
    if (!clave) return;
    resultados[clave]();
    queueMicrotask(() => cargar()); // mismo motivo que el efecto de arriba: setState sincrónico
    window.history.replaceState({}, "", window.location.pathname);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const conectar = async (servicio) => {
    setConectando(servicio);
    try {
      const { url } = await (servicio === "mp" ? api.mpConectar() : api.gmailConectar());
      window.location.assign(url); // navega afuera -- no hace falta limpiar conectando en éxito
    } catch (e) {
      toast(`No se pudo conectar: ${e.message}`, "error");
      setConectando(null);
    }
  };

  const servicios = [
    { key: "mp", label: "Mercado Pago", icon: RefreshCw },
    { key: "gmail", label: "Gmail", icon: Mail },
  ];

  return (
    <div ref={raizRef} tabIndex={-1} className="space-y-2 outline-none rounded-md focus-visible:ring-[3px] focus-visible:ring-ring/50">
      {error && !estado && (
        <div role="alert" className="text-sm text-destructive">
          No se pudo cargar el estado de conexiones. {error}
          <Button size="sm" variant="outline" className="ml-2" onClick={() => cargar(true)} disabled={recargando}>
            {recargando && <Loader2 className="h-4 w-4 animate-spin" />} Reintentar
          </Button>
        </div>
      )}
      {!error && estado === null && <div role="status" className="text-sm text-muted-foreground">Cargando...</div>}
      {estado && servicios.map(({ key, label, icon: Icon }) => {
        const ok = Boolean(estado[key]);
        return (
          <div key={key} className="flex items-center justify-between gap-3 rounded-xl border border-border p-3 text-sm">
            <span className="flex items-center gap-2"><Icon className="h-4 w-4 text-muted-foreground" />{label}{!ok && <span className="text-xs text-destructive">necesita conexión</span>}</span>
            <Button size="sm" variant="outline" onClick={() => conectar(key)} disabled={conectando === key}>
              {conectando === key && <Loader2 className="h-4 w-4 animate-spin" />} {ok ? "Reconectar" : "Conectar"}
            </Button>
          </div>
        );
      })}
    </div>
  );
}

export function EstadoOperativoCard() {
  const [estado, setEstado] = useState(null);
  const [error, setError] = useState(null);
  // Distingue "refrescando con datos ya en pantalla" de la carga inicial --
  // sin esto, tocar "Actualizar estado" no daba ninguna señal hasta que la
  // respuesta llegaba, invitando a creer que el click no hizo nada.
  const [refrescando, setRefrescando] = useState(false);
  const raizRef = useRef(null);
  // Mismo criterio que ConexionesCard: el error se limpia recién al llegar la
  // respuesta (el botón no se desmonta al reintentar) y el resultado se
  // anuncia en una región viva.
  const cargar = () => {
    setRefrescando(true);
    const veniaConError = Boolean(error); // solo ahí el botón enfocado desaparece
    api.estadoOperativo()
      .then((r) => { setError(null); setEstado(r); if (veniaConError) queueMicrotask(() => raizRef.current?.focus()); })
      .catch((e) => setError(e))
      .finally(() => setRefrescando(false));
  };
  useEffect(() => {
    api.estadoOperativo().then(setEstado).catch((e) => setError(e));
  }, []);

  const anuncio = refrescando ? "Actualizando estado..." : error ? "" : estado ? "Estado actualizado." : "";

  if (!estado && !error) return <div role="status" className="text-sm text-muted-foreground">Verificando el sistema...</div>;
  if (error) return (
    <div ref={raizRef} tabIndex={-1} className="space-y-3 text-sm outline-none rounded-md focus-visible:ring-[3px] focus-visible:ring-ring/50">
      <p role="alert" className="text-destructive">No se pudo obtener el estado. {error.message}</p>
      <Button size="sm" variant="outline" onClick={cargar} disabled={refrescando}>
        <RefreshCw className={`h-4 w-4 ${refrescando ? "animate-spin" : ""}`} /> Reintentar
      </Button>
    </div>
  );

  const titulo = estado.status === "ok" ? "Todo operativo"
    : estado.status === "attention" ? "Hay elementos para revisar" : "Hay servicios con problemas";
  const items = [...estado.components, ...estado.reconciliations];
  return (
    <div ref={raizRef} tabIndex={-1} className="space-y-3 outline-none rounded-md focus-visible:ring-[3px] focus-visible:ring-ring/50">
      <p role="status" className="sr-only">{anuncio}</p>
      <div className="flex items-center gap-2 text-sm font-medium">
        {estado.status === "ok" ? <CheckCircle2 className="h-4 w-4 text-success" />
          : <CircleAlert className="h-4 w-4 text-warning" />}
        {titulo}
        <Button className="ml-auto" size="sm" variant="ghost" onClick={cargar} disabled={refrescando} aria-label="Actualizar estado">
          <RefreshCw className={`h-4 w-4 ${refrescando ? "animate-spin" : ""}`} />
        </Button>
      </div>
      <div className="divide-y divide-border/60 rounded-xl border border-border px-3">
        {items.map((item) => (
          <div key={item.key} className="flex items-center justify-between gap-3 py-2.5 text-sm">
            <div className="min-w-0">
              <div className="font-medium">{item.label}</div>
              <div className="text-xs text-muted-foreground">{item.detail}</div>
            </div>
            <span className={item.status === "ok" ? "text-success" : item.status === "attention" ? "text-warning" : "text-destructive"}>
              {item.count ?? (item.status === "ok" ? "OK" : "—")}
            </span>
          </div>
        ))}
      </div>
      <p className="text-xs text-muted-foreground">Control de solo lectura. No modifica movimientos ni pagos.</p>
    </div>
  );
}

// "Ver como" (26-ago-26, pedido de Martin): sólo lectura, sólo Gastos
// Compartidos -- el backend (require_user_id_lectura en
// shared_ledger_pg.py) ignora "ver_como" en cualquier endpoint de
// escritura, así que esto nunca puede crear/editar/borrar nada a nombre de
// otro usuario. Recarga la página al aplicar/salir en vez de intentar
// refrescar cada componente por separado -- CompartidoCard tiene demasiado
// estado propio (relaciones/movimientos/recurrencias) como para que valga
// la pena cachear la transición.
function VerComoCard() {
  const [email, setEmail] = useState(getVerComo() || "");
  const activo = getVerComo();

  return (
    <Card>
      <CardHeader><CardTitle className="text-base">Ver como (admin)</CardTitle></CardHeader>
      <CardContent className="space-y-3">
        <p className="text-xs text-muted-foreground">
          Solo lectura, solo Gastos Compartidos -- para probar la vista de otro usuario sin tener su sesión.
        </p>
        {activo ? (
          <div className="flex items-center justify-between gap-3 rounded-xl border border-border p-3 text-sm">
            <span className="flex items-center gap-2 min-w-0"><Eye className="h-4 w-4 text-muted-foreground shrink-0" /><span className="truncate">{activo}</span></span>
            <Button size="sm" variant="outline" onClick={() => { setVerComo(null); window.location.reload(); }}>Salir</Button>
          </div>
        ) : (
          <div className="flex items-center gap-2">
            <Label htmlFor="ver-como-email" className="sr-only">Email a ver como</Label>
            <Input id="ver-como-email" type="email" placeholder="mail@ejemplo.com" value={email} onChange={(e) => setEmail(e.target.value)} />
            <Button size="sm" variant="outline" disabled={!email.trim()}
                    onClick={() => { setVerComo(email.trim()); window.location.reload(); }}>
              Aplicar
            </Button>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

function AjusteRow({ icon: Icon, title, description, action }) {
  return (
    <div className="flex items-center justify-between gap-3 py-3">
      <div className="flex items-center gap-3 min-w-0">
        <Icon className="h-5 w-5 shrink-0 text-muted-foreground" />
        <div className="min-w-0">
          {/* overflow-wrap (auditoría UI 19-28 nov-26): un email largo, sin
              espacios, empujaba el botón fuera de la pantalla del celular. */}
          <div className="text-sm font-medium [overflow-wrap:anywhere]">{title}</div>
          {description && <div className="text-xs text-muted-foreground truncate">{description}</div>}
        </div>
      </div>
      {action && <div className="shrink-0">{action}</div>}
    </div>
  );
}

export function CategoriasCard() {
  const [categorias, setCategorias] = useState([]);
  const [nueva, setNueva] = useState("");
  const [editando, setEditando] = useState(null);
  const [nombreEditado, setNombreEditado] = useState("");
  const [confirmando, setConfirmando] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const toast = useToast();
  // Accesibilidad (auditoría 17-oct-26): crear/renombrar/archivar no
  // anunciaban su error ni movían el foco, a diferencia del resto de esta
  // misma pantalla. Mismo patrón que SolicitudesConexionCard más abajo: el
  // flag distingue un error de acción explícita (sí enfoca) de uno de la
  // carga inicial en background (no roba foco al montar).
  const errorRef = useRef(null);
  const enfocarErrorRef = useRef(false);

  const cargar = () => {
    setError(null);
    return api.categorias()
      .then((r) => setCategorias(r.detalle || (r.categorias || []).map((name) => ({ name, is_base: true }))))
      .catch((e) => setError(e.message));
  };
  useEffect(() => { queueMicrotask(() => cargar()); }, []);
  useEffect(() => {
    if (!error || !enfocarErrorRef.current) return;
    enfocarErrorRef.current = false;
    errorRef.current?.focus();
  }, [error]);

  const crear = async () => {
    if (!nueva.trim()) return;
    setBusy(true); setError(null);
    try {
      await api.crearCategoria(nueva.trim());
      toast("Categoría creada.");
      setNueva("");
      await cargar();
    } catch (e) { enfocarErrorRef.current = true; setError(e.message); } finally { setBusy(false); }
  };

  const renombrar = async (actual) => {
    if (!nombreEditado.trim()) return;
    setBusy(true); setError(null);
    try {
      await api.renombrarCategoria(actual, nombreEditado.trim());
      toast("Categoría renombrada.");
      setEditando(null);
      await cargar();
    } catch (e) { enfocarErrorRef.current = true; setError(e.message); } finally { setBusy(false); }
  };

  const archivar = async (nombre) => {
    setBusy(true); setError(null);
    try {
      await api.archivarCategoria(nombre);
      toast("Categoría archivada.");
      setConfirmando(null);
      await cargar();
    } catch (e) { enfocarErrorRef.current = true; setError(e.message); } finally { setBusy(false); }
  };

  return (
    <Card>
      <CardHeader><CardTitle className="flex items-center gap-2 text-base"><Tag className="h-4 w-4" /> Categorías</CardTitle></CardHeader>
      <CardContent className="space-y-3">
        <p className="text-xs text-muted-foreground">Las categorías del sistema son fijas. Podés crear, renombrar o archivar las tuyas.</p>
        <div className="flex gap-2">
          <Input aria-label="Nueva categoría" value={nueva} onChange={(e) => setNueva(e.target.value)} placeholder="Nueva categoría" onKeyDown={(e) => { if (e.key === "Enter") crear(); }} />
          <Button size="sm" onClick={crear} disabled={busy || !nueva.trim()}><Plus className="h-4 w-4" /> Crear</Button>
        </div>
        {error && <div ref={errorRef} tabIndex={-1} role="alert" className="text-sm text-destructive outline-none rounded-md focus-visible:ring-[3px] focus-visible:ring-ring/50">{error}</div>}
        <div className="divide-y divide-border/60 rounded-xl border border-border px-3">
          {categorias.map((categoria) => (
            <div key={categoria.name} className="py-2.5 text-sm">
              <div className="flex items-center gap-2">
                <span className="min-w-0 flex-1 truncate">{categoria.name}</span>
                {categoria.is_base ? <span className="rounded-full bg-muted px-2 py-0.5 text-xs text-muted-foreground">Del sistema</span> : (
                  <>
                    <Button size="icon" variant="ghost" aria-label={`Renombrar ${categoria.name}`} onClick={() => { setEditando(categoria.name); setNombreEditado(categoria.name); setConfirmando(null); }}><Pencil className="h-4 w-4" /></Button>
                    <Button size="icon" variant="ghost" aria-label={`Archivar ${categoria.name}`} onClick={() => { setConfirmando(categoria.name); setEditando(null); }}><Trash2 className="h-4 w-4 text-destructive" /></Button>
                  </>
                )}
              </div>
              {editando === categoria.name && <div className="mt-2 flex gap-2"><Input aria-label={`Nuevo nombre de ${categoria.name}`} value={nombreEditado} onChange={(e) => setNombreEditado(e.target.value)} /><Button size="sm" onClick={() => renombrar(categoria.name)} disabled={busy}>Guardar</Button><Button size="sm" variant="outline" onClick={() => setEditando(null)}>Cancelar</Button></div>}
              {confirmando === categoria.name && <div className="mt-2 rounded-lg border border-warning/40 bg-warning/10 p-3 space-y-2"><div>¿Archivar “{categoria.name}”? Los gastos históricos quedan intactos.</div><div className="flex gap-2"><Button size="sm" variant="destructive" onClick={() => archivar(categoria.name)} disabled={busy}>Archivar</Button><Button size="sm" variant="outline" onClick={() => setConfirmando(null)}>Cancelar</Button></div></div>}
            </div>
          ))}
        </div>
      </CardContent>
    </Card>
  );
}

export function SolicitudesConexionCard({ onResuelta }) {
  const [conexiones, setConexiones] = useState(null);
  const [error, setError] = useState(null);
  const [resolviendo, setResolviendo] = useState(null);
  // Solicitud pendiente de confirmar la fusión (no el objeto completo por
  // id -- así el diálogo sigue mostrando el texto correcto aunque una
  // recarga de fondo cambie el array de `conexiones` mientras está abierto).
  const [aConfirmar, setAConfirmar] = useState(null);
  // Auditoría UX 25-sep-26: "Rechazar" resolvía en un solo click, sin
  // explicar la consecuencia, al lado de "Aceptar" que sí pide confirmación
  // -- quien pidió la conexión no tiene forma de reenviarla desde la UI.
  const [aRechazar, setARechazar] = useState(null);
  const toast = useToast();
  // Destino estable del foco tras confirmar: los botones disparadores quedan
  // deshabilitados (y, si la solicitud deja de estar pendiente, desmontados),
  // así que ConfirmDialog no puede devolverles el foco (WCAG 2.4.3).
  const contenedorRef = useRef(null);
  // Foco tras reintento fallido de la carga inicial (mismo patrón que
  // Movimientos.jsx): "Reintentar" se desmonta mientras carga y, si vuelve
  // a fallar, reaparece en un nodo nuevo -- sin esto el foco se perdía.
  const errorRef = useRef(null);
  const enfocarErrorRef = useRef(false);

  const cargar = (enfocarError = false) => {
    enfocarErrorRef.current = enfocarError;
    setError(null);
    return api.ledgerConexiones()
      .then((data) => setConexiones(data.conexiones || []))
      .catch((e) => setError(e.message));
  };
  useEffect(() => { queueMicrotask(() => cargar()); }, []);
  useEffect(() => {
    if (!error || !enfocarErrorRef.current) return;
    enfocarErrorRef.current = false;
    errorRef.current?.focus();
  }, [error]);

  const resolver = async (solicitud, decision) => {
    setResolviendo(`${decision}-${solicitud.id}`);
    try {
      if (decision === "aceptar") await api.ledgerAceptarConexion(solicitud.id);
      else await api.ledgerRechazarConexion(solicitud.id);
      toast(decision === "aceptar" ? "Conexión aceptada." : "Solicitud rechazada.");
      onResuelta?.();
      await cargar();
    } catch (e) {
      toast(e.message, "error");
    } finally {
      setResolviendo(null);
      contenedorRef.current?.focus();
    }
  };

  if (conexiones === null && !error) return <div className="text-sm text-muted-foreground">Cargando solicitudes...</div>;
  if (error) return <div ref={errorRef} tabIndex={-1} role="alert" className="text-sm text-destructive outline-none rounded-md focus-visible:ring-[3px] focus-visible:ring-ring/50">No se pudieron cargar las solicitudes. {error} <Button size="sm" variant="outline" onClick={() => cargar(true)}>Reintentar</Button></div>;

  const recibidas = conexiones.filter((c) => c.rol === "recibido");
  const enviadas = conexiones.filter((c) => c.rol === "enviado");
  const etiquetaEstado = { pending: "Pendiente", accepted: "Aceptada", declined: "Rechazada" };
  if (!recibidas.length && !enviadas.length) return <p ref={contenedorRef} tabIndex={-1} className="text-sm text-muted-foreground outline-none rounded-md focus-visible:ring-[3px] focus-visible:ring-ring/50">No hay solicitudes de conexión.</p>;

  return (
    <div ref={contenedorRef} tabIndex={-1} role="region" aria-label="Solicitudes de conexión" className="space-y-3 outline-none rounded-md focus-visible:ring-[3px] focus-visible:ring-ring/50">
      {recibidas.map((solicitud) => (
        <div key={solicitud.id} className="rounded-xl border border-border p-3 text-sm">
          <p><strong>{solicitud.actor_name}</strong> tiene gastos compartidos con vos como <strong>{solicitud.placeholder_name}</strong>. ¿Confirmás que sos vos?</p>
          {solicitud.status === "pending" ? (
            <div className="mt-3 flex gap-2">
              <Button size="sm" onClick={() => setAConfirmar(solicitud)} disabled={Boolean(resolviendo)}>Aceptar</Button>
              <Button size="sm" variant="outline" onClick={() => setARechazar(solicitud)} disabled={Boolean(resolviendo)}>Rechazar</Button>
            </div>
          ) : <p className="mt-2 text-xs text-muted-foreground">{etiquetaEstado[solicitud.status]}</p>}
        </div>
      ))}
      {enviadas.length > 0 && (
        <div className="space-y-2 border-t border-border/60 pt-3">
          <div className="text-xs font-medium text-muted-foreground">Enviadas</div>
          {enviadas.map((solicitud) => (
            <div key={solicitud.id} className="flex items-center justify-between gap-3 text-sm">
              <span>{solicitud.real_name}</span>
              <span className="text-xs text-muted-foreground">{etiquetaEstado[solicitud.status]}</span>
            </div>
          ))}
        </div>
      )}
      {/* Fusionar un placeholder con la cuenta real es irreversible (junta
          9 tablas del lado de Postgres, ver fincheck.fusionar_integrante) --
          un solo click sin este paso no daba lugar a arrepentirse. */}
      <ConfirmDialog
        open={aConfirmar !== null}
        title="¿Fusionar estas cuentas?"
        description={aConfirmar ? `${aConfirmar.actor_name} confirma que vos sos ${aConfirmar.placeholder_name}. Esto une el historial de gastos compartidos a tu cuenta real y no se puede deshacer.` : ""}
        danger
        confirmLabel="Fusionar cuentas"
        onCancel={() => setAConfirmar(null)}
        onConfirm={() => {
          const solicitud = aConfirmar;
          setAConfirmar(null);
          resolver(solicitud, "aceptar");
        }}
      />
      <ConfirmDialog
        open={aRechazar !== null}
        title="¿Rechazar esta solicitud?"
        description={aRechazar ? `${aRechazar.actor_name} va a tener que pedirte la conexión de nuevo si esto fue un error.` : ""}
        confirmLabel="Sí, rechazar"
        onCancel={() => setARechazar(null)}
        onConfirm={() => {
          const solicitud = aRechazar;
          setARechazar(null);
          resolver(solicitud, "rechazar");
        }}
      />
    </div>
  );
}

export default function AjustesTab({ oscuro, setOscuro, cerrarSesion, auth, onConexionResuelta }) {
  const navigate = useNavigate();

  return (
    <div className="space-y-4">
      <div>
        <h2 className="text-xl font-semibold">Ajustes</h2>
        <p className="text-sm text-muted-foreground">Configuración y administración -- lo que se toca de vez en cuando, no todos los días.</p>
      </div>

      {/* Conexiones primero (reorden ago-26, auditoría de Gemini): si Gmail o
          MP se desconectan, la app deja de recibir datos nuevos -- es la
          única sección de acá que puede estar "rota", el resto es
          preferencia/mantenimiento sin urgencia. */}
      <Card>
        <CardHeader><CardTitle className="text-base">Conexiones</CardTitle></CardHeader>
        <CardContent>
          <ConexionesCard />
        </CardContent>
      </Card>

      <Card>
        <CardHeader><CardTitle className="flex items-center gap-2 text-base"><Activity className="h-4 w-4" /> Estado del sistema</CardTitle></CardHeader>
        <CardContent><EstadoOperativoCard /></CardContent>
      </Card>

      <Card>
        <CardHeader><CardTitle className="text-base">Clasificación</CardTitle></CardHeader>
        <CardContent className="divide-y divide-border/60">
          <AjusteRow icon={BookOpen} title="Diccionario de clasificación"
                     description="Ver y corregir cómo se clasifican los gastos"
                     action={<Button size="sm" variant="outline" onClick={() => navigate("/diccionario")}>Abrir <ChevronRight className="h-4 w-4" /></Button>} />
          <div className="pt-3">
            <div className="mb-2 text-xs font-medium text-muted-foreground">Tarjetas identificadas</div>
            <TarjetasIdentificadasCard />
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader><CardTitle className="text-base">Solicitudes de conexión</CardTitle></CardHeader>
        <CardContent><SolicitudesConexionCard onResuelta={onConexionResuelta} /></CardContent>
      </Card>

      <CategoriasCard />

      <Card>
        <CardHeader><CardTitle className="text-base">Mis tarjetas</CardTitle></CardHeader>
        <CardContent>
          <p className="mb-2 text-xs text-muted-foreground">Ponele un nombre propio a cada tarjeta para distinguirla en Cuotas, Vencimientos y Registros.</p>
          <MisTarjetasCard />
        </CardContent>
      </Card>

      {auth?.isAdmin && <VerComoCard />}

      <Card>
        <CardHeader><CardTitle className="text-base">Cuenta</CardTitle></CardHeader>
        <CardContent className="divide-y divide-border/60">
          <AjusteRow icon={oscuro ? Sun : Moon} title="Apariencia" description={oscuro ? "Modo oscuro" : "Modo claro"}
                     action={<Button size="sm" variant="outline" onClick={() => setOscuro((v) => !v)}>{oscuro ? "Usar claro" : "Usar oscuro"}</Button>} />
          <AjusteRow icon={Users} title="Gestionar integrantes" description="Agregar o archivar personas en Gastos Compartidos"
                     action={<Button size="sm" variant="outline" onClick={() => navigate("/compartido")}>Ir a Compartido <ChevronRight className="h-4 w-4" /></Button>} />
          <AjusteRow icon={User} title={auth?.email || "Sesión"} description="Cerrar la sesión de esta cuenta"
                     action={<Button size="sm" variant="outline" onClick={cerrarSesion}><LogOut className="h-4 w-4" /> Salir</Button>} />
        </CardContent>
      </Card>
    </div>
  );
}
