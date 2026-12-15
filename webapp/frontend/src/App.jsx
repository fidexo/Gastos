import { useCallback, useEffect, useRef, useState } from "react";
import { Routes, Route, Navigate, Link, useLocation, useNavigate } from "react-router-dom";
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Loader2, Wallet, Bell, LayoutGrid, CreditCard, Receipt, Sun, Moon, Handshake, Settings, RefreshCw } from "lucide-react";
import { api, getVerComo, setVerComo, limpiarCacheApi, PDF_TERMINADO_EVENT } from "@/lib/api";
import { AnimatedTab } from "@/common/AnimatedTab";
import { TabSeccion } from "@/common/TabSeccion";
import CompartidoCard from "@/compartido/CompartidoCard";
import DashboardTab from "@/personal/Dashboard";
import CargarGastoTab from "@/personal/CargarGasto";
import MovimientosTab from "@/personal/Movimientos";
import DiccionarioTab from "@/personal/Diccionario";
import AjustesTab from "@/personal/Ajustes";
import { recalcularAccionables } from "@/personal/paraHoyTotal";

// Tab bar inferior (estilo apps de iPhone): un ícono + label corto por tab,
// misma lista de valores que antes manejaban los TabsTrigger de arriba.
// Diccionario se mantiene fuera de esta navegación principal: se accede
// desde "Herramientas" en Hoy y su ruta propia permite deep links/refresh.
// Rutas reales (jul-29, react-router) -- antes todo esto era un solo
// useState("dashboard") sin URL propia, así que compartir un link o
// refrescar la página siempre volvía a "Inicio". Reorg ago-11 (mockup
// aprobado por Martin): la tab bar baja de "Inicio" (con 6 sub-vistas
// escondidas adentro) a dos destinos parejos -- "Hoy" (ex-Para hoy +
// Registros, sin sub-nav) y "Finanzas" (resumen/cuotas/categorias/
// proyección/pagos, con FinanzasPillNav adentro) -- así que Proyección
// deja de ser tab propia y RUTAS_FINANZAS reemplaza a RUTAS_DASHBOARD para
// decidir qué grupo queda resaltado. Ver SEG_POR_PATH en dashboardRouting.js.
const RUTAS_HOY = ["/", "/registros"];
// Tirar para recargar: px de arrastre (ya amortiguado a la mitad) para
// disparar, y tope del indicador.
const TIRON_UMBRAL = 60;
const TIRON_MAX = 80;
// "/pagos" salió de acá (ago-26, pedido de Martin: es la pantalla que más
// abre en la práctica, "Cargar" casi no se usa porque la carga real pasa
// por los watchers de MP/Gmail o el bot) -- ahora vive como destino propio
// en la tab bar, ya no como una sub-vista más de Finanzas (ver también
// FINANZAS_TABS en DashboardShared.jsx, de donde también se sacó).
const RUTAS_FINANZAS = ["/resumen", "/cuotas", "/categorias", "/proyeccion"];
const NAV_ITEMS = [
  { value: "/", label: "Hoy", icon: Bell, activo: (p) => RUTAS_HOY.includes(p) },
  // Segunda posición, no cuarta: es el destino más usado, más cerca del
  // pulgar arrancando desde "Hoy".
  { value: "/pagos", label: "Pagos", icon: CreditCard, activo: (p) => p === "/pagos" },
  { value: "/resumen", label: "Finanzas", icon: LayoutGrid, activo: (p) => RUTAS_FINANZAS.includes(p) },
  { value: "/movimientos", label: "Movs.", icon: Receipt, activo: (p) => p === "/movimientos" },
];

// Selector de espacios (ago-4, pedido de Martin tras el mockup comparativo):
// "Mis Finanzas" reusa el acento default de la app (mismo criterio que
// "Resumen"/"Inicio" en otros lados), "Gastos Compartidos" reusa el violeta
// de --seccion-splitwise ya establecido para todo lo relacionado a
// Compartido/Splitwise dentro de CompartidoCard. El espacio activo se
// deriva de la ruta, no de un estado propio -- así un deep link a
// /compartido entra directo con el espacio correcto resaltado.
const ESPACIOS = [
  { value: "/", label: "Mis Finanzas", icon: Wallet, color: "var(--primary)", colorBg: "var(--accent)" },
  { value: "/compartido", label: "Gastos Compartidos", icon: Handshake, color: "var(--seccion-splitwise)", colorBg: "var(--seccion-splitwise-bg)" },
];

// Auditoría Codex 16-sep-26 (UX, Media): el backend ya distinguía por qué
// falló el login de Google (auth.py redirige con ?auth_error=<código>), pero
// el frontend lo ignoraba y siempre mostraba el mismo texto genérico. Tabla
// cerrada a propósito -- nunca reflejar el valor crudo del query param.
const AUTH_ERROR_MESSAGES = {
  oauth_rechazado: "Google no pudo completar el inicio de sesión. Intentá nuevamente.",
  identidad_invalida: "Google no devolvió una identidad válida y verificada. Intentá nuevamente.",
  cuenta_no_autorizada: "Esta cuenta de Google no está autorizada para usar Fincheck.",
};

function authDesdeMe(me) {
  return {
    estado: me.storage_ready === false ? "onboarding" : "autenticado",
    email: me.email,
    error: null,
    tiene_familia: me.tiene_familia !== false,
    mis_conceptos: me.mis_conceptos || null,
    user_id: me.user_id || null,
    full_name: me.full_name || me.nombre || "",
    first_name: me.first_name || me.nombre || "",
    isAdmin: me.is_admin === true,
  };
}

// Auditoría Codex 16-sep-26 (UX, Media): un error no-401/403 al abrir la app
// (o un fallo de /me tras una activación que YA tuvo éxito en el backend)
// dejaba una pantalla muerta sin ninguna acción -- ahora "Reintentar" repite
// la hidratación de sesión (nunca vuelve a llamar a /activate).
function AuthError({ mensaje, onRetry }) {
  return (
    <div className="min-h-screen flex items-center justify-center bg-gradient-to-b from-background to-muted/40 p-4">
      <Card className="max-w-sm w-full shadow-lg">
        <CardHeader className="text-center">
          <CardTitle>No pudimos verificar tu sesión</CardTitle>
          <CardDescription className="text-destructive">{mensaje}</CardDescription>
        </CardHeader>
        <CardContent>
          <Button className="w-full" onClick={onRetry}>Reintentar</Button>
        </CardContent>
      </Card>
    </div>
  );
}

// ─────────────────────────────────────────────────────────────────────────────
// APP
// ─────────────────────────────────────────────────────────────────────────────

export default function App() {
  // Gate de login: consulta /api/auth/status al arrancar. Mientras el backend
  // no tenga las 4 env vars de OAuth cargadas (AUTH_ENABLED=False), "enabled"
  // da false y esto no cambia nada del comportamiento actual -- se activa
  // solo cargando el .env del lado del backend, sin tocar este archivo.
  // tiene_familia/mis_conceptos (jul-26, 2do usuario real, Dani): vienen de
  // /api/auth/me -- default true/null (comportamiento de Martin) mientras
  // AUTH_ENABLED sea False (no se llama a /me en ese caso, ver más abajo).
  const [auth, setAuth] = useState({ estado: "cargando", email: null, error: null, tiene_familia: true, mis_conceptos: null });
  const [palabraAcceso, setPalabraAcceso] = useState("");
  const [activando, setActivando] = useState(false);
  const [errorActivacion, setErrorActivacion] = useState(null);
  // Badge de pendientes en la tab "Hoy" (reorg ago-11): el conteo lo calcula
  // DashboardTab (ya tiene /api/para-hoy cargado para su propio contenido),
  // pero la tab bar vive acá arriba -- se lo pasa mediante un callback en
  // vez de duplicar el fetch.
  const [pendientesHoy, setPendientesHoy] = useState(null);
  // Ajustes resuelve solicitudes de conexión (un ítem del total de Hoy) sin
  // pasar por DashboardTab: sin esto el badge "Hoy · N" quedaba desactualizado
  // hasta volver a Hoy. La mutación ya invalidó la caché, así que trae fresco.
  const refrescarPendientesHoy = useCallback(() => {
    api.paraHoy().then((d) => setPendientesHoy(recalcularAccionables(d))).catch(() => {});
  }, []);
  useEffect(() => {
    window.addEventListener(PDF_TERMINADO_EVENT, refrescarPendientesHoy);
    return () => window.removeEventListener(PDF_TERMINADO_EVENT, refrescarPendientesHoy);
  }, [refrescarPendientesHoy]);
  // Recargar la página actual (11-dic-26, pedido de Martin: la PWA de iOS no
  // tiene botón de recargar). Vacía la caché de lecturas y vuelve a montar la
  // pantalla, así cada una pide sus datos de nuevo sin recargar la app entera.
  // Se dispara con el botón del header o tirando hacia abajo arriba de todo.
  const [recarga, setRecarga] = useState(0);
  const [recargando, setRecargando] = useState(false);
  const recargar = useCallback(() => {
    limpiarCacheApi();
    setRecarga((n) => n + 1);
    refrescarPendientesHoy();
    setRecargando(true);
    setTimeout(() => setRecargando(false), 700);
  }, [refrescarPendientesHoy]);
  const tiron = useRef(null);
  const [tirado, setTirado] = useState(0);
  const tironStart = (e) => {
    tiron.current = e.currentTarget.scrollTop <= 0 && e.touches.length === 1 ? e.touches[0].clientY : null;
  };
  const tironMove = (e) => {
    if (tiron.current === null) return;
    if (e.currentTarget.scrollTop > 0) { tiron.current = null; setTirado(0); return; }
    setTirado(Math.min(Math.max(0, e.touches[0].clientY - tiron.current) / 2, TIRON_MAX));
  };
  const tironEnd = () => {
    if (tiron.current !== null && tirado >= TIRON_UMBRAL) recargar();
    tiron.current = null;
    setTirado(0);
  };
  const location = useLocation();
  const navigate = useNavigate();
  const enCompartido = location.pathname === "/compartido";
  const authError = AUTH_ERROR_MESSAGES[new URLSearchParams(location.search).get("auth_error")] || null;

  // Dark mode: arranca de localStorage si el usuario ya eligió antes, si no
  // sigue la preferencia del sistema (prefers-color-scheme). Se aplica antes
  // que nada, incluso en la pantalla de login, para que no haya flash de tema.
  const [oscuro, setOscuro] = useState(() => {
    const guardado = localStorage.getItem("fincheck-tema");
    if (guardado) return guardado === "oscuro";
    return window.matchMedia("(prefers-color-scheme: dark)").matches;
  });

  useEffect(() => {
    document.documentElement.classList.toggle("dark", oscuro);
    localStorage.setItem("fincheck-tema", oscuro ? "oscuro" : "claro");
  }, [oscuro]);

  const _authDesdeError = (e) => (
    e.status === 401
      ? { estado: "requiere_login", email: null, error: null, tiene_familia: true, mis_conceptos: null }
      : e.status === 403
        ? { estado: "requiere_activacion", email: null, error: null, tiene_familia: true, mis_conceptos: null }
        : { estado: "error", email: null, error: e.message, tiene_familia: true, mis_conceptos: null }
  );

  // cargarAuth (auditoría Codex 16-sep-26): la usa el botón "Reintentar" de
  // AuthError -- se puede llamar sincrónicamente desde un handler, a
  // diferencia del efecto de montaje de abajo (mismo criterio que
  // Movimientos.jsx/Pagos.jsx: react-hooks/set-state-in-effect no permite
  // setState sincrónico en el cuerpo de un efecto, así que el montaje NO
  // llama a esta función -- repite la misma promesa inline).
  const cargarAuth = useCallback(async () => {
    try {
      const status = await api.authStatus();
      if (!status.enabled) {
        setAuth({ estado: "sin_auth", email: null, error: null, tiene_familia: true, mis_conceptos: null });
        return;
      }
      setAuth(authDesdeMe(await api.me()));
    } catch (e) {
      setAuth(_authDesdeError(e));
    }
  }, []);

  useEffect(() => {
    api.authStatus()
      .then((s) => {
        if (!s.enabled) {
          setAuth({ estado: "sin_auth", email: null, error: null, tiene_familia: true, mis_conceptos: null });
          return null;
        }
        return api.me();
      })
      .then((me) => { if (me) setAuth(authDesdeMe(me)); })
      .catch((e) => setAuth(_authDesdeError(e)));
  }, []);

  if (auth.estado === "cargando") {
    return (
      <div className="min-h-screen flex items-center justify-center bg-background text-muted-foreground">
        <Loader2 className="h-5 w-5 animate-spin" />
      </div>
    );
  }

  if (auth.estado === "requiere_login") {
    return (
      <div className="min-h-screen flex items-center justify-center bg-gradient-to-b from-background to-muted/40 p-4 relative">
        <Button
          variant="ghost" size="icon" className="absolute top-4 right-4"
          onClick={() => setOscuro((v) => !v)} aria-label="Cambiar tema"
        >
          {oscuro ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
        </Button>
        <Card className="max-w-sm w-full shadow-lg">
          <CardHeader className="items-center text-center pt-6">
            <div className="w-12 h-12 rounded-2xl bg-primary text-primary-foreground flex items-center justify-center mb-2">
              <Wallet className="h-6 w-6" />
            </div>
            <CardTitle className="text-xl">Fincheck</CardTitle>
            <CardDescription className={authError ? "text-destructive" : undefined}>
              {authError || "Iniciá sesión con tu cuenta de Google para continuar."}
            </CardDescription>
          </CardHeader>
          <CardContent>
            <Button className="w-full" onClick={() => { window.location.href = api.loginUrl(); }}>
              Iniciar sesión con Google
            </Button>
          </CardContent>
        </Card>
      </div>
    );
  }

  if (auth.estado === "requiere_activacion") {
    const activar = async (e) => {
      e.preventDefault();
      setActivando(true);
      setErrorActivacion(null);
      let activacionCompleta = false;
      try {
        await api.activateAccess(palabraAcceso);
        // La cuenta YA quedó activada en el backend acá -- un error a partir
        // de este punto (auditoría Codex 16-sep-26) no es un fallo de
        // activación, es un fallo de la lectura posterior. Mostrarlo como
        // "activación fallida" confundía a reintentar algo que ya pasó.
        activacionCompleta = true;
        setAuth(authDesdeMe(await api.me()));
      } catch (e) {
        if (activacionCompleta) {
          setAuth({
            estado: "error",
            email: null,
            error: `Tu cuenta ya quedó activada, pero no pudimos cargarla: ${e.message}`,
            tiene_familia: true,
            mis_conceptos: null,
          });
        } else {
          // 401 ("Volvé a iniciar sesión con Google"): el pending_identity de
          // la sesión venció (TTL 15min, auth.py::_PENDING_TTL_SECONDS) --
          // hallazgo real (auditoría UX 15-oct-26): el texto le decía al
          // usuario qué hacer pero no había ningún botón para hacerlo, solo
          // quedaba reintentar la misma palabra de acceso contra un 401 que
          // nunca se resuelve sin volver a pasar por Google.
          setErrorActivacion({ mensaje: e.message, vencido: e.status === 401 });
        }
      } finally {
        setActivando(false);
      }
    };
    return (
      <div className="min-h-screen flex items-center justify-center bg-gradient-to-b from-background to-muted/40 p-4">
        <Card className="max-w-sm w-full shadow-lg">
          <CardHeader className="text-center">
            <CardTitle>Activar Fincheck</CardTitle>
            <CardDescription>Ingresá la palabra de acceso. Solo se solicita esta vez.</CardDescription>
          </CardHeader>
          <CardContent>
            <form className="space-y-3" onSubmit={activar}>
              <Label htmlFor="palabra-acceso" className="sr-only">Palabra de acceso</Label>
              <Input
                id="palabra-acceso"
                type="password" autoComplete="one-time-code"
                value={palabraAcceso}
                onChange={(e) => setPalabraAcceso(e.target.value)}
                placeholder="Palabra de acceso" autoFocus
              />
              {errorActivacion && <p role="alert" className="text-sm text-destructive">{errorActivacion.mensaje}</p>}
              {errorActivacion?.vencido ? (
                <Button
                  type="button" className="w-full"
                  onClick={() => { window.location.href = api.loginUrl(); }}
                >
                  Volver a iniciar sesión con Google
                </Button>
              ) : (
                <Button className="w-full" type="submit" disabled={activando || !palabraAcceso}>
                  {activando && <Loader2 className="h-4 w-4 animate-spin" />} Activar cuenta
                </Button>
              )}
            </form>
          </CardContent>
        </Card>
      </div>
    );
  }

  if (auth.estado === "onboarding") {
    return (
      <div className="min-h-screen flex items-center justify-center bg-gradient-to-b from-background to-muted/40 p-4">
        <Card className="max-w-md w-full shadow-lg">
          <CardHeader>
            <CardTitle>Tu cuenta ya está activada</CardTitle>
            <CardDescription>
              Estamos preparando tu espacio financiero. Tus datos no se mezclarán con los de otros usuarios.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <Button variant="outline" className="w-full" onClick={async () => {
              await api.logout();
              setAuth({ estado: "requiere_login", email: null, error: null });
            }}>
              Cerrar sesión
            </Button>
          </CardContent>
        </Card>
      </div>
    );
  }

  if (auth.estado === "error") {
    return <AuthError mensaje={auth.error} onRetry={cargarAuth} />;
  }

  const cerrarSesion = async () => {
    await api.logout();
    setAuth({ estado: "requiere_login", email: null, error: null });
  };

  return (
    // Shell del alto real del viewport (ago-3), no un documento que
    // scrollea con header/nav "fixed" flotando encima: en iOS Safari
    // (sobre todo como PWA instalada) un position:fixed sobre un
    // documento que sí scrollea puede "despegarse" y quedar pegado a
    // mitad de scroll -- bug real, reportado por Martin con captura (el
    // nav de abajo le subía a mitad de pantalla al scrollear).
    // <main> es la ÚNICA región que scrollea (flex-1 overflow-y-auto);
    // header y nav son hijos normales del flex, nunca fixed.
    // `h-full` (ago-4, 3er ajuste -- ver index.css): `h-dvh` volvió a
    // reproducir acá el mismo bug que ya se había encontrado y evitado en
    // html/body (comentario de arriba de esta sección en index.css).
    // `h-full` hereda el 100% real de html/body.
    <div id="app-shell" className="h-full overflow-hidden flex flex-col bg-muted/30">
      <header className="shrink-0 border-b bg-background/80 backdrop-blur-sm px-4 py-3 flex items-center justify-between gap-2">
        <div className="flex items-center gap-2.5">
          <div className="w-7 h-7 rounded-lg bg-primary text-primary-foreground flex items-center justify-center shrink-0">
            <Wallet className="h-4 w-4" />
          </div>
          <span className="font-bold tracking-tight">Fincheck</span>
        </div>
        <div className="flex items-center gap-1 text-sm text-muted-foreground">
          {auth.estado === "autenticado" && <span className="hidden sm:inline mr-1">{auth.email}</span>}
          {/* Tema y Salir se mudaron a Ajustes (reorganización ago-26,
              auditoría de Gemini) -- este ícono es el único punto de entrada
              administrativo que queda en el header. */}
          <Button variant="ghost" size="icon-sm" onClick={recargar} aria-label="Recargar" disabled={recargando}>
            <RefreshCw className={`h-4 w-4 ${recargando ? "animate-spin" : ""}`} />
          </Button>
          {auth.estado === "autenticado" && (
            <Button
              variant="ghost" size="icon-sm"
              onClick={() => navigate("/ajustes")} aria-label="Ajustes"
            >
              <Settings className="h-4 w-4" />
            </Button>
          )}
        </div>
      </header>

      {/* Banner de "ver como" (admin, solo lectura, ver Ajustes) -- visible
          siempre que esté activo para que sea imposible dejarlo puesto sin
          darse cuenta y confundirlo con la sesión propia. */}
      {getVerComo() && (
        <div className="shrink-0 border-b px-4 py-1.5 text-xs flex items-center justify-between gap-2"
             style={{ background: "var(--warning-bg)", color: "var(--warning)" }}>
          {/* "ver como" solo cambia Compartido (require_user_id_lectura); en el
              resto de la app el banner aclaraba mal de quién eran los datos
              (auditoría UX 19-28 nov-26). */}
          <span>
            {enCompartido
              ? <>Viendo Compartido como (admin, solo lectura): <strong>{getVerComo()}</strong></>
              : <>"Ver como" <strong>{getVerComo()}</strong> activo solo en Compartido. Acá ves tus propios datos.</>}
          </span>
          <button
            className="underline underline-offset-2 shrink-0"
            onClick={() => { setVerComo(null); window.location.reload(); }}
          >
            Salir
          </button>
        </div>
      )}

      <div className="shrink-0 border-b bg-background/70 px-4 py-2.5">
        <div className="max-w-4xl mx-auto">
          <div className="eyebrow mb-1.5 px-1">Espacio</div>
          <div className="grid grid-cols-2 gap-2 rounded-2xl bg-muted/60 p-1">
            {ESPACIOS.map((e) => (
              <TabSeccion
                key={e.value}
                active={e.value === "/compartido" ? enCompartido : !enCompartido}
                icon={e.icon} label={e.label} color={e.color} colorBg={e.colorBg}
                onClick={() => navigate(e.value)}
              />
            ))}
          </div>
        </div>
      </div>

      {/* min-h-0 (ago-4): gotcha clásico de WebKit/Safari -- un hijo flex
          con flex-1 + overflow-y-auto adentro de un flex-col NO se achica
          bien al espacio disponible sin esto (el default de un flex item
          es min-height:auto, que en la práctica usa el alto de su
          contenido como piso). Sin min-h-0, <main> podía terminar más
          alto o más bajo que el espacio real disponible según cuántos
          hermanos flex tuviera al lado (con vs. sin <nav>). */}
      {/* Hoy es una lista de cards, no una tabla -- un ancho angosto se lee
          mejor en desktop. El resto (Finanzas/Movimientos/Compartido) tiene
          tablas/formularios más anchos, se queda en max-w-4xl. */}
      <main className={`flex-1 min-h-0 overflow-y-auto w-full mx-auto p-4 ${RUTAS_HOY.includes(location.pathname) ? "max-w-3xl" : "max-w-4xl"}`}
            onTouchStart={tironStart} onTouchMove={tironMove} onTouchEnd={tironEnd} onTouchCancel={tironEnd}>
        {/* Indicador de "tirar para recargar"; el botón del header es el
            camino accesible, por eso esto es aria-hidden. */}
        {tirado > 0 && (
          <div aria-hidden="true" className="flex items-center justify-center gap-2 overflow-hidden text-xs text-muted-foreground"
               style={{ height: tirado }}>
            <RefreshCw className="h-4 w-4" style={{ transform: `rotate(${tirado * 4}deg)` }} />
            {tirado >= TIRON_UMBRAL ? "Soltá para recargar" : "Tirá para recargar"}
          </div>
        )}
        <Routes key={recarga}>
          <Route path="/" element={<AnimatedTab><DashboardTab perfil={auth} onPendientesChange={setPendientesHoy} /></AnimatedTab>} />
          <Route path="/resumen" element={<AnimatedTab><DashboardTab perfil={auth} onPendientesChange={setPendientesHoy} /></AnimatedTab>} />
          <Route path="/pagos" element={<AnimatedTab><DashboardTab perfil={auth} onPendientesChange={setPendientesHoy} /></AnimatedTab>} />
          <Route path="/cuotas" element={<AnimatedTab><DashboardTab perfil={auth} onPendientesChange={setPendientesHoy} /></AnimatedTab>} />
          <Route path="/categorias" element={<AnimatedTab><DashboardTab perfil={auth} onPendientesChange={setPendientesHoy} /></AnimatedTab>} />
          <Route path="/registros" element={<AnimatedTab><DashboardTab perfil={auth} onPendientesChange={setPendientesHoy} /></AnimatedTab>} />
          <Route path="/proyeccion" element={<AnimatedTab><DashboardTab perfil={auth} onPendientesChange={setPendientesHoy} /></AnimatedTab>} />
          <Route path="/compartido" element={<AnimatedTab><CompartidoCard auth={auth} /></AnimatedTab>} />
          <Route path="/cargar" element={<AnimatedTab><CargarGastoTab /></AnimatedTab>} />
          <Route path="/movimientos" element={<AnimatedTab><MovimientosTab /></AnimatedTab>} />
          <Route path="/diccionario" element={<AnimatedTab><DiccionarioTab /></AnimatedTab>} />
          <Route path="/ajustes" element={<AnimatedTab><AjustesTab oscuro={oscuro} setOscuro={setOscuro} cerrarSesion={cerrarSesion} auth={auth} onConexionResuelta={refrescarPendientesHoy} /></AnimatedTab>} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </main>

      {/* Tab bar inferior fija, estilo apps de iPhone: ícono + label, activo
          resaltado en el color primario. "activo" de cada NAV_ITEM decide
          contra qué rutas resaltarse (Hoy/Finanzas cubren varias rutas
          internas, Cargar/Movs. solo la propia). Solo se muestra en el
          espacio "Mis Finanzas" (ago-4) -- Compartido ya tiene su propio
          sub-switcher interno (TabSeccion adentro de CompartidoCard:
          Resumen/Gastos/Recurrencias/Splitwise/Papelera), una segunda barra
          acá abajo sería redundante. */}
      {!enCompartido && (
        <nav className="shrink-0 border-t bg-background/80 backdrop-blur-md">
          <div className="max-w-4xl mx-auto grid grid-cols-4 gap-0.5 px-1.5 py-1.5">
            {NAV_ITEMS.map(({ value, label, icon: Icon, activo: esActivo }) => {
              const activo = esActivo(location.pathname);
              const label2 = value === "/" && pendientesHoy > 0 ? `${label} · ${pendientesHoy}` : label;
              return (
                <Link
                  key={value}
                  to={value}
                  aria-current={activo ? "page" : undefined}
                  className={`flex flex-col items-center justify-center gap-0.5 rounded-2xl py-1.5 transition-all active:scale-[0.94] ${
                    activo ? "text-primary" : "text-muted-foreground"
                  }`}
                >
                  <div className={`flex items-center justify-center rounded-xl px-3.5 py-0.5 transition-colors ${activo ? "bg-accent" : ""}`}>
                    <Icon className="h-5 w-5" strokeWidth={activo ? 2.4 : 2} />
                  </div>
                  <span className={`text-[0.65rem] leading-tight ${activo ? "font-semibold" : "font-medium"}`}>{label2}</span>
                </Link>
              );
            })}
          </div>
        </nav>
      )}
    </div>
  );
}
