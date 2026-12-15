import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

import { ToastProvider } from "@/components/Toast";
import { ErrorBoundary } from "@/components/ErrorBoundary";
import { mesActual, sumarMes } from "@/common/dates";
import App from "./App";

// Mock de todo el módulo de la API: los tests de App no deben pegarle a un
// backend real, ver cada tab en App.jsx para la forma de datos que cada
// endpoint necesita devolver para que esa pantalla no explote al montar.
vi.mock("@/lib/api", () => ({
  PDF_TERMINADO_EVENT: "fincheck-pdf-terminado",
  getVerComo: vi.fn(() => null),
  setVerComo: vi.fn(),
  limpiarCacheApi: vi.fn(),
  esRespuestaStale: vi.fn(() => false),
  api: {
    authStatus: vi.fn(),
    me: vi.fn(),
    activateAccess: vi.fn(),
    loginUrl: vi.fn(() => "http://example.com/login"),
    logout: vi.fn(),
    resumen: vi.fn().mockResolvedValue({
      meses: ["jul-26"], mesnum: { "jul-26": 24318 }, kpis: { "jul-26": {} },
      cuotas: [{ n: "Notebook", t: "Visa", ini: 24312, fin: 24323, m: 15000 }],
      vencs: [], series: {}, promedios: {},
    }),
    resumenSemanal: vi.fn().mockResolvedValue({ hay_datos: false, top_categorias: [] }),
    resumenAnual: vi.fn().mockResolvedValue({ anios: [], kpis: {} }),
    paraHoy: vi.fn().mockResolvedValue({ total: 0, vencimientos: [], pagos: [], movimientos: [], conexiones: { mp: true, gmail: true }, sincronizaciones_pendientes: [] }),
    cuotas: vi.fn().mockResolvedValue({
      meses: ["jul-26"], mesnum: { "jul-26": 24318 }, kpis: { "jul-26": {} },
      cuotas: [{ n: "Notebook", t: "Visa", ini: 24312, fin: 24323, m: 15000 }],
      vencs: [], series: {}, promedios: {},
    }),
    dashboardCategorias: vi.fn().mockResolvedValue({
      meses: ["jul-26"], mesnum: { "jul-26": 7 }, kpis: { "jul-26": {} },
      cuotas: [], vencs: [], series: { Supermercado: [1000] }, promedios: { Supermercado: 500 },
    }),
    categorias: vi.fn().mockResolvedValue({ categorias: ["Supermercado"] }),
    crearCategoria: vi.fn().mockResolvedValue({ ok: true }),
    renombrarCategoria: vi.fn().mockResolvedValue({ ok: true }),
    archivarCategoria: vi.fn().mockResolvedValue({ ok: true }),
    mesSugerido: vi.fn().mockResolvedValue({ mes: null }),
    listarGastos: vi.fn().mockResolvedValue([]),
    listarGastosTC: vi.fn().mockResolvedValue([]),
    listarMailsBna: vi.fn().mockResolvedValue([]),
    buscarMovimientos: vi.fn().mockResolvedValue({ resultados: [], cantidad: 0, total: 0, truncado: false }),
    crearGasto: vi.fn().mockResolvedValue({
      fila: 42, monto: 15000, categoria: "Supermercado", metodo: "manual",
      palabra_candidata: null, compartido_valor_final: 0,
    }),
    estadoCargaManual: vi.fn().mockResolvedValue({ concepto: "sueldo", mes: "jul-26", monto: 0, pendiente: true }),
    cargarManual: vi.fn().mockResolvedValue({ ok: true }),
    conceptosCarga: vi.fn().mockResolvedValue([{ concept: "sueldo", label: "Sueldo", bucket: "ingreso" }]),
    crearConceptoCarga: vi.fn().mockResolvedValue({ ok: true, concepto: "nuevo" }),
    editarConceptoCarga: vi.fn().mockResolvedValue({ ok: true }),
    archivarConceptoCarga: vi.fn().mockResolvedValue({ ok: true }),
    modificarGasto: vi.fn(),
    eliminarGasto: vi.fn(),
    modificarGastoTC: vi.fn(),
    eliminarGastoTC: vi.fn(),
    mesActivo: vi.fn().mockResolvedValue({ mes: "jul-26" }),
    mesesDisponibles: vi.fn().mockResolvedValue({ meses: ["jul-26"] }),
    adicionales: vi.fn().mockResolvedValue({ mes: "jul-26", adicionales: {} }),
    misPagos: vi.fn().mockResolvedValue({
      mes: "jul-26", conceptos: {}, corresponde_total: 0, pagado_total: 0, pct: 100,
    }),
    registrarMiPago: vi.fn().mockResolvedValue({ fecha: "2026-08-08", mes: "jul-26", concepto: "Visa", monto: 120000 }),
    listarCambios: vi.fn().mockResolvedValue([]),
    deshacer: vi.fn(),
    listarDiccionario: vi.fn().mockResolvedValue([]),
    agregarPalabra: vi.fn().mockResolvedValue({ ok: true, palabra: "farmacity", categoria: "Farmacia" }),
    modificarPalabra: vi.fn(),
    eliminarPalabra: vi.fn(),
    proyeccion: vi.fn().mockResolvedValue({ meses: [], datos: {} }),
    proyectado: vi.fn().mockResolvedValue({ disponible: false, meses: [], tarjetas: {} }),
    mpConectar: vi.fn().mockResolvedValue({ url: "https://auth.mercadopago.com/authorization?x=1" }),
    conexionesEstado: vi.fn().mockResolvedValue({ mp: false, gmail: false }),
    estadoOperativo: vi.fn().mockResolvedValue({
      status: "ok", checked_at: "2026-08-30T00:00:00Z",
      components: [{ key: "database", label: "Base de datos", status: "ok", detail: "Disponible" }],
      reconciliations: [{ key: "ledger", label: "Enlaces al ledger", status: "ok", count: 0, detail: "Sin inconsistencias" }],
    }),
    gmailConectar: vi.fn().mockResolvedValue({ url: "https://accounts.google.com/o/oauth2/v2/auth?x=1" }),
    movimientosPendientesLedger: vi.fn().mockResolvedValue([]),
    reintentarLedgerMovimiento: vi.fn(),
    importarPdfResumen: vi.fn(),
    tarjetasClasificar: vi.fn(),
    tarjetasPendientes: vi.fn().mockResolvedValue({ pendientes: [] }),
    tarjetasSignatures: vi.fn().mockResolvedValue({ signatures: [] }),
    tarjetasPropias: vi.fn().mockResolvedValue({ tarjetas: [] }),
    tarjetasRenombrar: vi.fn(),
    aceptarMovimiento: vi.fn(),
    rechazarMovimiento: vi.fn(),
    compartido: vi.fn().mockResolvedValue({ persona: "Daniela", detalle: [] }),
    ledgerRelaciones: vi.fn().mockResolvedValue({ relaciones: [{ user_id: "u-dani", full_name: "Daniela", first_name: "Daniela", group_id: "g-dani" }] }),
    ledger: vi.fn().mockResolvedValue({ persona: "u-martin", persona_nombre: "Martin", movimientos: [], saldos: {}, transferencias: {} }),
    ledgerIntegrantes: vi.fn().mockResolvedValue({ integrantes: [
      { nombre: "Martin", estado: "activo" },
      { nombre: "Daniela", estado: "activo" },
    ] }),
    ledgerCrearGasto: vi.fn().mockResolvedValue({ id: "lg-1" }),
    ledgerRecurrencias: vi.fn().mockResolvedValue({ recurrencias: [] }),
    ledgerCompartido: vi.fn(),
    ledgerCrearRecurrencia: vi.fn().mockResolvedValue({ id: "lr-1", ocurrencias_creadas: 3 }),
    ledgerRestaurar: vi.fn().mockResolvedValue({ ok: true }),
    ledgerCerrarMes: vi.fn().mockResolvedValue({ ok: true }),
    ledgerCerrarMesRevertir: vi.fn().mockResolvedValue({ ok: true, carry_eliminado: true }),
    ledgerActividad: vi.fn().mockResolvedValue({ actividad: [] }),
    ledgerLiquidar: vi.fn().mockResolvedValue({ id: "lg-2" }),
    ledgerEliminar: vi.fn().mockResolvedValue({ ok: true }),
    ledgerConexiones: vi.fn().mockResolvedValue({ conexiones: [] }),
    ledgerAceptarConexion: vi.fn().mockResolvedValue({ ok: true }),
    ledgerRechazarConexion: vi.fn().mockResolvedValue({ ok: true }),
  },
}));

import { api, esRespuestaStale, getVerComo } from "@/lib/api";

function renderApp(rutaInicial = "/resumen") {
  // main.jsx envuelve <App/> en <ErrorBoundary><ToastProvider><BrowserRouter>
  // -- varias tabs (Pagos, Proyección, Diccionario) usan useToast() sin
  // chequear que exista, y App/DashboardTab usan useLocation()/useNavigate()
  // (rutas reales, jul-29), así que hay que replicar el mismo wrapper acá o
  // esas pantallas explotan. El ErrorBoundary hace que un crash real de
  // render se vea como el mensaje de error (testeable), no como un throw
  // que tira abajo el test. MemoryRouter en vez de BrowserRouter -- no hay
  // window.location real en jsdom que valga la pena tocar entre tests;
  // initialEntries permite simular entrar directo a una ruta (deep-link).
  return render(
    <ErrorBoundary>
      <ToastProvider>
        <MemoryRouter initialEntries={[rutaInicial]}>
          <App />
        </MemoryRouter>
      </ToastProvider>
    </ErrorBoundary>
  );
}

describe("App", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    // /api/ledger/compartido = relaciones + ledger + recurrencias por persona:
    // se arma con los mocks por persona que definen los tests.
    api.ledgerCompartido.mockImplementation(async () => {
      const { relaciones } = await api.ledgerRelaciones();
      const por_persona = {};
      await Promise.all(relaciones.map(async (rel) => {
        const [ledger, rec] = await Promise.all([
          api.ledger(rel.user_id),
          api.ledgerRecurrencias(rel.user_id).catch(() => null),
        ]);
        por_persona[rel.user_id] = { ledger, recurrencias: rec ? rec.recurrencias : null };
      }));
      return { relaciones, por_persona };
    });
  });

  it("muestra el gate de login cuando la sesión requiere login", async () => {
    api.authStatus.mockResolvedValue({ enabled: true });
    api.me.mockRejectedValue(Object.assign(new Error("no autenticado"), { status: 401 }));

    renderApp();

    expect(await screen.findByText("Iniciar sesión con Google")).toBeInTheDocument();
  });

  // Auditoría Codex 16-sep-26: el backend distingue por qué falló el login
  // de Google (?auth_error=<código>) pero el frontend lo ignoraba siempre.
  it.each([
    ["oauth_rechazado", "Google no pudo completar el inicio de sesión. Intentá nuevamente."],
    ["identidad_invalida", "Google no devolvió una identidad válida y verificada. Intentá nuevamente."],
    ["cuenta_no_autorizada", "Esta cuenta de Google no está autorizada para usar Fincheck."],
  ])("explica el error OAuth %s", async (codigo, mensaje) => {
    api.authStatus.mockResolvedValue({ enabled: true });
    api.me.mockRejectedValue(Object.assign(new Error("no autenticado"), { status: 401 }));

    renderApp(`/resumen?auth_error=${codigo}`);

    expect(await screen.findByText(mensaje)).toBeInTheDocument();
    expect(screen.getByText("Iniciar sesión con Google")).toBeInTheDocument();
  });

  it("no refleja códigos auth_error desconocidos", async () => {
    api.authStatus.mockResolvedValue({ enabled: true });
    api.me.mockRejectedValue(Object.assign(new Error("no autenticado"), { status: 401 }));

    renderApp("/resumen?auth_error=texto_inyectado");

    expect(await screen.findByText("Iniciá sesión con tu cuenta de Google para continuar.")).toBeInTheDocument();
    expect(screen.queryByText("texto_inyectado")).not.toBeInTheDocument();
  });

  it("pide la palabra cuando Google ya validó una identidad nueva", async () => {
    api.authStatus.mockResolvedValue({ enabled: true });
    api.me.mockRejectedValue(Object.assign(new Error("Activación requerida"), { status: 403 }));

    renderApp();

    expect(await screen.findByText("Activar Fincheck")).toBeInTheDocument();
    expect(screen.getByPlaceholderText("Palabra de acceso")).toHaveAttribute("type", "password");
  });

  it("activa una cuenta nueva y muestra onboarding sin montar finanzas", async () => {
    api.authStatus.mockResolvedValue({ enabled: true });
    api.me
      .mockRejectedValueOnce(Object.assign(new Error("Activación requerida"), { status: 403 }))
      .mockResolvedValueOnce({ email: "new@example.com", storage_ready: false });
    api.activateAccess.mockResolvedValue({ ok: true, storage_ready: false });
    const user = userEvent.setup();

    renderApp();
    await user.type(await screen.findByPlaceholderText("Palabra de acceso"), "familia");
    await user.click(screen.getByText("Activar cuenta"));

    expect(await screen.findByText("Tu cuenta ya está activada")).toBeInTheDocument();
    expect(api.activateAccess).toHaveBeenCalledWith("familia");
    expect(api.resumen).not.toHaveBeenCalled();
  });

  // Auditoría UX 15-oct-26: /activate devuelve 401 cuando el pending_identity
  // de la sesión venció (TTL 15min) -- antes solo se mostraba el texto del
  // error ("Volvé a iniciar sesión con Google") sin ningún botón para
  // hacerlo, un callejón sin salida hasta recargar la página a mano.
  it("si la sesión de activación venció, ofrece volver a iniciar sesión con Google en vez de solo texto", async () => {
    api.authStatus.mockResolvedValue({ enabled: true });
    api.me.mockRejectedValue(Object.assign(new Error("Activación requerida"), { status: 403 }));
    api.activateAccess.mockRejectedValue(
      Object.assign(new Error("Volvé a iniciar sesión con Google"), { status: 401 })
    );
    const user = userEvent.setup();

    renderApp();
    await user.type(await screen.findByPlaceholderText("Palabra de acceso"), "familia");
    await user.click(screen.getByText("Activar cuenta"));

    expect(await screen.findByText("Volvé a iniciar sesión con Google")).toBeInTheDocument();
    // No clickeamos el botón: window.location real en jsdom no vale la pena
    // tocarla entre tests (ver comentario de renderApp arriba).
    expect(screen.getByRole("button", { name: "Volver a iniciar sesión con Google" })).toBeInTheDocument();
    expect(screen.queryByText("Activar cuenta")).not.toBeInTheDocument();
  });

  // Auditoría Codex 16-sep-26: si /activate ya activó la cuenta en el
  // backend pero el /me posterior falla, antes se mostraba el mismo error
  // que una activación fallida -- confundía a reintentar algo que ya pasó.
  it("si falla me después de activar, informa que la cuenta ya fue activada y permite reintentar", async () => {
    api.authStatus.mockResolvedValue({ enabled: true });
    api.me
      .mockRejectedValueOnce(Object.assign(new Error("Activación requerida"), { status: 403 }))
      .mockRejectedValueOnce(new Error("Backend temporalmente no disponible"))
      .mockResolvedValueOnce({ email: "new@example.com", storage_ready: true, tiene_familia: false });
    api.activateAccess.mockResolvedValue({ ok: true, storage_ready: true });
    const user = userEvent.setup();

    renderApp();
    await user.type(await screen.findByPlaceholderText("Palabra de acceso"), "familia");
    await user.click(screen.getByText("Activar cuenta"));

    expect(await screen.findByText(/Tu cuenta ya quedó activada/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Reintentar" }));

    expect(await screen.findByText("Resumen mensual")).toBeInTheDocument();
    expect(api.activateAccess).toHaveBeenCalledTimes(1);
    expect(api.me).toHaveBeenCalledTimes(3);
  });

  // Auditoría Codex 16-sep-26: un error no-401/403 al abrir la app dejaba
  // una pantalla muerta sin ningún botón de reintentar.
  it("permite reintentar cuando falla authStatus al abrir la app", async () => {
    api.authStatus
      .mockRejectedValueOnce(new Error("Error de red"))
      .mockResolvedValueOnce({ enabled: false });
    const user = userEvent.setup();

    renderApp();

    expect(await screen.findByText("Error de red")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Reintentar" }));

    expect(await screen.findByText("Resumen mensual")).toBeInTheDocument();
    expect(api.authStatus).toHaveBeenCalledTimes(2);
  });

  it("permite reintentar cuando falla me al abrir la app", async () => {
    api.authStatus.mockResolvedValue({ enabled: true });
    api.me
      .mockRejectedValueOnce(new Error("Error leyendo la sesión"))
      .mockResolvedValueOnce({ email: "martin@example.com", storage_ready: true, tiene_familia: true });
    const user = userEvent.setup();

    renderApp();

    expect(await screen.findByText("Error leyendo la sesión")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Reintentar" }));

    expect(await screen.findByText("Resumen mensual")).toBeInTheDocument();
    expect(api.me).toHaveBeenCalledTimes(2);
  });

  it("sin auth habilitado entra directo a la app y muestra la tab bar inferior", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });

    renderApp();

    expect(await screen.findByText("Resumen mensual")).toBeInTheDocument();
    // Cargar, Proyección y Diccionario no son destinos propios de la tab bar
    // (ago-26, Pagos reemplazó a Cargar: se usa más en la práctica) -- Cargar
    // vive ahora dentro de "Hoy", Proyección/Pagos-interno en "Finanzas" y
    // Diccionario en "Herramientas".
    ["Hoy", "Pagos", "Finanzas", "Movs."].forEach((label) => {
      expect(screen.getByText(label)).toBeInTheDocument();
    });
  });

  it("Recargar vacía la caché y vuelve a pedir los datos de la página (11-dic-26)", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    const { limpiarCacheApi } = await import("@/lib/api");
    renderApp();
    expect(await screen.findByText("Resumen mensual")).toBeInTheDocument();
    const antes = api.resumen.mock.calls.length;

    await userEvent.click(screen.getByRole("button", { name: "Recargar" }));

    expect(limpiarCacheApi).toHaveBeenCalled();
    await waitFor(() => expect(api.resumen.mock.calls.length).toBeGreaterThan(antes));
  });

  it("tirar hacia abajo arriba de todo recarga; un tirón corto no (11-dic-26)", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    const { limpiarCacheApi } = await import("@/lib/api");
    renderApp();
    expect(await screen.findByText("Resumen mensual")).toBeInTheDocument();
    const main = document.querySelector("main");
    const tirar = (dy) => {
      fireEvent.touchStart(main, { touches: [{ clientY: 100 }] });
      fireEvent.touchMove(main, { touches: [{ clientY: 100 + dy }] });
      fireEvent.touchEnd(main);
    };

    tirar(40);
    expect(limpiarCacheApi).not.toHaveBeenCalled();
    tirar(200);
    expect(limpiarCacheApi).toHaveBeenCalledTimes(1);
  });

  it("tocar un ítem de la tab bar cambia de pestaña", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    const user = userEvent.setup();

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(screen.getByRole("link", { name: /^Pagos/ }));

    await waitFor(() => expect(api.adicionales).toHaveBeenCalled());
    expect(screen.queryByText("Resumen mensual")).not.toBeInTheDocument();
  });

  it("el aviso de 'ver como' aclara que fuera de Compartido ves tus datos (auditoría UX 19-28 nov-26)", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    getVerComo.mockReturnValue("dani@example.com");
    try {
      renderApp("/");
      expect(await screen.findByText(/activo solo en Compartido/)).toBeInTheDocument();
    } finally {
      getVerComo.mockReturnValue(null);
    }
  });

  it("el badge de Hoy se refresca al terminar un PDF aunque estés en otra pestaña (3-dic-26)", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    renderApp("/pagos");
    await waitFor(() => expect(api.adicionales).toHaveBeenCalled());
    api.paraHoy.mockResolvedValue({
      total: 1, vencimientos: [], pagos: [],
      movimientos: [{ fuente: "BNA", id: "1", tipo: "gasto", detalle: "Cabify", monto: "4500" }],
      conexiones: { mp: true, gmail: true }, sincronizaciones_pendientes: [],
    });

    act(() => { window.dispatchEvent(new Event("fincheck-pdf-terminado")); });

    expect(await screen.findByRole("link", { name: /^Hoy · 1/ })).toBeInTheDocument();
  });

  it("la tab bar expone la página activa vía aria-current (14-sep-26, auditoría cruzada)", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    const user = userEvent.setup();
    renderApp("/");
    const hoy = await screen.findByRole("link", { name: /^Hoy/ });
    const pagos = screen.getByRole("link", { name: /^Pagos/ });
    expect(hoy).toHaveAttribute("aria-current", "page");
    expect(pagos).not.toHaveAttribute("aria-current");

    await user.click(pagos);

    await waitFor(() => expect(pagos).toHaveAttribute("aria-current", "page"));
    expect(hoy).not.toHaveAttribute("aria-current");
  });

  it("el detalle de cuotas arranca expandido (hallazgo real: es la fuente de la verdad de por qué el mes salió caro) y recuerda cuando el usuario lo pliega", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    const user = userEvent.setup();

    const { unmount } = renderApp();

    // "Cuotas activas" vive en el segmento "Cuotas" de Finanzas, no en
    // "Resumen" (default) -- hay que cambiar de segmento primero.
    await screen.findByText("Resumen mensual");
    await user.click(screen.getByRole("button", { name: /^Cuotas/ }));
    expect(await screen.findByText("Compromisos en cuotas")).toBeInTheDocument();
    expect(screen.getByText("Notebook")).toBeInTheDocument();
    await user.click(screen.getByText(/Cuotas activas/));
    expect(screen.queryByText("Notebook")).not.toBeInTheDocument();

    // Se guardó en localStorage: un remount conserva la decisión de plegarlo.
    unmount();
    renderApp();
    await screen.findByText("Resumen mensual");
    await user.click(screen.getByRole("button", { name: /^Cuotas/ }));
    await screen.findByText("Compromisos en cuotas");
    expect(screen.queryByText("Notebook")).not.toBeInTheDocument();
  });

  it("el total general de cuotas queda oculto detrás de un toggle", async () => {
    // Bug real (jul-29): Martin/Dani confundían el total de cuotas de UN
    // mes ($247k) con lo que queda pendiente en TODOS los meses futuros
    // (~$880k) -- se agregó este toggle para mostrar el segundo sin
    // saturar la vista default. Con el mock (Notebook, ini=1/fin=12/m=15000,
    // mesElegido="jul-26" -> mn=7), el total general = 15000 × (12-7+1) = 90000.
    api.authStatus.mockResolvedValue({ enabled: false });
    const user = userEvent.setup();

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(screen.getByRole("button", { name: /^Cuotas/ }));
    await screen.findByText("Compromisos en cuotas");

    expect(screen.getByText("••••••")).toBeInTheDocument();
    await user.click(screen.getByText("Ver total general de cuotas"));
    expect(screen.getByText(/90\.000/)).toBeInTheDocument();

    await user.click(screen.getByText("Ocultar total general"));
    expect(screen.getByText("••••••")).toBeInTheDocument();
  });

  it("Cuotas muestra un horizonte útil y resuelve bien el estado sin compromisos", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    api.cuotas.mockResolvedValueOnce({
      meses: ["jul-26"], mesnum: { "jul-26": 24318 }, kpis: { "jul-26": {} },
      cuotas: [], vencs: [], series: {}, promedios: {},
    });

    renderApp("/cuotas");

    expect(await screen.findByText("Compromiso por mes")).toBeInTheDocument();
    expect(screen.getByText("No tenés cuotas activas este mes")).toBeInTheDocument();
    expect(screen.getByText("Sin compromisos en los próximos meses.")).toBeInTheDocument();
    expect(screen.getByText("No hay cuotas pendientes desde este mes.")).toBeInTheDocument();
    expect(screen.getByText("Sin compromisos pendientes")).toBeInTheDocument();
  });

  // Cuotas como agenda de compromisos futuros (ago-12, propuesta de Codex):
  // antes era un ranking correcto de "cuánto pesa ahora" -- ahora responde
  // más rápido "sube o baja el mes que viene", "cuándo se libera algo
  // relevante" y "qué cuotas lo explican", sin mezclar el compromiso
  // mensual con el total pendiente de todos los meses futuros.
  describe("Cuotas: agenda de compromisos futuros", () => {
    it("muestra el total mensual y la cantidad de cuotas activas", async () => {
      api.authStatus.mockResolvedValue({ enabled: false });
      api.cuotas.mockResolvedValueOnce({
        meses: ["jul-26"], mesnum: { "jul-26": 24318 }, kpis: {},
        cuotas: [
          { n: "Notebook", t: "Visa", m: 15000, ini: 24312, fin: 24323 },
          { n: "Heladera", t: "MC", m: 8000, ini: 24310, fin: 24320 },
        ],
        vencs: [], series: {}, promedios: {},
      });

      renderApp("/cuotas");

      const hero = (await screen.findByText("Compromiso de jul-26")).closest('[data-slot="card"]');
      expect(within(hero).getByText(/\$\s*23\.000/)).toBeInTheDocument();
      expect(within(hero).getByText("2 cuotas activas este mes")).toBeInTheDocument();
    });

    it("el mes siguiente MENOR muestra 'liberás $X', en verde", async () => {
      api.authStatus.mockResolvedValue({ enabled: false });
      api.cuotas.mockResolvedValueOnce({
        meses: ["jul-26"], mesnum: { "jul-26": 24318 }, kpis: {},
        // Termina exactamente en jul-26 (fin=24318) -- en ago-26 ya no está.
        cuotas: [{ n: "Notebook", t: "Visa", m: 15000, ini: 24312, fin: 24318 }],
        vencs: [], series: {}, promedios: {},
      });

      renderApp("/cuotas");

      const texto = await screen.findByText(/El mes que viene liberás \$\s*15\.000/);
      expect(texto).toHaveClass("text-success");
    });

    it("el mes siguiente MAYOR muestra 'se suman $X', en rojo", async () => {
      api.authStatus.mockResolvedValue({ enabled: false });
      api.cuotas.mockResolvedValueOnce({
        meses: ["jul-26"], mesnum: { "jul-26": 24318 }, kpis: {},
        cuotas: [
          { n: "Notebook", t: "Visa", m: 10000, ini: 24312, fin: 24320 }, // sigue activa
          { n: "Bici", t: "MC", m: 5000, ini: 24319, fin: 24325 }, // empieza el mes que viene
        ],
        vencs: [], series: {}, promedios: {},
      });

      renderApp("/cuotas");

      const texto = await screen.findByText(/El mes que viene se suman \$\s*5\.000/);
      expect(texto).toHaveClass("text-destructive");
    });

    it("totales iguales entre este mes y el siguiente muestran copy neutral", async () => {
      api.authStatus.mockResolvedValue({ enabled: false });
      api.cuotas.mockResolvedValueOnce({
        meses: ["jul-26"], mesnum: { "jul-26": 24318 }, kpis: {},
        cuotas: [{ n: "Notebook", t: "Visa", m: 10000, ini: 24310, fin: 24325 }], // activa ambos meses
        vencs: [], series: {}, promedios: {},
      });

      renderApp("/cuotas");

      const texto = await screen.findByText("El mes que viene se mantiene igual");
      expect(texto).toHaveClass("text-muted-foreground");
    });

    it("sin cuotas actuales ni futuras muestra 'Sin compromisos pendientes'", async () => {
      api.authStatus.mockResolvedValue({ enabled: false });
      api.cuotas.mockResolvedValueOnce({
        meses: ["jul-26"], mesnum: { "jul-26": 24318 }, kpis: {},
        cuotas: [], vencs: [], series: {}, promedios: {},
      });

      renderApp("/cuotas");

      expect(await screen.findByText("Sin compromisos pendientes")).toBeInTheDocument();
    });

    it("sin cuotas actuales pero con una que empieza el mes siguiente, muestra el aumento correctamente", async () => {
      api.authStatus.mockResolvedValue({ enabled: false });
      api.cuotas.mockResolvedValueOnce({
        meses: ["jul-26"], mesnum: { "jul-26": 24318 }, kpis: {},
        cuotas: [{ n: "Bici", t: "MC", m: 5000, ini: 24319, fin: 24325 }], // arranca ago-26
        vencs: [], series: {}, promedios: {},
      });

      renderApp("/cuotas");

      expect(await screen.findByText("No tenés cuotas activas este mes")).toBeInTheDocument();
      expect(screen.getByText(/El mes que viene se suman \$\s*5\.000/)).toBeInTheDocument();
    });

    it("el copy diferencia claramente el compromiso mensual de la suma pendiente total, con la fórmula inclusiva correcta", async () => {
      api.authStatus.mockResolvedValue({ enabled: false });
      api.cuotas.mockResolvedValueOnce({
        meses: ["jul-26"], mesnum: { "jul-26": 24318 }, kpis: {},
        cuotas: [
          { n: "A", t: "Visa", m: 10000, ini: 24310, fin: 24318 }, // termina este mes: 1 mes restante
          { n: "B", t: "MC", m: 5000, ini: 24310, fin: 24320 }, // quedan jul, ago, sept: 3 meses
        ],
        vencs: [], series: {}, promedios: {},
      });
      const user = userEvent.setup();

      renderApp("/cuotas");
      const heroCard = (await screen.findByText("Compromiso de jul-26")).closest('[data-slot="card"]');

      expect(within(heroCard).getByText(/\$\s*15\.000/)).toBeInTheDocument(); // 10.000 + 5.000
      expect(within(heroCard).getByText("Total de cuotas pendientes desde jul-26")).toBeInTheDocument();
      expect(within(heroCard).getByText("••••••")).toBeInTheDocument(); // oculto por defecto

      await user.click(within(heroCard).getByText("Ver total general de cuotas"));
      // A: 10.000 × 1 + B: 5.000 × 3 = 25.000
      expect(within(heroCard).getByText(/\$\s*25\.000/)).toBeInTheDocument();
      expect(within(heroCard).getByText("Suma de todas las mensualidades que quedan.")).toBeInTheDocument();

      await user.click(screen.getByText("Ocultar total general"));
      expect(screen.getByText("••••••")).toBeInTheDocument();
    });

    it("horizonte: cada mes suma solo lo activo, calcula la diferencia contra el anterior y refleja subas y bajas", async () => {
      api.authStatus.mockResolvedValue({ enabled: false });
      api.cuotas.mockResolvedValueOnce({
        meses: ["jul-26"], mesnum: { "jul-26": 24318 }, kpis: {},
        cuotas: [
          { n: "A", t: "Visa", m: 5000, ini: 24310, fin: 24318 }, // activa solo jul-26 (base)
          { n: "B", t: "MC", m: 8000, ini: 24319, fin: 24320 }, // activa ago-26 y sept-26
        ],
        vencs: [], series: {}, promedios: {},
      });

      renderApp("/cuotas");
      const horizonte = (await screen.findByText("Compromiso por mes")).closest('[data-slot="card"]');

      // jul-26 (base, "Este mes"): solo A = 5.000, sin diferencia mostrada.
      const filaJul = within(horizonte).getByText("Este mes").closest(".grid");
      expect(within(filaJul).getByText(/\$\s*5\.000/)).toBeInTheDocument();
      expect(within(filaJul).getByText("jul-26")).toBeInTheDocument(); // etiqueta real como apoyo

      // ago-26: A termina, B empieza -- 8.000, sube +3.000 (rojo).
      const filaAgo = within(horizonte).getByText("ago-26", { selector: "span" }).closest(".grid");
      expect(within(filaAgo).getByText(/\$\s*8\.000/)).toBeInTheDocument();
      expect(within(filaAgo).getByText(/\+\$\s*3\.000/)).toHaveClass("text-destructive");

      // sept-26: B se mantiene, sin cambio -- sin indicador.
      const filaSept = within(horizonte).getByText("sept-26").closest(".grid");
      expect(within(filaSept).getByText(/\$\s*8\.000/)).toBeInTheDocument();
      expect(within(filaSept).queryByText(/^[+−]/)).not.toBeInTheDocument();

      // oct-26: B termina -- baja a 0 ("Sin compromiso"), diferencia −$8.000 (verde).
      const filaOct = within(horizonte).getByText("oct-26").closest(".grid");
      expect(within(filaOct).getByText("Sin compromiso")).toBeInTheDocument();
      expect(within(filaOct).getByText(/−\$\s*8\.000/)).toHaveClass("text-success");
    });

    it("horizonte: cruza diciembre → enero con las etiquetas de mes correctas", async () => {
      api.authStatus.mockResolvedValue({ enabled: false });
      api.cuotas.mockResolvedValueOnce({
        meses: ["dic-26"], mesnum: { "dic-26": 24323 }, kpis: {},
        // oct-26 (24321) a ene-27 (24324): activa en dic-26 y ene-27, no en feb-27.
        cuotas: [{ n: "A", t: "Visa", m: 1000, ini: 24321, fin: 24324 }],
        vencs: [], series: {}, promedios: {},
      });

      renderApp("/cuotas");
      const horizonte = (await screen.findByText("Compromiso por mes")).closest('[data-slot="card"]');

      expect(within(horizonte).getByText("ene-27")).toBeInTheDocument();
      expect(within(horizonte).getByText("feb-27")).toBeInTheDocument();
      const filaFeb = within(horizonte).getByText("feb-27").closest(".grid");
      expect(within(filaFeb).getByText("Sin compromiso")).toBeInTheDocument();
    });

    it("horizonte: si todos los meses quedan en cero, muestra un estado compacto en vez de seis barras vacías", async () => {
      api.authStatus.mockResolvedValue({ enabled: false });
      api.cuotas.mockResolvedValueOnce({
        meses: ["jul-26"], mesnum: { "jul-26": 24318 }, kpis: {},
        cuotas: [], vencs: [], series: {}, promedios: {},
      });

      renderApp("/cuotas");
      const horizonte = (await screen.findByText("Compromiso por mes")).closest('[data-slot="card"]');

      expect(within(horizonte).getByText("Sin compromisos en los próximos meses.")).toBeInTheDocument();
      expect(within(horizonte).queryByText("Este mes")).not.toBeInTheDocument();
    });

    it("liberaciones: agrupa por mes de fin, suma y ordena correctamente, con hasta 2 nombres y el resto plegado", async () => {
      api.authStatus.mockResolvedValue({ enabled: false });
      api.cuotas.mockResolvedValueOnce({
        meses: ["jul-26"], mesnum: { "jul-26": 24318 }, kpis: {},
        cuotas: [
          // Grupo jul-26 (fin=24318): 3 cuotas -- orden por monto desc, 2 nombres + "y 1 más".
          { n: "Grande", t: "Visa", m: 9000, ini: 24310, fin: 24318 },
          { n: "Media", t: "Visa", m: 5000, ini: 24310, fin: 24318 },
          { n: "Chica", t: "Visa", m: 1000, ini: 24310, fin: 24318 },
          // Grupo ago-26 (fin=24319).
          { n: "Solo", t: "MC", m: 4000, ini: 24310, fin: 24319 },
          // Grupo sept-26 (fin=24320).
          { n: "Otra", t: "MC", m: 2000, ini: 24310, fin: 24320 },
          // Grupo oct-26 (fin=24321) -- 4to grupo, queda en "Liberaciones posteriores".
          { n: "MasTarde", t: "Amex", m: 1000, ini: 24310, fin: 24321 },
        ],
        vencs: [], series: {}, promedios: {},
      });
      const user = userEvent.setup();

      renderApp("/cuotas");
      const liberaciones = (await screen.findByText("Próximas liberaciones")).closest('[data-slot="card"]');
      const texto = liberaciones.textContent;

      // Orden cronológico: jul, ago, sept (los primeros 3 grupos).
      const posJul = texto.indexOf("Después de jul-26");
      const posAgo = texto.indexOf("Después de ago-26");
      const posSept = texto.indexOf("Después de sept-26");
      expect(posJul).toBeGreaterThan(-1);
      expect(posAgo).toBeGreaterThan(posJul);
      expect(posSept).toBeGreaterThan(posAgo);
      expect(texto).not.toContain("oct-26"); // 4to grupo no visible todavía

      const grupoJul = within(liberaciones).getByText("Después de jul-26").closest(".flex");
      expect(within(grupoJul).getByText(/Liberás \$\s*15\.000/)).toBeInTheDocument(); // 9000+5000+1000
      expect(within(grupoJul).getByText(/Terminan Grande, Media y 1 más/)).toBeInTheDocument();

      const resto = screen.getByText("Liberaciones posteriores").closest('[data-slot="card"]');
      expect(within(resto).getByText("1")).toBeInTheDocument();
      await user.click(screen.getByText("Liberaciones posteriores"));
      expect(await screen.findByText("Después de oct-26")).toBeInTheDocument();
      expect(screen.getByText(/Terminan MasTarde/)).toBeInTheDocument();
    });

    it("detalle activo: ordena por fin y luego monto, calcula meses restantes de forma inclusiva y excluye cuotas futuras", async () => {
      api.authStatus.mockResolvedValue({ enabled: false });
      api.cuotas.mockResolvedValueOnce({
        meses: ["jul-26"], mesnum: { "jul-26": 24318 }, kpis: {},
        cuotas: [
          { n: "TerminaYa", t: "Visa", m: 2000, ini: 24310, fin: 24318 }, // último mes
          { n: "TerminaYaChica", t: "Visa", m: 500, ini: 24310, fin: 24318 }, // mismo fin, menor monto
          { n: "MedioPlazo", t: "MC", m: 5000, ini: 24310, fin: 24320 }, // quedan 3 meses
          { n: "Futura", t: "Amex", m: 1000, ini: 24319, fin: 24325 }, // todavía no empezó
        ],
        vencs: [], series: {}, promedios: {},
      });

      renderApp("/cuotas");
      await screen.findByText("Compromisos en cuotas");
      // "Cuotas activas" ya arranca expandida (hallazgo real de la
      // auditoría de reorganización, ago-26) -- ya no hace falta el click.
      const detalle = screen.getByText("TerminaYa").closest('[data-slot="card"]');

      expect(within(detalle).queryByText("Futura")).not.toBeInTheDocument(); // no empezó, no es "activa"
      // TerminaYa y TerminaYaChica comparten fin=mn -- ambas quedan en "Último mes".
      expect(within(detalle).getAllByText(/Último mes/)).toHaveLength(2);

      const texto = detalle.textContent;
      expect(texto.indexOf("TerminaYa")).toBeLessThan(texto.indexOf("TerminaYaChica")); // mismo fin, mayor monto primero
      expect(texto.indexOf("TerminaYaChica")).toBeLessThan(texto.indexOf("MedioPlazo")); // fin más próximo primero

      const filaMedio = within(detalle).getByText("MedioPlazo").closest("div").parentElement;
      expect(within(filaMedio).getByText(/Quedan 3 meses/)).toBeInTheDocument();

      expect(detalle.textContent).not.toMatch(/\d+\s*de\s*\d+/); // nunca "cuota X de Y"
    });

    describe("fechas y vencimientos (reloj simulado)", () => {
      // globalThis.process (no `process` a secas): el eslint de este
      // proyecto solo declara globals de navegador, "process" solo existe
      // en tiempo de test (Node/Vitest) -- acceder vía globalThis evita un
      // no-undef sin tener que tocar la config de eslint para un solo test.
      const TZ_ORIGINAL = globalThis.process.env.TZ;

      afterEach(() => {
        vi.useRealTimers();
        globalThis.process.env.TZ = TZ_ORIGINAL;
      });

      it("hoy, mañana y en N días usan fecha local; pasados quedan afuera y se ordenan cronológicamente", async () => {
        vi.useFakeTimers({ shouldAdvanceTime: true });
        vi.setSystemTime(new Date(2026, 7, 12, 10, 0, 0)); // 12 ago 2026, 10:00 hora local del entorno
        api.authStatus.mockResolvedValue({ enabled: false });
        api.cuotas.mockResolvedValueOnce({
          meses: ["jul-26"], mesnum: { "jul-26": 24318 }, kpis: {},
          cuotas: [], vencs: [
            { tarjeta: "Pasado", fecha: "2026-08-10", monto: 999, desc: "ya pasó" },
            { tarjeta: "Amex", fecha: "2026-08-19", monto: 3000, desc: "en 7 días" },
            { tarjeta: "Visa", fecha: "2026-08-12", monto: 1000, desc: "hoy" },
            { tarjeta: "MC", fecha: "2026-08-13", monto: 2000, desc: "mañana" },
          ], series: {}, promedios: {},
        });
        const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });

        renderApp("/cuotas");
        await screen.findByText("Compromisos en cuotas");
        await user.click(screen.getByText("Próximos vencimientos"));
        const vencimientos = screen.getByText("Próximos vencimientos").closest('[data-slot="card"]');

        expect(within(vencimientos).queryByText(/Pasado/)).not.toBeInTheDocument();
        // Escopeado a la fila (no a toda la card): el resumen plegado
        // también muestra la fecha del primer vencimiento, ambigua con la
        // propia fila si se busca en toda la card.
        const filaVisa = within(vencimientos).getByText("Visa").closest(".flex");
        expect(within(filaVisa).getByText(/hoy \(12\/08\)/)).toBeInTheDocument();
        const filaMC = within(vencimientos).getByText("MC").closest(".flex");
        expect(within(filaMC).getByText(/mañana \(13\/08\)/)).toBeInTheDocument();
        const filaAmex = within(vencimientos).getByText("Amex").closest(".flex");
        expect(within(filaAmex).getByText(/en 7 días \(19\/08\)/)).toBeInTheDocument();

        const texto = vencimientos.textContent;
        expect(texto.indexOf("Visa")).toBeLessThan(texto.indexOf("MC"));
        expect(texto.indexOf("MC")).toBeLessThan(texto.indexOf("Amex"));
      });

      it("un horario nocturno de Buenos Aires (UTC ya en el día siguiente) no excluye el vencimiento de HOY", async () => {
        // 2026-08-15T02:30:00Z = 2026-08-14 23:30 en Argentina (UTC-3) --
        // con new Date().toISOString() (bug real, ver code review ago-12)
        // "hoy" quedaba en 2026-08-15, un día adelantado, y un vencimiento
        // de HOY (14) se filtraba como si ya hubiera pasado.
        globalThis.process.env.TZ = "America/Argentina/Buenos_Aires";
        vi.useFakeTimers({ shouldAdvanceTime: true });
        vi.setSystemTime(new Date("2026-08-15T02:30:00Z"));
        api.authStatus.mockResolvedValue({ enabled: false });
        api.cuotas.mockResolvedValueOnce({
          meses: ["jul-26"], mesnum: { "jul-26": 24318 }, kpis: {},
          cuotas: [], vencs: [{ tarjeta: "Visa", fecha: "2026-08-14", monto: 1000, desc: "hoy en Argentina" }],
          series: {}, promedios: {},
        });
        const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });

        renderApp("/cuotas");
        await screen.findByText("Compromisos en cuotas");
        await user.click(screen.getByText("Próximos vencimientos"));

        // Escopeado a la fila: el resumen plegado de la card también
        // muestra "hoy (14/08)" (es el único/primer vencimiento), ambiguo
        // si se busca en toda la card.
        const fila = (await screen.findByText(/hoy en Argentina/)).closest(".flex");
        expect(within(fila).getByText(/hoy \(14\/08\)/)).toBeInTheDocument();
      });

      it("sin vencimientos próximos mantiene el estado vacío", async () => {
        vi.useFakeTimers({ shouldAdvanceTime: true });
        vi.setSystemTime(new Date(2026, 7, 12, 10, 0, 0));
        api.authStatus.mockResolvedValue({ enabled: false });
        api.cuotas.mockResolvedValueOnce({
          meses: ["jul-26"], mesnum: { "jul-26": 24318 }, kpis: {},
          cuotas: [], vencs: [], series: {}, promedios: {},
        });
        const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });

        renderApp("/cuotas");
        await screen.findByText("Compromisos en cuotas");
        await user.click(screen.getByText("Próximos vencimientos"));

        expect(await screen.findByText("Sin vencimientos próximos cargados.")).toBeInTheDocument();
      });
    });

    it("cambiar de mes desde el selector de Cuotas no dispara un nuevo request al backend", async () => {
      api.authStatus.mockResolvedValue({ enabled: false });
      api.cuotas.mockResolvedValueOnce({
        meses: ["jun-26", "jul-26", "ago-26"], mesnum: { "jun-26": 24317, "jul-26": 24318, "ago-26": 24319 }, kpis: {},
        cuotas: [{ n: "Notebook", t: "Visa", m: 10000, ini: 24310, fin: 24325 }],
        vencs: [], series: {}, promedios: {},
      });
      const user = userEvent.setup();

      renderApp("/cuotas");
      await screen.findByText("Compromisos en cuotas");

      await user.click(screen.getByRole("combobox"));
      await user.click(screen.getByRole("option", { name: "jun-26" }));

      expect(await screen.findByText("Compromiso de jun-26")).toBeInTheDocument();
      expect(api.cuotas).toHaveBeenCalledTimes(1);
    });

    it("'Próximos resúmenes' solo se muestra cuando proyectado.disponible es verdadero", async () => {
      api.authStatus.mockResolvedValue({ enabled: false });
      api.proyectado.mockResolvedValue({ disponible: false, meses: [], tarjetas: {} });

      renderApp("/cuotas");
      await screen.findByText("Compromisos en cuotas");

      expect(screen.queryByText("Próximos resúmenes")).not.toBeInTheDocument();
    });

    it("'Próximos resúmenes' agrupa por mes primero, con el total del mes y la etiqueta real de cada tarjeta", async () => {
      // 2-sep-26: pedido de Martin, "así sé cuánto voy a gastar mes a
      // mes" -- el total del mes tiene que ser lo prominente, no un
      // agrupado por Visa/Mastercard como antes.
      //
      // Dos quirks de dónde vive cada cosa (Dashboard.jsx): el fetch de
      // api.proyectado() solo dispara con seg==="cuotas" (`if (seg !==
      // "cuotas") return`), pero la card que lo MUESTRA (ResumenSegment)
      // solo monta con seg==="resumen" -- hace falta entrar por /cuotas
      // primero (dispara el fetch) y recién después cambiar a la pestaña
      // Resumen (donde ya está el dato en el estado del padre).
      api.authStatus.mockResolvedValue({ enabled: false });
      api.resumen.mockResolvedValueOnce({
        meses: ["ago-26"], mesnum: { "ago-26": 8 },
        kpis: { "ago-26": { saldo: 0 } }, cuotas: [], vencs: [], series: {}, promedios: {},
      });
      api.proyectado.mockResolvedValue({
        disponible: true,
        meses: [
          {
            mes: "ago-26", total: 1700,
            tarjetas: [
              { etiqueta: "BNA VISA", consumos: 1000, cuotas: 500, total: 1500 },
              { etiqueta: "Santander VISA", consumos: 0, cuotas: 200, total: 200 },
            ],
          },
        ],
      });
      const user = userEvent.setup();

      renderApp("/cuotas");
      await screen.findByText("Compromisos en cuotas");
      await user.click(screen.getByRole("button", { name: "Resumen" })); // FinanzasPillNav
      await screen.findByText("Saldo del mes");
      await user.click(await screen.findByText("Próximos resúmenes"));

      const card = (await screen.findByText("Próximos resúmenes")).closest('[data-slot="card"]');
      expect(within(card).getByText("ago-26")).toBeInTheDocument();
      expect(within(card).getByText("$ 1.700")).toBeInTheDocument();
      expect(within(card).getByText(/BNA VISA/)).toBeInTheDocument();
      expect(within(card).getByText(/Santander VISA/)).toBeInTheDocument();
    });

    it("desde Cuotas, la navegación de Finanzas y la selección de mes compartida con Categorías siguen funcionando", async () => {
      api.authStatus.mockResolvedValue({ enabled: false });
      api.cuotas.mockResolvedValueOnce({
        meses: ["jun-26", "jul-26"], mesnum: { "jun-26": 24317, "jul-26": 24318 }, kpis: {},
        cuotas: [], vencs: [], series: {}, promedios: {},
      });
      api.dashboardCategorias.mockResolvedValueOnce({
        meses: ["jun-26", "jul-26"], mesnum: { "jun-26": 24317, "jul-26": 24318 }, kpis: {},
        cuotas: [], vencs: [], series: { Supermercado: [1000, 2000] }, promedios: {},
      });
      const user = userEvent.setup();

      renderApp("/cuotas");
      await screen.findByText("Compromisos en cuotas");

      await user.click(screen.getByRole("combobox"));
      await user.click(screen.getByRole("option", { name: "jun-26" }));
      await screen.findByText("Compromiso de jun-26");

      await user.click(screen.getByRole("button", { name: "Categ." }));
      await screen.findByText("Dónde se fue la plata");
      expect(screen.getByRole("combobox")).toHaveTextContent("jun-26");

      await user.click(screen.getByRole("button", { name: "Resumen" }));
      expect(await screen.findByText("Resumen mensual")).toBeInTheDocument();
    });
  });

  it("Resumen: volver a una pestaña ya visitada muestra el caché sin esperar el refresh de fondo (ago-11)", async () => {
    // Antes cada cambio de segmento (Resumen/Cuotas/Categorías) pedía todo
    // de nuevo por red y tapaba el contenido con "Cargando..." aunque ya
    // se hubiera visto hace instantes. Ahora se guarda el último dato
    // bueno por segmento -- este test deja el fetch de la SEGUNDA visita
    // a Resumen colgado a propósito (nunca resuelve): si el contenido
    // igual aparece, es porque vino del caché, no de ese fetch.
    api.authStatus.mockResolvedValue({ enabled: false });
    const user = userEvent.setup();

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(screen.getByRole("button", { name: /^Cuotas/ }));
    await screen.findByText("Compromisos en cuotas");

    api.resumen.mockImplementationOnce(() => new Promise(() => {}));
    await user.click(screen.getByRole("button", { name: "Resumen" }));
    expect(screen.getByText("Resumen mensual")).toBeInTheDocument();
  });

  it("el campo de mes es un desplegable, no un input de texto libre", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    api.paraHoy.mockResolvedValue({ total: 0, vencimientos: [], pagos: [], movimientos: [], conexiones: { mp: true, gmail: true }, sincronizaciones_pendientes: [] });
    const user = userEvent.setup();

    renderApp();

    await screen.findByText("Resumen mensual");
    // Cargar ya no es un tab propio (ago-26, reemplazado por Pagos) -- vive
    // dentro de "Hoy" ahora.
    await user.click(await screen.findByText(/^Hoy/));
    await user.click(await screen.findByRole("button", { name: /^Cargar gasto/ }));
    await waitFor(() => expect(api.categorias).toHaveBeenCalled());

    // El viejo <Input placeholder="ago-26"/> ya no debe existir en ningún lado.
    expect(screen.queryByPlaceholderText("ago-26")).not.toBeInTheDocument();
    // En su lugar, un combobox de Radix (SelectMes) para elegir el mes.
    // "Cargar gasto" va primero en el DOM (hallazgo real de jerarquía,
    // ago-26: antes quedaba enterrada detrás de Deshacer/Carga Manual), así
    // que su propio SelectMes (atras=0 adelante=2, exactamente 3 opciones)
    // es el primer combobox de la pantalla.
    const selectorMes = screen.getAllByRole("combobox")[0];
    await user.click(selectorMes);
    expect(screen.getAllByRole("option")).toHaveLength(3);
  });

  it("Movimientos > Tarjeta no rompe con una fila compartida sin compartido_con (bug real)", async () => {
    // GASTOS TC no guarda "con quién" (a diferencia de GASTOS BOT) -- el
    // backend manda compartido_tipo="$" con compartido_con=null cuando el
    // consumo tiene un monto compartido. Antes del fix, esto tiraba abajo
    // TODA la app (Avatar->initials hacía null.split(...)), sin
    // ErrorBoundary se veía como una pantalla en negro (dark mode) o en
    // blanco, sin ningún mensaje.
    api.authStatus.mockResolvedValue({ enabled: false });
    api.listarGastosTC.mockResolvedValue([
      {
        fila: 5, hoja: "GASTOS TC", medio: "Visa", descripcion: "Super", monto: 20000,
        categoria: "Supermercado", compartido_tipo: "$", compartido_valor: 10000, compartido_con: null,
      },
    ]);
    const user = userEvent.setup();

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(screen.getByText("Movs."));
    await user.click(screen.getByText("Tarjeta"));

    expect(await screen.findByText("Super")).toBeInTheDocument();
    // Si hubiera roto, esto no existiría -- lo que se ve sería el mensaje
    // del ErrorBoundary en su lugar.
    expect(screen.queryByText("Algo se rompió al mostrar esta pantalla.")).not.toBeInTheDocument();
  });

  it("Movimientos > Tarjeta resuelve el nombre de compartido_con, no muestra el uuid crudo (bug real, 11-sep-26)", async () => {
    // GASTOS TC ya guarda "con quién" (shared_with_user_id) igual que GASTOS
    // BOT -- el branch de MovimientosTab para "GASTOS TC" no pasaba
    // `relaciones` a FilaEditable, así que nombreCompartido() nunca
    // encontraba la relación y caía al fallback: mostraba el uuid crudo en
    // vez del nombre de la persona.
    api.authStatus.mockResolvedValue({ enabled: false });
    api.listarGastosTC.mockResolvedValue([
      {
        fila: 5, hoja: "GASTOS TC", medio: "Visa", descripcion: "Alamo National", monto: 97815,
        categoria: "Viajes", compartido_tipo: "%", compartido_valor: 48845, compartido_con: "u-dani",
      },
    ]);
    const user = userEvent.setup();

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(screen.getByText("Movs."));
    await user.click(screen.getByText("Tarjeta"));

    expect(await screen.findByText("Alamo National")).toBeInTheDocument();
    expect(await screen.findByText(/Daniela/)).toBeInTheDocument();
    expect(screen.queryByText("u-dani")).not.toBeInTheDocument();
  });

  it("Movimientos: editar el mes de una fila la manda a otro mes (ago-10)", async () => {
    // Auditoría de Mis Finanzas #8: antes no había forma de corregir el mes
    // de un gasto mal imputado sin editar el Sheet a mano -- "mes" se suma
    // a monto/categoría/descripción como campo editable.
    api.authStatus.mockResolvedValue({ enabled: false });
    api.buscarMovimientos.mockResolvedValue({ resultados: [
      { fila: 5, hoja: "GASTOS TC", mes: mesActual(), medio: "Visa", descripcion: "Super", monto: 20000, categoria: "Supermercado" },
    ] });
    api.modificarGastoTC.mockResolvedValue({ ok: true, fila: 5, campo: "mes", valor: 46296 });
    const user = userEvent.setup();
    const mesSiguiente = sumarMes(mesActual(), 1);

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(screen.getByText("Movs."));
    await user.click(await screen.findByRole("button", { name: /^Editar Super/ }));

    const panel = screen.getByRole("dialog");
    await user.click(within(panel).getByRole("combobox", { name: "Mes" }));
    await user.click(await screen.findByRole("option", { name: mesSiguiente }));
    await user.click(within(panel).getByRole("button", { name: "Guardar" }));

    await waitFor(() => expect(api.modificarGastoTC).toHaveBeenCalledWith(5, "mes", mesSiguiente));
  });

  it("Movimientos: al cambiar de fuente retira las filas viejas mientras carga", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    api.buscarMovimientos.mockResolvedValue({ resultados: [
      { fila: 5, hoja: "GASTOS TC", medio: "Visa", descripcion: "Fila tarjeta", monto: 20000, categoria: "Supermercado" },
    ] });
    let resolverManual;
    api.listarGastos.mockImplementation(() => new Promise((resolve) => { resolverManual = resolve; }));
    const user = userEvent.setup();

    renderApp();
    await screen.findByText("Resumen mensual");
    await user.click(screen.getByText("Movs."));
    await screen.findByText("Fila tarjeta");

    await user.click(screen.getByRole("button", { name: "Manual" }));
    expect(screen.queryByText("Fila tarjeta")).not.toBeInTheDocument();

    resolverManual([
      { fila: 5, hoja: "GASTOS BOT", medio: "Efectivo", descripcion: "Fila manual", monto: 1000, categoria: "Supermercado" },
    ]);
    expect(await screen.findByText("Fila manual")).toBeInTheDocument();
  });

  it("Movimientos: busca una descripcion en todo el historial y todas las fuentes", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    api.buscarMovimientos.mockResolvedValueOnce({ resultados: [] });
    api.buscarMovimientos.mockResolvedValueOnce({
      resultados: [
        { fila: 4, hoja: "GASTOS TC", mes: "may-26", medio: "VISA", descripcion: "Netflix mayo", monto: 10000, categoria: "Entretenimiento" },
        { fila: 9, hoja: "GASTOS BOT", mes: "jul-26", medio: "Transferencia", descripcion: "Netflix julio", monto: 12000, categoria: "Entretenimiento" },
      ],
      cantidad: 2, total: 22000, truncado: false,
    });
    const user = userEvent.setup();

    renderApp();
    await screen.findByText("Resumen mensual");
    await user.click(screen.getByText("Movs."));
    await user.click(await screen.findByRole("button", { name: "Buscar" }));
    await user.type(screen.getByLabelText("Filtrar por descripción o categoría"), "Netflix");
    await user.click(screen.getByRole("button", { name: /Buscar en todo/ }));

    await waitFor(() => expect(api.buscarMovimientos).toHaveBeenLastCalledWith({ texto: "Netflix", fuente: "todas" }));
    expect(await screen.findByText("Netflix mayo")).toBeInTheDocument();
    expect(screen.getByText("Netflix julio")).toBeInTheDocument();
    expect(screen.getByText("Volver a " + mesActual())).toBeInTheDocument();
    expect(screen.getByText("2 movimientos")).toBeInTheDocument();
  });

  it("Cargar gasto envía el formulario y muestra el mensaje de éxito", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    api.paraHoy.mockResolvedValue({ total: 0, vencimientos: [], pagos: [], movimientos: [], conexiones: { mp: true, gmail: true }, sincronizaciones_pendientes: [] });
    const user = userEvent.setup();

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(await screen.findByText(/^Hoy/));
    await user.click(await screen.findByRole("button", { name: /^Cargar gasto/ }));
    await waitFor(() => expect(api.categorias).toHaveBeenCalled());

    await user.type(screen.getByPlaceholderText("¿En qué gastaste?"), "Verduleria");
    await user.type(screen.getByPlaceholderText("15000"), "8000");
    await user.click(screen.getByRole("button", { name: "Cargar gasto" }));

    await waitFor(() => expect(api.crearGasto).toHaveBeenCalledWith(
      expect.objectContaining({ descripcion: "Verduleria", monto: "8000" })
    ));
    expect(await screen.findByText(/Cargado: Supermercado/)).toBeInTheDocument();
  });

  it("Cargar gasto: una respuesta vieja de mesSugerido no pisa la tarjeta elegida más recientemente", async () => {
    // Regresión (auditoría ago-26): elegir Visa y de inmediato Mastercard,
    // con la respuesta de Visa llegando DESPUÉS que la de Mastercard, no
    // puede terminar mostrando el mes sugerido de Visa.
    api.authStatus.mockResolvedValue({ enabled: false });
    api.paraHoy.mockResolvedValue({ total: 0, vencimientos: [], pagos: [], movimientos: [], conexiones: { mp: true, gmail: true }, sincronizaciones_pendientes: [] });
    let resolverVisa;
    const promesaVisa = new Promise((resolve) => { resolverVisa = resolve; });
    api.mesSugerido.mockImplementation((tarjeta) =>
      tarjeta === "VISA" ? promesaVisa : Promise.resolve({ mes: "sep-26" })
    );
    const user = userEvent.setup();

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(await screen.findByText(/^Hoy/));
    await user.click(await screen.findByRole("button", { name: /^Cargar gasto/ }));
    await waitFor(() => expect(api.categorias).toHaveBeenCalled());

    const medioDiv = screen.getByText("Medio de pago").closest("div");
    await user.click(within(medioDiv).getByRole("combobox"));
    await user.click(await screen.findByText("Tarjeta (Visa)"));
    await waitFor(() => expect(api.mesSugerido).toHaveBeenCalledWith("VISA"));

    await user.click(within(medioDiv).getByRole("combobox"));
    await user.click(await screen.findByText("Tarjeta (Mastercard)"));
    await waitFor(() => expect(api.mesSugerido).toHaveBeenCalledWith("MASTER"));
    await screen.findByText(/Sugerido según el cierre: SEP-26/);

    // La respuesta de Visa llega tarde -- no debe pisar lo que ya se
    // muestra (la selección vigente es Mastercard).
    resolverVisa({ mes: "ago-26" });
    await new Promise((r) => setTimeout(r, 0));
    expect(screen.getByText(/Sugerido según el cierre: SEP-26/)).toBeInTheDocument();
    expect(screen.queryByText(/Sugerido según el cierre: AGO-26/)).not.toBeInTheDocument();
  });

  it("Resumen explica el gasto contra el mes anterior sin pedir datos extra", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    api.resumen.mockResolvedValueOnce({
      meses: ["jun-26", "jul-26"], mesnum: { "jun-26": 6, "jul-26": 7 },
      kpis: {
        "jun-26": { ingresos: 1000000, total_mio: 400000, saldo: 600000, saldo_estructural: 700000 },
        "jul-26": { ingresos: 1000000, total_mio: 500000, saldo: 500000, saldo_estructural: 650000 },
      },
      cuotas: [], vencs: [], series: {}, promedios: {},
    });

    renderApp("/resumen");

    expect(await screen.findByText("Saldo del mes")).toBeInTheDocument();
    expect(screen.getByText(/25% más que el mes anterior/)).toBeInTheDocument();
    expect(screen.getByText("Gasto/ingr.").nextSibling).toHaveTextContent("50%");
    expect(api.resumen).toHaveBeenCalledTimes(1);
  });

  it("el aviso de datos desactualizados se anuncia como estado accesible", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    api.resumen.mockResolvedValueOnce({
      meses: ["jul-26"], mesnum: { "jul-26": 7 },
      kpis: { "jul-26": { saldo: 500000, saldo_estructural: 650000 } },
      cuotas: [], vencs: [], series: {}, promedios: {},
    });
    esRespuestaStale.mockReturnValueOnce(true);

    renderApp("/resumen");

    const mensaje = await screen.findByText(/Mostrando el último dato disponible/);
    const aviso = mensaje.closest('[role="status"]');
    expect(aviso).toHaveAttribute("aria-live", "polite");
    expect(within(aviso).getByRole("button", { name: /Reintentar/ })).toBeInTheDocument();
  });

  it("Ningún KPI negativo (Saldo, Saldo sin cuotas) muestra el signo '-'", async () => {
    // Pedido real de Martin (jul-30, corregido en el acto -- "Saldo tampoco
    // signo -!!!! Ningun signo -"): el fondo rojo ya dice "esto es
    // negativo", el signo "-" repetido en cada tarjeta es ruido visual.
    // TODOS los KPIs (incluido "Saldo") se muestran en valor absoluto,
    // mismo tratamiento que "Total mío TC" ya tenía.
    api.authStatus.mockResolvedValue({ enabled: true });
    api.me.mockResolvedValue({ email: "dani@example.com", nombre: "Dani", tiene_familia: false, mis_conceptos: ["Visa", "Amex"] });
    api.resumen.mockResolvedValueOnce({
      meses: ["jul-26"], mesnum: { "jul-26": 7 },
      kpis: { "jul-26": { saldo: -673398, saldo_estructural: -406289 } },
      cuotas: [], vencs: [], series: {}, promedios: {},
    });

    renderApp();

    await screen.findByText("Resumen mensual");

    // "Saldo" -- getAllByText porque "Saldo" también aparece como header de
    // una tabla en otro lado de la misma vista.
    const saldoCard = screen.getByText("Saldo del mes").closest('[data-slot="card"]');
    expect(within(saldoCard).queryByText(/-\s*\$/)).not.toBeInTheDocument();
    expect(within(saldoCard).getByText(/\$\s*673\.398/)).toBeInTheDocument();

    const sinCuotasCard = (await screen.findByText("Sin cuotas")).closest('[data-slot="card"]');
    expect(within(sinCuotasCard).queryByText(/-\s*\$/)).not.toBeInTheDocument();
    expect(within(sinCuotasCard).getByText(/\$\s*406\.289/)).toBeInTheDocument();
  });

  it("sin familia, Resumen prioriza saldo y no vuelve a mostrar la vieja grilla de KPIs", async () => {
    api.authStatus.mockResolvedValue({ enabled: true });
    api.me.mockResolvedValue({ email: "dani@example.com", nombre: "Dani", tiene_familia: false, mis_conceptos: ["Visa", "Amex"] });

    renderApp();

    expect(await screen.findByText("Saldo del mes")).toBeInTheDocument();
    expect(screen.queryByText("Total mío TC")).not.toBeInTheDocument();
  });

  it("resumen parcial (ej. Dani, sin receta de RESUMEN configurada) no muestra saldo/gastaste inventados", async () => {
    // Bug real, 3-sep-26: services/resumen_db.py devuelve un resumen PARCIAL
    // para cualquier usuario que no sea Martin (ni saldo/total_mio/ingresos
    // vienen en la respuesta) -- mostrar la card completa igual hubiera
    // renderizado "Gastaste $0, Ingresaste $0" como si fuera el dato real.
    api.authStatus.mockResolvedValue({ enabled: true });
    api.me.mockResolvedValue({ email: "dani@example.com", nombre: "Dani", tiene_familia: false, mis_conceptos: ["Visa", "Amex"] });
    api.resumen.mockResolvedValueOnce({
      meses: ["sep-26"], mesnum: { "sep-26": 9 },
      kpis: { "sep-26": {
        resumen_parcial: true,
        tarjetas_pagos: { Visa: 758653, Amex: 327949 },
        sueldo: 500000,
      } },
      cuotas: [], vencs: [], series: {}, promedios: {},
    });

    renderApp();

    expect(await screen.findByText(/todavía no armamos tu resumen mensual completo/i)).toBeInTheDocument();
    expect(screen.getByText(/\$\s*758\.653/)).toBeInTheDocument();
    expect(screen.getByText(/\$\s*327\.949/)).toBeInTheDocument();
    expect(screen.getByText(/\$\s*500\.000/)).toBeInTheDocument();
    expect(screen.queryByText("Saldo del mes")).not.toBeInTheDocument();
  });

  // Resumen como portada mensual (ago-12, propuesta de Codex): selector de
  // mes propio. Antes, Resumen solo mostraba el mesElegido como texto -- el
  // usuario podía elegir un mes viejo en Cuotas/Categorías, volver a Resumen
  // y ver esos KPI sin ningún control visible para cambiarlos.
  describe("Resumen: selector de mes propio", () => {
    const MESES_3 = { meses: ["jun-26", "jul-26", "ago-26"], mesnum: { "jun-26": 6, "jul-26": 7, "ago-26": 8 } };

    it("arranca en el último mes disponible al entrar directo, mostrado en su propio selector", async () => {
      api.authStatus.mockResolvedValue({ enabled: false });
      api.resumen.mockResolvedValueOnce({
        ...MESES_3,
        kpis: { "jun-26": { saldo: 100000 }, "jul-26": { saldo: 200000 }, "ago-26": { saldo: 300000 } },
        cuotas: [], vencs: [], series: {}, promedios: {},
      });

      renderApp("/resumen");

      expect(await screen.findByText("Saldo del mes")).toBeInTheDocument();
      expect(screen.getByRole("combobox")).toHaveTextContent("ago-26");
      const saldoCard = screen.getByText("Saldo del mes").closest('[data-slot="card"]');
      expect(within(saldoCard).getByText(/\$\s*300\.000/)).toBeInTheDocument();
    });

    it("cambiar el mes desde el selector de Resumen actualiza los KPI mostrados, sin pedir datos de nuevo", async () => {
      api.authStatus.mockResolvedValue({ enabled: false });
      api.resumen.mockResolvedValueOnce({
        ...MESES_3,
        kpis: { "jun-26": { saldo: 100000 }, "jul-26": { saldo: 200000 }, "ago-26": { saldo: 300000 } },
        cuotas: [], vencs: [], series: {}, promedios: {},
      });
      const user = userEvent.setup();

      renderApp("/resumen");
      await screen.findByText("Saldo del mes");

      await user.click(screen.getByRole("combobox"));
      await user.click(await screen.findByText("jun-26"));

      const saldoCard = screen.getByText("Saldo del mes").closest('[data-slot="card"]');
      expect(within(saldoCard).getByText(/\$\s*100\.000/)).toBeInTheDocument();
      expect(api.resumen).toHaveBeenCalledTimes(1); // los meses ya vienen en la respuesta -- sin refetch
    });

    it("elegir otro mes en Cuotas y volver a Resumen muestra esa misma selección (mismo estado, no uno propio)", async () => {
      api.authStatus.mockResolvedValue({ enabled: false });
      api.resumen.mockResolvedValue({
        ...MESES_3,
        kpis: { "jun-26": { saldo: 100000 }, "jul-26": { saldo: 200000 }, "ago-26": { saldo: 300000 } },
        cuotas: [], vencs: [], series: {}, promedios: {},
      });
      // Cuotas pega a su propio endpoint (api.cuotas), no a api.resumen --
      // necesita su propia mock con los mismos meses para que "jun-26"
      // exista como opción en SU MesSelector.
      api.cuotas.mockResolvedValueOnce({
        ...MESES_3,
        kpis: { "jun-26": {}, "jul-26": {}, "ago-26": {} },
        cuotas: [], vencs: [], series: {}, promedios: {},
      });
      const user = userEvent.setup();

      renderApp("/resumen");
      await screen.findByText("Saldo del mes");
      await user.click(screen.getByText("Cuotas")); // acceso "Profundizar" -> navigate("/cuotas")
      await screen.findByText("Compromisos en cuotas");

      await user.click(screen.getByRole("combobox")); // MesSelector "Desde:" de Cuotas
      await user.click(await screen.findByText("jun-26"));

      await user.click(screen.getByRole("button", { name: "Resumen" })); // FinanzasPillNav (oculto en Resumen mismo)
      await screen.findByText("Saldo del mes");

      expect(screen.getByRole("combobox")).toHaveTextContent("jun-26");
      const saldoCard = screen.getByText("Saldo del mes").closest('[data-slot="card"]');
      expect(within(saldoCard).getByText(/\$\s*100\.000/)).toBeInTheDocument();
    });

    it("entrar a Resumen no agrega una llamada al endpoint de adicionales (/api/adicionales)", async () => {
      api.authStatus.mockResolvedValue({ enabled: false });

      renderApp("/resumen");
      await screen.findByText("Resumen mensual");

      expect(api.adicionales).not.toHaveBeenCalled();
    });
  });

  it("entrar directo a /cuotas (link compartido o refresh) muestra esa pantalla sin pasar por Hoy", async () => {
    // Motivo real de esta feature (jul-29): antes de tener rutas, cualquier
    // navegación era un useState local -- entrar directo a una URL siempre
    // caía en la pantalla default. Con react-router, /cuotas tiene que renderizar
    // DashboardTab con el segmento "Cuotas" ya seleccionado desde el arranque.
    api.authStatus.mockResolvedValue({ enabled: false });

    renderApp("/cuotas");

    expect(await screen.findByText("Compromisos en cuotas")).toBeInTheDocument();
    expect(screen.queryByText("Resumen mensual")).not.toBeInTheDocument();
    expect(api.cuotas).toHaveBeenCalledTimes(1);
    expect(api.resumen).not.toHaveBeenCalled();
  });

  // Categorías como diagnóstico mensual (ago-12, propuesta de Codex): antes
  // era un ranking correcto pero descriptivo -- ahora responde más rápido
  // "cómo cambió el gasto", "qué lo explica", "qué está fuera de lo
  // habitual" y "cuánto pesa cada categoría", derivando todo de data.series/
  // data.promedios sin requests nuevos.
  describe("Categorías: diagnóstico mensual", () => {
    it("Este mes: muestra total, cantidad de categorías con gasto y principal destino", async () => {
      api.authStatus.mockResolvedValue({ enabled: false });
      api.dashboardCategorias.mockResolvedValueOnce({
        meses: ["jul-26"], mesnum: { "jul-26": 24318 }, kpis: { "jul-26": {} },
        cuotas: [], vencs: [], series: { Supermercado: [60000], Salidas: [40000] },
        promedios: { Supermercado: 30000, Salidas: 40000 },
      });

      renderApp("/categorias");

      expect(await screen.findByText("Dónde se fue la plata")).toBeInTheDocument();
      expect(screen.getByText(/\$\s*100\.000/)).toBeInTheDocument();
      expect(screen.getByText("2 categorías con gasto.", { exact: false })).toBeInTheDocument();
      expect(screen.getByText("Principal destino")).toBeInTheDocument();
      const principal = screen.getByText("Principal destino").closest('[data-slot="card"]');
      expect(within(principal).getByText("Supermercado")).toBeInTheDocument();
      expect(within(principal).getByText(/60% del total/)).toBeInTheDocument();
      // Primer (y único) mes disponible -- sin comparación contra "mes anterior".
      expect(screen.queryByText(/más que|menos que|Sin cambios frente a/)).not.toBeInTheDocument();
    });

    it("Este mes: muestra cuánto MÁS se gastó que el mes anterior, en rojo", async () => {
      api.authStatus.mockResolvedValue({ enabled: false });
      api.dashboardCategorias.mockResolvedValueOnce({
        meses: ["jun-26", "jul-26"], mesnum: { "jun-26": 24317, "jul-26": 24318 }, kpis: {},
        cuotas: [], vencs: [], series: { Supermercado: [30000, 50000], Salidas: [20000, 30000] },
        promedios: {},
      });

      renderApp("/categorias");

      const texto = await screen.findByText(/\$\s*30\.000 más que jun-26/);
      expect(texto).toBeInTheDocument();
      expect(texto).toHaveClass("text-destructive");
    });

    it("Este mes: muestra cuánto MENOS se gastó que el mes anterior, en verde", async () => {
      api.authStatus.mockResolvedValue({ enabled: false });
      api.dashboardCategorias.mockResolvedValueOnce({
        meses: ["jun-26", "jul-26"], mesnum: { "jun-26": 24317, "jul-26": 24318 }, kpis: {},
        cuotas: [], vencs: [], series: { Supermercado: [80000, 50000] },
        promedios: {},
      });

      renderApp("/categorias");

      const texto = await screen.findByText(/\$\s*30\.000 menos que jun-26/);
      expect(texto).toBeInTheDocument();
      expect(texto).toHaveClass("text-success");
    });

    it("Este mes: un mes anterior en cero no produce Infinity/NaN, solo la diferencia en pesos", async () => {
      api.authStatus.mockResolvedValue({ enabled: false });
      api.dashboardCategorias.mockResolvedValueOnce({
        meses: ["jun-26", "jul-26"], mesnum: { "jun-26": 24317, "jul-26": 24318 }, kpis: {},
        cuotas: [], vencs: [], series: { Supermercado: [0, 50000] },
        promedios: {},
      });

      renderApp("/categorias");

      expect(await screen.findByText(/\$\s*50\.000 más que jun-26/)).toBeInTheDocument();
      expect(screen.queryByText(/Infinity|NaN/)).not.toBeInTheDocument();
    });

    it("Para mirar: muestra gasto actual, exceso en pesos y porcentaje; sin promedio no inventa un %", async () => {
      api.authStatus.mockResolvedValue({ enabled: false });
      api.dashboardCategorias.mockResolvedValueOnce({
        meses: ["jul-26"], mesnum: { "jul-26": 24318 }, kpis: { "jul-26": {} },
        cuotas: [], vencs: [], series: { Supermercado: [140000], NuevaCategoria: [20000] },
        promedios: { Supermercado: 100000 }, // NuevaCategoria sin promedio -- p<=0, siempre "fuera de rango"
      });

      renderApp("/categorias");
      const paraMirar = (await screen.findByText("Para mirar")).closest('[data-slot="card"]');

      const filaSuper = within(paraMirar).getByText("Supermercado").closest("div").parentElement;
      expect(within(filaSuper).getByText(/\$\s*140\.000/)).toBeInTheDocument(); // gasto actual
      expect(within(filaSuper).getByText(/\$\s*40\.000 sobre su promedio/)).toBeInTheDocument(); // exceso en pesos
      expect(within(filaSuper).getByText(/\+40%/)).toBeInTheDocument(); // % secundario

      const filaNueva = within(paraMirar).getByText("NuevaCategoria").closest("div").parentElement;
      expect(within(filaNueva).getByText("Sin promedio previo")).toBeInTheDocument();
      expect(within(filaNueva).queryByText(/%/)).not.toBeInTheDocument(); // sin porcentaje inventado
    });

    it("Para mirar: solo hasta 3 alertas visibles, el resto se informa como resumen", async () => {
      api.authStatus.mockResolvedValue({ enabled: false });
      api.dashboardCategorias.mockResolvedValueOnce({
        meses: ["jul-26"], mesnum: { "jul-26": 24318 }, kpis: { "jul-26": {} },
        cuotas: [], vencs: [],
        series: { A: [100000], B: [90000], C: [80000], D: [70000], E: [60000] },
        promedios: { A: 1, B: 1, C: 1, D: 1, E: 1 }, // promedio irrisorio -- todas quedan "fuera de rango"
      });

      renderApp("/categorias");

      const paraMirar = (await screen.findByText("Para mirar")).closest('[data-slot="card"]');
      // Las 3 de mayor gasto (A, B, C) se muestran; D y E quedan resumidas.
      expect(within(paraMirar).getByText("A")).toBeInTheDocument();
      expect(within(paraMirar).getByText("B")).toBeInTheDocument();
      expect(within(paraMirar).getByText("C")).toBeInTheDocument();
      expect(within(paraMirar).queryByText("D")).not.toBeInTheDocument();
      expect(within(paraMirar).queryByText("E")).not.toBeInTheDocument();
      expect(within(paraMirar).getByText("Y 2 categorías más fuera de rango.")).toBeInTheDocument();
    });

    it("Ranking: el porcentaje mostrado es la participación real sobre el total, no la barra relativa al máximo", async () => {
      api.authStatus.mockResolvedValue({ enabled: false });
      api.dashboardCategorias.mockResolvedValueOnce({
        meses: ["jul-26"], mesnum: { "jul-26": 24318 }, kpis: { "jul-26": {} },
        cuotas: [], vencs: [], series: { Supermercado: [60000], Salidas: [40000] },
        promedios: {},
      });

      renderApp("/categorias");

      const ranking = (await screen.findByText("Ranking del mes")).closest('[data-slot="card"]');
      // Total = 100.000: Supermercado 60%, Salidas 40% (participación real).
      // La barra de Salidas contra el máximo daría 66% -- ese número NO debe
      // aparecer como texto en la fila.
      expect(within(ranking).getByText("60%")).toBeInTheDocument();
      expect(within(ranking).getByText("40%")).toBeInTheDocument();
      expect(within(ranking).queryByText("66%")).not.toBeInTheDocument();
    });

    it("El detalle completo ('Todas las categorías') sigue plegado por defecto vía CollapsibleCard", async () => {
      api.authStatus.mockResolvedValue({ enabled: false });
      api.dashboardCategorias.mockResolvedValueOnce({
        meses: ["jul-26"], mesnum: { "jul-26": 24318 }, kpis: { "jul-26": {} },
        cuotas: [], vencs: [], series: { Supermercado: [60000] },
        promedios: {},
      });
      const user = userEvent.setup();

      renderApp("/categorias");
      const detalle = (await screen.findByText("Todas las categorías · detalle")).closest('[data-slot="card"]');

      expect(within(detalle).queryByText(/del total/)).not.toBeInTheDocument();
      await user.click(screen.getByText("Todas las categorías · detalle"));
      expect(await within(detalle).findByText(/100% del total/)).toBeInTheDocument();
    });

    it("Comparar: el cambio total es Hasta menos Desde, con mayor suba y mayor baja correctas", async () => {
      api.authStatus.mockResolvedValue({ enabled: false });
      api.dashboardCategorias.mockResolvedValueOnce({
        meses: ["jun-26", "jul-26"], mesnum: { "jun-26": 24317, "jul-26": 24318 }, kpis: {},
        cuotas: [], vencs: [], series: { Supermercado: [30000, 50000], Salidas: [40000, 10000] },
        promedios: { Supermercado: 40000, Salidas: 25000 },
      });
      const user = userEvent.setup();

      renderApp("/categorias");
      await user.click(await screen.findByRole("button", { name: "Comparar" }));

      // Hasta (jul, total 60.000) - Desde (jun, total 70.000) = -10.000.
      const cambio = screen.getByText("Cambio total").closest(".rounded-xl");
      expect(within(cambio).getByText(/\$\s*10\.000/)).toBeInTheDocument();

      const mayorSuba = screen.getByText("Mayor suba").closest('[data-slot="card"]');
      expect(within(mayorSuba).getByText("Supermercado")).toBeInTheDocument();
      expect(within(mayorSuba).getByText(/\+\$\s*20\.000/)).toBeInTheDocument();

      const mayorBaja = screen.getByText("Mayor baja").closest('[data-slot="card"]');
      expect(within(mayorBaja).getByText("Salidas")).toBeInTheDocument();
      expect(within(mayorBaja).getByText(/\$\s*30\.000/)).toBeInTheDocument();
    });

    it("Comparar: ordena por impacto absoluto, muestra las primeras 5 y deja el resto en un CollapsibleCard", async () => {
      api.authStatus.mockResolvedValue({ enabled: false });
      api.dashboardCategorias.mockResolvedValueOnce({
        meses: ["jun-26", "jul-26"], mesnum: { "jun-26": 24317, "jul-26": 24318 }, kpis: {},
        cuotas: [], vencs: [],
        series: {
          CategoriaA: [0, 70000], CategoriaB: [60000, 0], CategoriaC: [10000, 60000],
          CategoriaD: [50000, 10000], CategoriaE: [5000, 35000], CategoriaF: [25000, 5000], CategoriaG: [15000, 25000],
        },
        promedios: {},
      });
      const user = userEvent.setup();

      renderApp("/categorias");
      await user.click(await screen.findByRole("button", { name: "Comparar" }));

      const explico = (await screen.findByText("Qué explicó el cambio")).closest('[data-slot="card"]');
      const texto = explico.textContent;
      // Orden por |diferencia| desc: A(70k) B(60k) C(50k) D(40k) E(30k) > F(20k) G(10k).
      const posA = texto.indexOf("CategoriaA"), posB = texto.indexOf("CategoriaB"), posC = texto.indexOf("CategoriaC");
      const posD = texto.indexOf("CategoriaD"), posE = texto.indexOf("CategoriaE");
      expect(posA).toBeGreaterThan(-1);
      expect(posB).toBeGreaterThan(posA);
      expect(posC).toBeGreaterThan(posB);
      expect(posD).toBeGreaterThan(posC);
      expect(posE).toBeGreaterThan(posD);
      // F y G quedan afuera del bloque principal.
      expect(texto).not.toContain("CategoriaF");
      expect(texto).not.toContain("CategoriaG");

      const resto = screen.getByText("Resto de las categorías").closest('[data-slot="card"]');
      expect(within(resto).getByText("2")).toBeInTheDocument();
      await user.click(screen.getByText("Resto de las categorías"));
      expect(await screen.findByText("CategoriaF")).toBeInTheDocument();
      expect(screen.getByText("CategoriaG")).toBeInTheDocument();
    });

    it("Comparar: no oculta ninguna categoría si hay 5 o menos", async () => {
      api.authStatus.mockResolvedValue({ enabled: false });
      api.dashboardCategorias.mockResolvedValueOnce({
        meses: ["jun-26", "jul-26"], mesnum: { "jun-26": 24317, "jul-26": 24318 }, kpis: {},
        cuotas: [], vencs: [], series: { Supermercado: [30000, 50000], Salidas: [40000, 10000] },
        promedios: {},
      });
      const user = userEvent.setup();

      renderApp("/categorias");
      await user.click(await screen.findByRole("button", { name: "Comparar" }));
      const explico = (await screen.findByText("Qué explicó el cambio")).closest('[data-slot="card"]');

      expect(within(explico).getByText("Supermercado")).toBeInTheDocument();
      expect(within(explico).getByText("Salidas")).toBeInTheDocument();
      expect(screen.queryByText("Resto de las categorías")).not.toBeInTheDocument();
    });

    it("Comparar: una categoría que pasa de $0 a un monto se marca como nueva; la que pasa a $0 indica que dejó de tener gasto", async () => {
      api.authStatus.mockResolvedValue({ enabled: false });
      api.dashboardCategorias.mockResolvedValueOnce({
        meses: ["jun-26", "jul-26"], mesnum: { "jun-26": 24317, "jul-26": 24318 }, kpis: {},
        cuotas: [], vencs: [], series: { Nueva: [0, 40000], Discontinuada: [30000, 0] },
        promedios: {},
      });
      const user = userEvent.setup();

      renderApp("/categorias");
      await user.click(await screen.findByRole("button", { name: "Comparar" }));
      const explico = (await screen.findByText("Qué explicó el cambio")).closest('[data-slot="card"]');

      const filaNueva = within(explico).getByText("Nueva").closest(".grid");
      expect(within(filaNueva).getByText(/categoría nueva/)).toBeInTheDocument();
      expect(within(filaNueva).getByText(/\+\$\s*40\.000/)).toBeInTheDocument();

      const filaDiscontinuada = within(explico).getByText("Discontinuada").closest(".grid");
      expect(within(filaDiscontinuada).getByText(/dejó de tener gasto/)).toBeInTheDocument();
      // $30.000 aparece dos veces en la fila (v1→v2 Y la diferencia, que
      // coinciden en valor porque v2 es 0) -- alcanza con que esté presente.
      expect(within(filaDiscontinuada).getAllByText(/\$\s*30\.000/).length).toBeGreaterThan(0);
    });

    it("Comparar: elegir el mismo mes en Desde y Hasta no rompe la pantalla -- los cambios quedan en cero", async () => {
      api.authStatus.mockResolvedValue({ enabled: false });
      api.dashboardCategorias.mockResolvedValueOnce({
        meses: ["jun-26", "jul-26"], mesnum: { "jun-26": 24317, "jul-26": 24318 }, kpis: {},
        cuotas: [], vencs: [], series: { Supermercado: [30000, 50000] },
        promedios: {},
      });
      const user = userEvent.setup();

      renderApp("/categorias");
      await user.click(await screen.findByRole("button", { name: "Comparar" }));
      await screen.findByText("Qué explicó el cambio");

      // "Desde" arranca en jun-26 -- lo cambiamos a jul-26, igual que "Hasta".
      // "Hasta" ya muestra "jul-26" como su valor actual, así que se elige
      // la OPCIÓN del desplegable (role="option") en vez de buscar el texto
      // suelto, que sería ambiguo con el valor ya visible del otro selector.
      await user.click(screen.getAllByRole("combobox")[0]);
      await user.click(screen.getByRole("option", { name: "jul-26" }));

      const cambio = screen.getByText("Cambio total").closest(".rounded-xl");
      expect(within(cambio).getByText(/\$\s*0(?!\S)/)).toBeInTheDocument();
      expect(screen.queryByText("Mayor suba")).not.toBeInTheDocument();
      expect(screen.queryByText("Mayor baja")).not.toBeInTheDocument();
    });

    it("Comparar: con el total general sin cambio pero composición distinta, siguen apareciendo las subas y bajas por categoría", async () => {
      api.authStatus.mockResolvedValue({ enabled: false });
      api.dashboardCategorias.mockResolvedValueOnce({
        meses: ["jun-26", "jul-26"], mesnum: { "jun-26": 24317, "jul-26": 24318 }, kpis: {},
        cuotas: [], vencs: [], series: { Subio: [30000, 50000], Bajo: [50000, 30000] },
        promedios: {},
      });
      const user = userEvent.setup();

      renderApp("/categorias");
      await user.click(await screen.findByRole("button", { name: "Comparar" }));

      const cambio = screen.getByText("Cambio total").closest(".rounded-xl");
      expect(within(cambio).getByText(/\$\s*0(?!\S)/)).toBeInTheDocument(); // 80.000 - 80.000 = 0

      const explico = (await screen.findByText("Qué explicó el cambio")).closest('[data-slot="card"]');
      const filaSubio = within(explico).getByText("Subio").closest(".grid");
      expect(within(filaSubio).getByText(/\+\$\s*20\.000/)).toBeInTheDocument();
      const filaBajo = within(explico).getByText("Bajo").closest(".grid");
      expect(within(filaBajo).getByText(/\$\s*20\.000/)).toBeInTheDocument();
    });

    it("Comparar: cambiar los selectores de mes no dispara un nuevo request al backend", async () => {
      api.authStatus.mockResolvedValue({ enabled: false });
      api.dashboardCategorias.mockResolvedValueOnce({
        meses: ["jun-26", "jul-26", "ago-26"], mesnum: { "jun-26": 6, "jul-26": 7, "ago-26": 8 }, kpis: {},
        cuotas: [], vencs: [], series: { Supermercado: [10000, 20000, 30000] },
        promedios: {},
      });
      const user = userEvent.setup();

      renderApp("/categorias");
      await user.click(await screen.findByRole("button", { name: "Comparar" }));
      await screen.findByText("Qué explicó el cambio");

      await user.click(screen.getAllByRole("combobox")[0]);
      await user.click(await screen.findByText("jun-26"));

      expect(api.dashboardCategorias).toHaveBeenCalledTimes(1);
    });

    it("Estado vacío: el mes sin gastos sigue mostrando el mensaje claro, sin Infinity/NaN", async () => {
      api.authStatus.mockResolvedValue({ enabled: false });
      api.dashboardCategorias.mockResolvedValueOnce({
        meses: ["jul-26"], mesnum: { "jul-26": 24318 }, kpis: { "jul-26": {} },
        cuotas: [], vencs: [], series: {}, promedios: {},
      });

      renderApp("/categorias");

      expect(await screen.findByText("Sin datos de categorías")).toBeInTheDocument();
      expect(screen.getByText(/No hay gastos cargados en jul-26/)).toBeInTheDocument();
      expect(screen.queryByText(/Infinity|NaN/)).not.toBeInTheDocument();
    });

    it("el mes elegido en Categorías se comparte con Cuotas (mismo mesSel, no uno propio)", async () => {
      api.authStatus.mockResolvedValue({ enabled: false });
      api.dashboardCategorias.mockResolvedValueOnce({
        meses: ["jun-26", "jul-26", "ago-26"], mesnum: { "jun-26": 6, "jul-26": 7, "ago-26": 8 }, kpis: {},
        cuotas: [], vencs: [], series: { Supermercado: [10000, 20000, 30000] },
        promedios: {},
      });
      api.cuotas.mockResolvedValueOnce({
        meses: ["jun-26", "jul-26", "ago-26"], mesnum: { "jun-26": 6, "jul-26": 7, "ago-26": 8 },
        kpis: { "jun-26": {}, "jul-26": {}, "ago-26": {} },
        cuotas: [], vencs: [], series: {}, promedios: {},
      });
      const user = userEvent.setup();

      renderApp("/categorias");
      await screen.findByText("Dónde se fue la plata");

      await user.click(screen.getByRole("combobox")); // MesSelector de "Este mes"
      await user.click(await screen.findByText("jun-26"));

      await user.click(screen.getByRole("button", { name: "Cuotas" })); // FinanzasPillNav
      await screen.findByText("Compromisos en cuotas");

      expect(screen.getByRole("combobox")).toHaveTextContent("jun-26");
    });

    it("entrar directo a /categorias solo llama a api.dashboardCategorias, sin pedir /api/resumen", async () => {
      api.authStatus.mockResolvedValue({ enabled: false });

      renderApp("/categorias");

      expect(await screen.findByText("Dónde se fue la plata")).toBeInTheDocument();
      expect(api.dashboardCategorias).toHaveBeenCalledTimes(1);
      expect(api.resumen).not.toHaveBeenCalled();
    });

    it("desde Categorías, la navegación a Resumen, Cuotas, Proyección y Pagos sigue funcionando", async () => {
      api.authStatus.mockResolvedValue({ enabled: false });
      const user = userEvent.setup();

      renderApp("/categorias");
      await screen.findByText("Dónde se fue la plata");

      await user.click(screen.getByRole("button", { name: "Resumen" }));
      expect(await screen.findByText("Resumen mensual")).toBeInTheDocument();

      await user.click(screen.getByRole("button", { name: /^Cuotas/ }));
      expect(await screen.findByText("Compromisos en cuotas")).toBeInTheDocument();

      await user.click(screen.getByRole("button", { name: "Proyec." }));
      expect(await screen.findByText("Saldo proyectado")).toBeInTheDocument();

      // Pagos ya no vive en el pill-nav de Finanzas (ago-26): es un link de
      // la tab bar principal ahora.
      await user.click(screen.getByRole("link", { name: /^Pagos/ }));
      expect(await screen.findByText("Tarjeta compartida")).toBeInTheDocument();
    });
  });

  it("Proyección: la fila de cada mes muestra el saldo con el color correcto (ago-11)", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    api.proyeccion.mockResolvedValue({
      meses: ["ago-26", "sept-26"],
      datos: {
        "ago-26": { ingresos: 3768000, fijos: 913240, variable: 2615749, cuotas: 979789, total_egresos: 3528989, saldo: 239011 },
        "sept-26": { ingresos: 3222800, fijos: 890013, variable: 2448171, cuotas: 761847, total_egresos: 3338184, saldo: -115384 },
      },
    });

    renderApp("/proyeccion");

    // "ago-26"/"sept-26" también aparecen en la tabla de abajo (misma
    // pantalla) -- se escopea a la card de "Saldo proyectado" para no chocar.
    const saldoCard = (await screen.findByText("Saldo proyectado")).closest('[data-slot="card"]');

    const filaAgo = within(saldoCard).getByText("ago-26").closest(".grid");
    expect(within(filaAgo).getByText(/\$\s*239\.011/)).toHaveClass("text-success");

    const filaSept = within(saldoCard).getByText("sept-26").closest(".grid");
    expect(within(filaSept).getByText(/-\s*\$\s*115\.384/)).toHaveClass("text-destructive");
  });

  it("Proyección: un resumen incompleto muestra el motivo real (sin error genérico ni Reintentar) y un link a Mis Pagos", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    const error = new Error("PROYECCIÓN no está disponible: configurá al menos un ingreso y un gasto fijo.");
    error.status = 409;
    api.proyeccion.mockRejectedValueOnce(error);

    renderApp("/proyeccion");

    expect(await screen.findByText(/configurá al menos un ingreso y un gasto fijo/)).toBeInTheDocument();
    expect(screen.queryByText(/^Error:/)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Reintentar" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Ir a Mis Pagos" })).toBeInTheDocument();
  });

  it("Hoy es la pantalla inicial y muestra el contador de pendientes en la tab bar", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    // Reorg ago-26: Conexiones se mudó a Ajustes -- ya no cuenta como
    // accionable de "Hoy" (ver recalcularAccionables en paraHoyTotal.js),
    // así que mp:false acá no debe sumar al contador.
    api.paraHoy.mockResolvedValue({ total: 1, vencimientos: [{ tipo: "vencimiento", tarjeta: "Visa", fecha: "2026-08-03", dias: 1, monto: 1000, descripcion: "" }], pagos: [], movimientos: [], conexiones: { mp: false, gmail: true }, sincronizaciones_pendientes: [] });
    renderApp("/");
    expect(await screen.findByText("1 pendiente para resolver")).toBeInTheDocument();
    // Reorg ago-11: el contador vive en la tab "Hoy" de la barra inferior,
    // no en un pill interno (esa nav desapareció junto con SegmentosInicioNav).
    expect(screen.getByText("Hoy · 1")).toBeInTheDocument();
    expect(screen.getByText(/Visa · vence mañana/)).toBeInTheDocument();
  });

  it("Pagos muestra cuánto corresponde a cada adicional este mes", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    api.adicionales.mockResolvedValue({
      mes: "jul-26",
      adicionales: { "Papá": { Visa: 20000 }, "Tomas": { MC: 15000 } },
    });
    const user = userEvent.setup();

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(screen.getByText("Pagos"));

    expect(await screen.findByText("Tarjeta compartida")).toBeInTheDocument();
    expect(await screen.findByText("Papá")).toBeInTheDocument();
    expect(screen.getByText("Tomas")).toBeInTheDocument();
  });

  it("Pagos sin ningún adicional tageado muestra el estado saldado", async () => {
    // ago-26: {} vacío del todo significa "sin nadie tageado todavía" (ni
    // siquiera con $0) -- ver test de arriba para el caso "conocidos pero
    // sin gastar este mes".
    api.authStatus.mockResolvedValue({ enabled: false });
    api.adicionales.mockResolvedValue({ mes: "jul-26", adicionales: {} });

    renderApp("/pagos");

    expect(await screen.findByText(/Sin adicionales tageados todavía/)).toBeInTheDocument();
  });

  it("Pagos con adicional conocido pero sin gastos este mes lo muestra en $0", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    api.adicionales.mockResolvedValue({ mes: "jul-26", adicionales: { Papá: {} } });

    renderApp("/pagos");

    expect(await screen.findByText("Papá")).toBeInTheDocument();
    // En su propia fila: "$ 0" también aparece en "Vencido" (rediseño D, 12-dic-26).
    expect(screen.getByText("Papá").closest(".rounded-xl")).toHaveTextContent(/\$\s0/);
  });

  it("Pagos sin familia (perfil de Dani) muestra lo mismo que para Martín -- Mis pagos y Tarjeta compartida", async () => {
    // 9-sep-26, pedido de Martin: antes Pagos bifurcaba por tiene_familia --
    // Dani veía una pantalla totalmente distinta (solo el ledger de Gastos
    // Compartidos, EstadoCard/RegistrarPagoCard). Ahora todo perfil ve el
    // mismo contenido (Mis Pagos + Tarjeta compartida); Gastos Compartidos
    // vive aparte en /compartido.
    api.authStatus.mockResolvedValue({ enabled: true });
    api.me.mockResolvedValue({ email: "dani@example.com", nombre: "Dani", tiene_familia: false, mis_conceptos: ["Visa", "Amex"] });
    api.misPagos.mockResolvedValue({
      mes: "jul-26",
      conceptos: { visa: { corresponde: 50000, pagado: 0, cubierto: false, pagos: [] } },
      corresponde_total: 50000, pagado_total: 0, pct: 0,
    });
    api.adicionales.mockResolvedValue({ mes: "jul-26", adicionales: {} });
    const user = userEvent.setup();

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(screen.getByText("Pagos"));

    expect(await screen.findByRole("region", { name: "Mis pagos" })).toBeInTheDocument();
    expect((await screen.findByText("Falta")).nextSibling).toHaveTextContent(/\$\s*50\.000/);
    expect(await screen.findByText("Tarjeta compartida")).toBeInTheDocument();
    expect(screen.getByText(/Sin adicionales tageados todavía/)).toBeInTheDocument();
    expect(screen.queryByText("Compartido")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Registrar pago" })).not.toBeInTheDocument();
  });

  // Reorg ago-26 (auditoría de Gemini): las 3 pruebas de "ofrece
  // reconectar" que vivían acá se movieron al describe de Ajustes más
  // abajo -- Conexiones ya no se muestra en Hoy, ver ConexionesCard en
  // personal/Ajustes.jsx.
  it("Hoy: con Gmail conectado (aunque MP no), muestra la lista de pendientes", async () => {
    // Cada conexión es independiente -- la lista de pendientes no depende
    // de si están conectadas o no.
    api.authStatus.mockResolvedValue({ enabled: false });
    api.paraHoy.mockResolvedValue({
      total: 1, vencimientos: [], pagos: [],
      movimientos: [{ fuente: "BNA", id: "1", tipo: "gasto", detalle: "Cabify (Transportes)", monto: "4500" }],
      conexiones: { mp: false, gmail: true }, sincronizaciones_pendientes: [],
    });
    const user = userEvent.setup();

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(await screen.findByText(/^Hoy/));

    expect(await screen.findByText("Cabify (Transportes)")).toBeInTheDocument();
  });

  it("Hoy: con Mercado Pago conectado, permite aceptar un movimiento pendiente", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    api.paraHoy.mockResolvedValue({
      total: 1, vencimientos: [], pagos: [],
      movimientos: [{ fuente: "MP", id: "1", tipo: "gasto", detalle: "Kiosco", monto: "5000", categoria_sugerida: "Supermercado" }],
      conexiones: { mp: true, gmail: true }, sincronizaciones_pendientes: [],
    });
    api.aceptarMovimiento.mockResolvedValue({ fila: 10, descripcion: "Kiosco", categoria: "Supermercado", monto: 5000 });
    const user = userEvent.setup();

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(await screen.findByText(/^Hoy/));

    expect(await screen.findByText("Kiosco")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Cargar Kiosco" }));

    await waitFor(() => expect(api.aceptarMovimiento).toHaveBeenCalledWith(
      "1", expect.objectContaining({ categoria: "Supermercado", mes: expect.any(String) })
    ));
  });

  it("Hoy: ignorar un movimiento deja Deshacer en la fila (11-dic-26)", async () => {
    // Ignorar no queda en el historial de /deshacer -- un toque accidental
    // perdía el movimiento. Desde el 11-dic-26 se ignora de una y la fila
    // ofrece Deshacer (reabre el movimiento) en vez de pedir confirmación.
    api.authStatus.mockResolvedValue({ enabled: false });
    api.paraHoy.mockResolvedValue({
      total: 1, vencimientos: [], pagos: [],
      movimientos: [{ fuente: "MP", id: "1", tipo: "gasto", detalle: "Kiosco", monto: "5000" }],
      conexiones: { mp: true, gmail: true }, sincronizaciones_pendientes: [],
    });
    api.rechazarMovimiento.mockResolvedValue({ ok: true });
    const user = userEvent.setup();

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(await screen.findByText(/^Hoy/));
    await screen.findByText("Kiosco");

    await user.click(screen.getByRole("button", { name: "Ignorar Kiosco" }));

    await waitFor(() => expect(api.rechazarMovimiento).toHaveBeenCalledWith("1"));
    expect(await screen.findByRole("button", { name: /Deshacer/ })).toBeInTheDocument();
  });

  it("Hoy: permite categorizar con una categoría nueva (\"+ Otra categoría\")", async () => {
    // Fase D (jul-30): así una persona sin las categorías de Martin (ej.
    // Dani) va armando las suyas propias directo desde acá.
    api.authStatus.mockResolvedValue({ enabled: false });
    api.paraHoy.mockResolvedValue({
      total: 1, vencimientos: [], pagos: [],
      movimientos: [{ fuente: "MP", id: "1", tipo: "gasto", detalle: "Veterinaria", monto: "8000" }],
      conexiones: { mp: true, gmail: true }, sincronizaciones_pendientes: [],
    });
    api.aceptarMovimiento.mockResolvedValue({ fila: 11, descripcion: "Veterinaria", categoria: "Mascotas", monto: 8000 });
    const user = userEvent.setup();

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(await screen.findByText(/^Hoy/));
    await screen.findByText("Veterinaria");

    await user.click(screen.getByRole("button", { name: "Revisar Veterinaria" }));
    const panel = screen.getByRole("dialog");
    await user.click(within(panel).getByRole("button", { name: /Otra/ }));
    await user.type(within(panel).getByPlaceholderText("Nombre de la categoría nueva"), "Mascotas");
    await user.click(within(panel).getByRole("button", { name: /^Cargar \$/ }));

    await waitFor(() => expect(api.aceptarMovimiento).toHaveBeenCalledWith(
      "1", expect.objectContaining({ categoria: "Mascotas" })
    ));
  });

  it("Hoy: aceptar con compartido manda compartido_con al backend", async () => {
    // Fase 5 del ledger (jul-31): el selector de compartido en la fila
    // crea la entrada del LEDGER_COMPARTIDO del lado del backend.
    api.authStatus.mockResolvedValue({ enabled: false });
    api.paraHoy.mockResolvedValue({
      total: 1, vencimientos: [], pagos: [],
      movimientos: [{ fuente: "MP", id: "1", tipo: "gasto", detalle: "Cena", monto: "10000", categoria_sugerida: "Supermercado" }],
      conexiones: { mp: true, gmail: true }, sincronizaciones_pendientes: [],
    });
    api.aceptarMovimiento.mockResolvedValue({ fila: 12, descripcion: "Cena", categoria: "Supermercado", monto: 10000 });
    const user = userEvent.setup();

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(await screen.findByText(/^Hoy/));
    await screen.findByText("Cena");

    const compartir = screen.getByRole("button", { name: "Compartir Cena" });
    await waitFor(() => expect(compartir).not.toBeDisabled());
    await user.click(compartir);
    await user.click(await screen.findByRole("button", { name: /Con Daniela/ }));
    await user.click(screen.getByRole("button", { name: "Cargar Cena" }));

    // ago-10: default 50% sigue andando sin tocar nada, pero ahora es
    // editable (compartido_tipo/compartido_valor) en vez de fijo en el
    // backend -- ver test "permite elegir % o $ personalizado" más abajo.
    await waitFor(() => expect(api.aceptarMovimiento).toHaveBeenCalledWith(
      "1", expect.objectContaining({ compartido_con: "u-dani", compartido_tipo: "%", compartido_valor: 50 })
    ));
  });

  it("Hoy: compartir permite elegir % o $ personalizado (no fijo 50%)", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    api.paraHoy.mockResolvedValue({
      total: 1, vencimientos: [], pagos: [],
      movimientos: [{ fuente: "MP", id: "1", tipo: "gasto", detalle: "Cena", monto: "10000", categoria_sugerida: "Supermercado" }],
      conexiones: { mp: true, gmail: true }, sincronizaciones_pendientes: [],
    });
    api.aceptarMovimiento.mockResolvedValue({ fila: 12, descripcion: "Cena", categoria: "Supermercado", monto: 10000 });
    const user = userEvent.setup();

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(await screen.findByText(/^Hoy/));
    await screen.findByText("Cena");

    await user.click(screen.getByRole("button", { name: "Cena" }));
    const panel = screen.getByRole("dialog");
    await user.click(await within(panel).findByRole("button", { name: "Con Daniela" }));
    await user.click(within(panel).getByRole("button", { name: "Porcentaje" }));
    const porcentajeInputs = within(panel).getAllByPlaceholderText("%");
    await user.type(porcentajeInputs[0], "70");
    await user.type(porcentajeInputs[1], "30");
    await user.click(within(panel).getByRole("button", { name: /^Cargar \$/ }));

    await waitFor(() => expect(api.aceptarMovimiento).toHaveBeenCalledWith(
      "1", expect.objectContaining({ compartido_con: "u-dani", compartido_tipo: "%", compartido_valor: 30 })
    ));
  });

  it("Hoy: subir un PDF de Santander avisa cuántos consumos quedaron pendientes", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    api.importarPdfResumen.mockResolvedValue({
      tipo: "VISA", titular: "PEREZ JUANA", ultimos4: "4821", consumos: 3, titular_coincide: true,
      reconciliado: true, total_parseado: 30000, total_declarado: 30000,
    });
    const user = userEvent.setup();
    const archivo = new File(["contenido"], "resumen.pdf", { type: "application/pdf" });

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(await screen.findByText(/^Hoy/));
    // "Herramientas" ya arranca expandida (hallazgo real de la auditoría de
    // reorganización, ago-26) -- ya no hace falta el click para verla.
    await screen.findByText("Subir resumen de tarjeta");

    const input = document.querySelector('input[type="file"]');
    await user.upload(input, archivo);

    await waitFor(() => expect(api.importarPdfResumen).toHaveBeenCalledWith(
      archivo, undefined, expect.any(Function)));
    expect(await screen.findByText(/3 consumo\(s\) de VISA/)).toBeInTheDocument();
  });

  it("Hoy: si la suma no cierra contra el total del PDF avisa igual sin bloquear", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    api.importarPdfResumen.mockResolvedValue({
      tipo: "VISA", titular: "PEREZ JUANA", ultimos4: "4821", consumos: 2, titular_coincide: true,
      reconciliado: false, total_parseado: 16336.68, total_declarado: 99999.99,
    });
    const user = userEvent.setup();
    const archivo = new File(["contenido"], "resumen.pdf", { type: "application/pdf" });

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(await screen.findByText(/^Hoy/));
    // "Herramientas" ya arranca expandida (hallazgo real de la auditoría de
    // reorganización, ago-26) -- ya no hace falta el click para verla.
    await screen.findByText("Subir resumen de tarjeta");

    const input = document.querySelector('input[type="file"]');
    await user.upload(input, archivo);

    expect(await screen.findByText(/no coincide con el total del PDF/)).toBeInTheDocument();
  });

  it("Hoy: PDF de otro titular avisa sin bloquear la carga", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    api.importarPdfResumen.mockResolvedValue({
      tipo: "AMEX", titular: "OTRA PERSONA", ultimos4: "1111", consumos: 2, titular_coincide: false,
    });
    const user = userEvent.setup();
    const archivo = new File(["contenido"], "resumen.pdf", { type: "application/pdf" });

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(await screen.findByText(/^Hoy/));
    // "Herramientas" ya arranca expandida (hallazgo real de la auditoría de
    // reorganización, ago-26) -- ya no hace falta el click para verla.
    await screen.findByText("Subir resumen de tarjeta");

    const input = document.querySelector('input[type="file"]');
    await user.upload(input, archivo);

    // El toast (fugaz) y la tarjeta de resultado (persistente) muestran el
    // mismo aviso -- 2-sep-26, hallazgo real de Codex: antes solo el toast lo
    // decía y la tarjeta de abajo quedaba en verde "procesado correctamente",
    // invisible si te perdías el toast.
    expect(await screen.findAllByText(/no coincide con tu cuenta/)).toHaveLength(2);
  });

  it("Hoy: PDF de un banco no reconocido pide consentimiento antes de mandarlo a revisión", async () => {
    // ago-21: en vez de un 422 directo, el backend pide OK explícito antes
    // de compartir el PDF -- si el usuario acepta, reintenta con
    // consentimiento=true. ago-26 (hallazgo de accesibilidad/consistencia):
    // el OK ahora es el ConfirmDialog propio de la app, no window.confirm.
    api.authStatus.mockResolvedValue({ enabled: false });
    api.importarPdfResumen
      .mockResolvedValueOnce({ reconocido: false, requiere_consentimiento: true })
      .mockResolvedValueOnce({ reconocido: false, enviado_para_revision: true });
    const user = userEvent.setup();
    const archivo = new File(["contenido"], "resumen.pdf", { type: "application/pdf" });

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(await screen.findByText(/^Hoy/));
    // "Herramientas" ya arranca expandida -- ya no hace falta el click.
    await screen.findByText("Subir resumen de tarjeta");

    const input = document.querySelector('input[type="file"]');
    await user.upload(input, archivo);

    await user.click(await screen.findByRole("button", { name: "Autorizar" }));

    await waitFor(() => expect(api.importarPdfResumen).toHaveBeenLastCalledWith(
      archivo, true, expect.any(Function)));
    expect(await screen.findByText(/lo vamos a revisar para sumar tu banco/)).toBeInTheDocument();
  });

  it("Hoy: si el usuario no da OK, no se manda el PDF a revisión", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    api.importarPdfResumen.mockResolvedValueOnce({ reconocido: false, requiere_consentimiento: true });
    const user = userEvent.setup();
    const archivo = new File(["contenido"], "resumen.pdf", { type: "application/pdf" });

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(await screen.findByText(/^Hoy/));
    // "Herramientas" ya arranca expandida -- ya no hace falta el click.
    await screen.findByText("Subir resumen de tarjeta");

    const input = document.querySelector('input[type="file"]');
    await user.upload(input, archivo);

    await user.click(await screen.findByRole("button", { name: "Cancelar" }));

    expect(api.importarPdfResumen).toHaveBeenCalledTimes(1);
    expect(screen.queryByText("Banco no reconocido")).not.toBeInTheDocument();
  });

  it("Hoy: agrupa por accionabilidad -- cierres a Información, vencimientos por dias a Requiere atención/Próximamente", async () => {
    // "Hoy confiable" (ago-26): un cierre nunca tiene botón ni monto propio
    // (tipo "cierre" nunca trae "monto") así que va a Información sin
    // importar cuán reciente sea -- la accionabilidad manda sobre la fecha.
    api.authStatus.mockResolvedValue({ enabled: false });
    api.paraHoy.mockResolvedValue({
      total: 3,
      vencimientos: [
        { tipo: "vencimiento", tarjeta: "Visa", fecha: "2026-08-12", dias: 0, monto: 1000, descripcion: "" },
        { tipo: "vencimiento", tarjeta: "Mastercard", fecha: "2026-08-20", dias: 8, monto: 2000, descripcion: "" },
        { tipo: "cierre", tarjeta: "Amex", fecha: "2026-08-12", dias: 0, descripcion: "" },
      ],
      pagos: [], movimientos: [], conexiones: { mp: true, gmail: true }, sincronizaciones_pendientes: [],
    });

    renderApp("/");

    const atencion = (await screen.findByText("Requiere atención")).closest("section");
    // El Amex cierra hoy (dias: 0) -- Agenda arranca expandida sola, sin
    // click, porque es el único aviso que la webapp da sin interacción.
    const proximamente = (await screen.findByText("Próximamente")).closest("section");
    const informacion = screen.getByText("Información").closest("section");

    expect(within(atencion).getByText(/Visa/)).toBeInTheDocument();
    expect(within(atencion).queryByText(/Mastercard/)).not.toBeInTheDocument();
    expect(within(atencion).queryByText(/Amex/)).not.toBeInTheDocument();

    expect(within(proximamente).getByText(/Mastercard/)).toBeInTheDocument();
    expect(within(proximamente).queryByText(/Visa/)).not.toBeInTheDocument();

    expect(within(informacion).getByText(/Amex/)).toBeInTheDocument();
    expect(within(informacion).queryByText(/Visa/)).not.toBeInTheDocument();
  });

  it("Hoy: Agenda queda plegada por defecto si no hay un cierre hoy", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    api.paraHoy.mockResolvedValue({
      total: 1,
      vencimientos: [{ tipo: "vencimiento", tarjeta: "Mastercard", fecha: "2026-08-20", dias: 8, monto: 2000, descripcion: "" }],
      pagos: [], movimientos: [], conexiones: { mp: true, gmail: true }, sincronizaciones_pendientes: [],
    });
    const user = userEvent.setup();

    renderApp("/");

    await screen.findByText("Agenda");
    expect(screen.queryByText("Próximamente")).not.toBeInTheDocument();
    await user.click(screen.getByText("Agenda"));
    expect(await screen.findByText("Próximamente")).toBeInTheDocument();
  });

  it("Hoy: un movimiento resuelto no dispara un nuevo GET /api/para-hoy (retiro local)", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    api.paraHoy.mockResolvedValue({
      total: 1, vencimientos: [], pagos: [],
      movimientos: [{ fuente: "MP", id: "1", tipo: "gasto", detalle: "Kiosco", monto: "5000", categoria_sugerida: "Supermercado" }],
      conexiones: { mp: true, gmail: true }, sincronizaciones_pendientes: [],
    });
    api.aceptarMovimiento.mockResolvedValue({ fila: 42, descripcion: "Kiosco", categoria: "Supermercado", monto: 5000 });
    const user = userEvent.setup();

    renderApp("/");

    await screen.findByText("Kiosco");
    const llamadasAntes = api.paraHoy.mock.calls.length;
    await user.click(screen.getByRole("button", { name: "Cargar Kiosco" }));
    await waitFor(() => expect(api.aceptarMovimiento).toHaveBeenCalled());

    // Si hiciera un refetch inmediato ya se hubiera disparado -- la
    // mutación invalida la caché GET (api.js), pero no dispara un nuevo
    // request por sí sola; el retiro de la fila es local.
    await new Promise((r) => setTimeout(r, 50));
    expect(api.paraHoy.mock.calls.length).toBe(llamadasAntes);
  });

  it("Compartido V2: muestra saldos, transferencias sugeridas y la lista del ledger", async () => {
    // Ledger propio (jul-31, reemplazo de Splitwise) -- la pestaña dejó de
    // ser una copia de solo lectura, es el ledger real con saldos y liquidar.
    api.authStatus.mockResolvedValue({ enabled: false });
    api.ledger.mockResolvedValue({
      movimientos: [{ id: "lg-1", fecha: "30/07/2026", descripcion: "Super", categoria: "Supermercado",
                       monto: 5000, moneda: "ARS", pagado_por: "Martin", es_pago: false, origen: "webapp" }],
      saldos: { ARS: { Bea: 2500, Daniela: -2500 } },
      transferencias: { ARS: [{ de: "Daniela", a: "Martin", monto: 2500 }] },
    });
    const user = userEvent.setup();

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(screen.getByText("Gastos Compartidos"));

    // "Resumen" (default) tiene los saldos; la lista vive en "Gastos" (ago-3).
    expect(await screen.findByText("Qué queda por resolver")).toBeInTheDocument();
    // Tarjeta compacta "Te deben"/"Debés" (2-sep-26, reemplaza a los 3
    // cuadrados viejos -- Personas pendientes/Meses abiertos/Más antiguo --
    // que Martin no encontraba útiles).
    expect(screen.getByText("Te deben")).toBeInTheDocument();
    expect(screen.getByText("Debés")).toBeInTheDocument();
    expect(await screen.findByText(/Bea te debe/)).toBeInTheDocument();
    expect(screen.getByText(/Le debés a Daniela/)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Gastos" }));
    expect(await screen.findByText("Super")).toBeInTheDocument();
    expect(screen.getByLabelText("Borrar Super")).toBeInTheDocument();
  });

  it("Compartido: clickear una fila de Resumen entra al detalle de esa persona y filtra sus gastos (ago-5, sin pestaña Personas)", async () => {
    // ago-5, segunda ronda: la pestaña "Personas" se eliminó -- ahora se
    // entra al detalle de una persona clickeando su fila directo en
    // "Saldos {moneda}" de Resumen. Mismo comportamiento de antes (ver
    // todos los gastos mezclados con todo el mundo "es un quilombo"): entrar
    // a una persona (ej. "Bea") sólo debe mostrar lo que hay con ella.
    api.authStatus.mockResolvedValue({ enabled: false });
    api.ledger.mockResolvedValue({
      movimientos: [
        { id: "lg-1", fecha: "30/07/2026", descripcion: "Cena con Bea", categoria: "Comidas salidas",
          monto: 5000, moneda: "ARS", pagado_por: "Martin", participantes: ["Martin", "Bea"], es_pago: false, origen: "webapp" },
        { id: "lg-2", fecha: "29/07/2026", descripcion: "Super con Daniela", categoria: "Supermercado",
          monto: 3000, moneda: "ARS", pagado_por: "Daniela", participantes: ["Martin", "Daniela"], es_pago: false, origen: "webapp" },
      ],
      saldos: { ARS: { Bea: 2500, Daniela: -2500 } },
      transferencias: { ARS: [{ de: "Daniela", a: "Martin", monto: 2500 }] },
    });
    const user = userEvent.setup();

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(screen.getByText("Gastos Compartidos"));

    expect(screen.queryByRole("button", { name: "Personas" })).not.toBeInTheDocument();
    expect(await screen.findByText(/Bea te debe/)).toBeInTheDocument();
    expect(screen.getByText(/Le debés a Daniela/)).toBeInTheDocument();

    await user.click(screen.getByText(/Bea te debe/));
    expect(await screen.findByText("Cena con Bea")).toBeInTheDocument();
    expect(screen.queryByText("Super con Daniela")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Volver a Resumen" }));
    expect(await screen.findByText(/Le debés a Daniela/)).toBeInTheDocument();
    expect(screen.queryByText("Cena con Bea")).not.toBeInTheDocument();
  });

  it("Compartido: Personas -> Liquidar sugiere el mes más viejo y muestra qué se salda", async () => {
    // ago-5, opción C aprobada por Martin: en "Personas" (a diferencia de
    // "Resumen") el monto sugerido no es el total sino el saldo del mes
    // más viejo abierto, y si se escribe un monto que cruza a un segundo
    // mes, se ve el desglose antes de confirmar.
    api.authStatus.mockResolvedValue({ enabled: false });
    api.ledger.mockResolvedValue({
      movimientos: [],
      saldos: { ARS: { Bea: 180400 } },
      transferencias: { ARS: [{ de: "Bea", a: "Martin", monto: 180400 }] },
      periodos: [
        { periodo: "jul-26", moneda: "ARS", persona: "Bea", saldo: 95000, cerrado: false },
        { periodo: "ago-26", moneda: "ARS", persona: "Bea", saldo: 85400, cerrado: false },
      ],
    });
    const user = userEvent.setup();

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(screen.getByText("Gastos Compartidos"));
    await user.click(await screen.findByText(/Bea te debe/));

    await user.click(await screen.findByRole("button", { name: "Ingresar pago" }));
    const montoInput = screen.getByLabelText("Monto del pago");
    expect(montoInput).toHaveValue("95000");

    await user.clear(montoInput);
    await user.type(montoInput, "140000");

    expect(await screen.findByText("Completo")).toBeInTheDocument();
    expect(screen.getByText("Parcial")).toBeInTheDocument();
    expect(screen.getByText(/45\.000 de.*85\.400/)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Ingresar pago \$\s*140\.000/ }));
    await waitFor(() => expect(api.ledgerLiquidar).toHaveBeenCalledWith(
      expect.objectContaining({ de: "Bea", a: "Martin", monto: 140000, moneda: "ARS" }), "Bea"
    ));
  });

  it("Compartido: 'o saldar todo' deja TODOS los meses en Completo, no el neto (ago-20, bug real reportado por Martin)", async () => {
    // Con un mes en sentido contrario (jun-26: Bea te debe a vos), el
    // total neto ($65.000) es MENOR que la suma de los meses que este
    // pago puede saldar ($50.000 + $20.000 = $70.000) -- pagar el neto
    // dejaba el último mes en "Parcial" aunque estuviera todo bien.
    // Fija el reloj en ago-26: mesActual() decide qué período usa el signo
    // mostrado en Resumen (Le debés a Bea / Bea te debe), y con jul/ago/jun
    // mixtos el resultado depende de qué mes es "hoy".
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.setSystemTime(new Date(2026, 7, 15));
    api.authStatus.mockResolvedValue({ enabled: false });
    api.ledger.mockResolvedValue({
      persona: "Martin",
      movimientos: [],
      saldos: { ARS: { Bea: -65000 } },
      transferencias: { ARS: [{ de: "Martin", a: "Bea", monto: 65000 }] },
      periodos: [
        { periodo: "jul-26", moneda: "ARS", persona: "Bea", saldo: -50000, cerrado: false },
        { periodo: "ago-26", moneda: "ARS", persona: "Bea", saldo: -20000, cerrado: false },
        { periodo: "jun-26", moneda: "ARS", persona: "Bea", saldo: 5000, cerrado: false },
      ],
    });
    const user = userEvent.setup();

    renderApp();
    await screen.findByText("Resumen mensual");
    await user.click(screen.getByText("Gastos Compartidos"));
    await user.click(await screen.findByText(/Le debés a Bea/));

    await user.click(await screen.findByRole("button", { name: "Ingresar pago" }));
    await user.click(screen.getByRole("button", { name: /o saldar todo \(\$\s*70\.000\)/ }));

    // Los dos meses que este pago puede saldar quedan "Completo" -- ninguno
    // "Parcial" por culpa del mes en sentido contrario.
    expect(await screen.findAllByText("Completo")).toHaveLength(2);
    expect(screen.queryByText("Parcial")).not.toBeInTheDocument();
    expect(screen.getByText("Debe $ 70.000 en total")).toBeInTheDocument();
    vi.useRealTimers();
  });

  it("Compartido: Personas -> Meses pendientes permite Cerrar mes por período (ago-5, se mudó desde Resumen)", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    api.ledger.mockResolvedValue({
      movimientos: [],
      saldos: { ARS: { Bea: 180400 } },
      transferencias: { ARS: [{ de: "Bea", a: "Martin", monto: 180400 }] },
      // Un solo período abierto -- deuda mensual y deuda anual dan valores
      // DISTINTOS ($95.000 vs $180.400) sin depender de qué mes sea "hoy"
      // en la máquina que corre el test (con un solo período, es la única
      // candidata a "mensual" sea o no el mes actual).
      periodos: [{ periodo: "jul-26", moneda: "ARS", persona: "Bea", saldo: 95000, cerrado: false }],
    });
    const user = userEvent.setup();

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(screen.getByText("Gastos Compartidos"));
    await user.click(await screen.findByText(/Bea te debe/));

    // ago-5: "Deuda mensual" (el período) y "Deuda anual" (el total) por
    // separado -- antes solo se veía el total.
    expect(await screen.findByText("Deuda mensual")).toBeInTheDocument();
    expect(screen.getByText("Deuda anual")).toBeInTheDocument();
    // $180.400 (el total) aparece UNA sola vez -- en "Deuda anual". Antes
    // el botón Liquidar lo repetía al lado ("... $180.400 [Liquidar]").
    expect(screen.getAllByText(/\$\s*180\.400/)).toHaveLength(1);

    expect(await screen.findByText("Meses pendientes con Bea")).toBeInTheDocument();
    // ago-5: ya no ejecuta en un solo click -- primero avisa a dónde se
    // traslada la plata, recién al confirmar llama a la API. Renombrado de
    // "Cerrar mes" a "Mover a {mes siguiente}" (segundo ajuste, mismo día).
    await user.click(screen.getByRole("button", { name: "Mover a ago-26" }));
    expect(api.ledgerCerrarMes).not.toHaveBeenCalled();
    expect(await screen.findByText(/Traslada \$\s*95\.000 a ago-26/)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Confirmar" }));
    await waitFor(() => expect(api.ledgerCerrarMes).toHaveBeenCalledWith(
      { periodo: "jul-26", persona: "Bea", moneda: "ARS" }, "Bea"
    ));
  });

  it("Compartido: con dos monedas, cada 'Ingresar pago' queda agrupado con su propio saldo y se distingue por moneda (ago-5)", async () => {
    // Bug real reportado por Martin con captura: dos filas seguidas decían
    // LITERALMENTE lo mismo ("Martin le paga a Bea [Ingresar pago]") sin
    // forma de saber cuál era ARS y cuál USD.
    api.authStatus.mockResolvedValue({ enabled: false });
    api.ledger.mockResolvedValue({
      movimientos: [],
      saldos: { ARS: { Bea: -56514 }, USD: { Bea: -4375 } },
      transferencias: {
        ARS: [{ de: "Martin", a: "Bea", monto: 56514 }],
        USD: [{ de: "Martin", a: "Bea", monto: 4375 }],
      },
    });
    const user = userEvent.setup();

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(screen.getByText("Gastos Compartidos"));
    // Resumen mismo tiene la misma ambigüedad en potencia (dos filas dicen
    // "Le debés a Bea" sin moneda) -- acá alcanza con entrar por cualquiera
    // de las dos, van al mismo detalle de persona.
    const filasResumen = await screen.findAllByText(/Le debés a Bea/);
    await user.click(filasResumen[0]);

    const botones = await screen.findAllByRole("button", { name: "Ingresar pago" });
    expect(botones).toHaveLength(2);
    // Cada fila dice a qué moneda corresponde, ya no son indistinguibles.
    expect(screen.getByText((_, el) => el.textContent === "Martin le paga a Bea · ARS")).toBeInTheDocument();
    expect(screen.getByText((_, el) => el.textContent === "Martin le paga a Bea · USD")).toBeInTheDocument();
  });

  it("Compartido: un período con saldo a favor dice 'Le debés a {persona}', no el genérico de antes (ago-5)", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    api.ledger.mockResolvedValue({
      movimientos: [],
      saldos: { ARS: { Bea: -56514 } },
      transferencias: { ARS: [{ de: "Martin", a: "Bea", monto: 56514 }] },
      periodos: [{ periodo: "ago-26", moneda: "ARS", persona: "Bea", saldo: -56514, cerrado: false }],
    });
    const user = userEvent.setup();

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(screen.getByText("Gastos Compartidos"));
    await user.click(await screen.findByText(/Le debés a Bea/));

    expect(await screen.findByText("Meses pendientes con Bea")).toBeInTheDocument();
    expect(screen.getAllByText("Le debés a Bea").length).toBeGreaterThan(0);
    expect(screen.queryByText("Saldo a su favor")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Ingresar pago" }));
    expect(screen.getByLabelText("Monto del pago")).toHaveValue("56514");
  });

  it("Compartido: Meses pendientes fusiona los gastos de cada mes, colapsados salvo el más próximo (ago-5)", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    api.ledger.mockResolvedValue({
      movimientos: [
        { id: "lg-1", fecha: "03/07/2026", descripcion: "Expensas", categoria: "Vivienda",
          monto: 95000, moneda: "ARS", pagado_por: "Martin", participantes: ["Martin", "Bea"],
          es_pago: false, origen: "webapp", periodo: "jul-26" },
        { id: "lg-2", fecha: "08/08/2026", descripcion: "Super Coto", categoria: "Supermercado",
          monto: 45000, moneda: "ARS", pagado_por: "Martin", participantes: ["Martin", "Bea"],
          es_pago: false, origen: "webapp", periodo: "ago-26" },
      ],
      saldos: { ARS: { Bea: 140000 } },
      transferencias: { ARS: [{ de: "Bea", a: "Martin", monto: 140000 }] },
      periodos: [
        { periodo: "jul-26", moneda: "ARS", persona: "Bea", saldo: 95000, cerrado: false },
        { periodo: "ago-26", moneda: "ARS", persona: "Bea", saldo: 45000, cerrado: false },
      ],
    });
    const user = userEvent.setup();

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(screen.getByText("Gastos Compartidos"));
    await user.click(await screen.findByText(/Bea te debe/));

    // jul-26 (el más próximo) arranca expandido, con su gasto a la vista.
    expect(await screen.findByText("Expensas")).toBeInTheDocument();
    // ago-26 arranca colapsado -- su gasto no se ve todavía.
    expect(screen.queryByText("Super Coto")).not.toBeInTheDocument();
    expect(screen.getAllByText(/^Gastos.*· Pagos/)).toHaveLength(2);

    await user.click(screen.getByText("ago-26 · ARS"));
    expect(await screen.findByText("Super Coto")).toBeInTheDocument();
  });

  it("Compartido: un gasto saldado por FIFO se sigue viendo en 'Meses pendientes', sin ocultarlo ni distinguirlo con un badge (21-ago-26, confusión real de Martin: 'solo se ve un gasto')", async () => {
    // Segundo ajuste, mismo día: el primer intento marcaba el saldado con un
    // badge "Saldado", pero clasificar_movimientos_saldados también marca
    // CUALQUIER pago como saldado (por diseño) -- el badge le caía a los
    // pagos también y confundía más. Martin pidió: nada de FIFO/saldado acá,
    // todo listado sin distinción, con un resumen de 3 números arriba
    // (deuda del mes / pagos / pendiente) y los pagos con su propio color.
    api.authStatus.mockResolvedValue({ enabled: false });
    api.ledger.mockResolvedValue({
      movimientos: [
        { id: "lg-2", fecha: "01/08/2026", descripcion: "Mc", categoria: "Ajustes",
          monto: 819500, moneda: "ARS", pagado_por: "Martin", participantes: ["Martin", "Ramiro"],
          es_pago: false, origen: "webapp", periodo: "ago-26" },
      ],
      saldados: [
        { id: "lg-1", fecha: "01/08/2026", descripcion: "Visa", categoria: "Ajustes",
          monto: 338500, moneda: "ARS", pagado_por: "Martin", participantes: ["Martin", "Ramiro"],
          es_pago: false, origen: "webapp", periodo: "ago-26" },
        { id: "lg-3", fecha: "21/08/2026", descripcion: "Pago", categoria: "",
          monto: 250000, moneda: "ARS", pagado_por: "Ramiro", participantes: ["Martin"],
          es_pago: true, origen: "webapp", periodo: "ago-26" },
      ],
      saldos: { ARS: { Ramiro: 758000 } },
      transferencias: { ARS: [{ de: "Ramiro", a: "Martin", monto: 758000 }] },
      periodos: [{ periodo: "ago-26", moneda: "ARS", persona: "Ramiro", saldo: 758000, cerrado: false }],
    });
    const user = userEvent.setup();

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(screen.getByText("Gastos Compartidos"));
    await user.click(await screen.findByText(/Ramiro te debe/));

    expect(await screen.findByText("Mc")).toBeInTheDocument();
    expect(await screen.findByText("Visa")).toBeInTheDocument();
    expect(screen.queryByText("Saldado")).not.toBeInTheDocument();
    expect(screen.getByText(/Gastos.*1\.158\.000.*Pagos.*250\.000/)).toBeInTheDocument();
  });

  it("Compartido: solo el mes más viejo tiene 'Saldar mes', liquida directo con confirmación inline (ago-5, segundo ajuste)", async () => {
    // Primer intento (mismo día): el botón hacía scroll a la tarjeta de
    // arriba -- Martin lo probó en el celular y "no hacía nada" (sin
    // feedback visible, más el bug real de layout de abajo). Ahora liquida
    // directo desde la fila, sin salir de "Meses pendientes".
    api.authStatus.mockResolvedValue({ enabled: false });
    api.ledger.mockResolvedValue({
      persona: "Martin",
      movimientos: [],
      saldos: { ARS: { Bea: 140000 } },
      transferencias: { ARS: [{ de: "Bea", a: "Martin", monto: 140000 }] },
      periodos: [
        { periodo: "jul-26", moneda: "ARS", persona: "Bea", saldo: 95000, cerrado: false },
        { periodo: "ago-26", moneda: "ARS", persona: "Bea", saldo: 45000, cerrado: false },
      ],
    });
    const user = userEvent.setup();

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(screen.getByText("Gastos Compartidos"));
    await user.click(await screen.findByText(/Bea te debe/));

    await screen.findByText("Meses pendientes con Bea");
    // Un solo botón "Saldar mes" en toda la lista -- en jul-26 (el más
    // viejo), no en ago-26 (pagar ago-26 solo, bajo el reparto FIFO,
    // saldaría primero jul-26 sin querer).
    expect(screen.getAllByRole("button", { name: "Saldar mes" })).toHaveLength(1);

    await user.click(screen.getByRole("button", { name: "Saldar mes" }));
    expect(api.ledgerLiquidar).not.toHaveBeenCalled();
    expect(await screen.findByText(/Registra que Bea te pagó \$\s*95\.000/)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Confirmar" }));
    await waitFor(() => expect(api.ledgerLiquidar).toHaveBeenCalledWith(
      expect.objectContaining({ de: "Bea", a: "Martin", monto: 95000, moneda: "ARS" }), "Bea"
    ));
  });

  it("Compartido: Saldar mes respeta el signo del período aunque el saldo total tenga la dirección opuesta", async () => {
    // Depende de mesActual() para elegir ago-26 como el mes vigente -- fija
    // el reloj (mismo patrón que las pruebas de vencimientos más arriba),
    // si no se rompe cada vez que cambia el mes real.
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.setSystemTime(new Date(2026, 7, 15));
    api.authStatus.mockResolvedValue({ enabled: false });
    api.ledger.mockResolvedValue({
      persona: "Martin",
      movimientos: [],
      saldos: { ARS: { Bea: 5000 } },
      transferencias: { ARS: [{ de: "Bea", a: "Martin", monto: 5000 }] },
      periodos: [
        { periodo: "jul-26", moneda: "ARS", persona: "Bea", saldo: -5000, cerrado: false },
        { periodo: "ago-26", moneda: "ARS", persona: "Bea", saldo: 10000, cerrado: false },
      ],
    });
    const user = userEvent.setup();

    renderApp();
    await screen.findByText("Resumen mensual");
    await user.click(screen.getByText("Gastos Compartidos"));
    await user.click(await screen.findByText(/Bea te debe/));
    await user.click(screen.getByRole("button", { name: "Saldar mes" }));
    await user.click(screen.getByRole("button", { name: "Confirmar" }));

    await waitFor(() => expect(api.ledgerLiquidar).toHaveBeenCalledWith(
      expect.objectContaining({ de: "Martin", a: "Bea", monto: 5000, moneda: "ARS" }), "Bea"
    ));
    vi.useRealTimers();
  });

  it("Compartido: la 'Deuda mensual' usa el signo de ESE mes, no el del total (ago-20, bug real: total a favor pero el mes actual en contra)", async () => {
    // Mismo motivo que el test anterior: fija el reloj en ago-26.
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.setSystemTime(new Date(2026, 7, 15));
    api.authStatus.mockResolvedValue({ enabled: false });
    api.ledger.mockResolvedValue({
      persona: "Martin",
      movimientos: [],
      saldos: { ARS: { Daniela: 762534 } },
      transferencias: { ARS: [{ de: "Daniela", a: "Martin", monto: 762534 }] },
      periodos: [
        { periodo: "ago-26", moneda: "ARS", persona: "Daniela", saldo: -23641, cerrado: false },
        { periodo: "jul-26", moneda: "ARS", persona: "Daniela", saldo: 786292, cerrado: false },
      ],
    });
    const user = userEvent.setup();

    renderApp();
    await screen.findByText("Resumen mensual");
    await user.click(screen.getByText("Gastos Compartidos"));
    // La tarjeta de "Resumen" ya debe mostrar el mes actual (ago-26), no
    // otro cualquiera -- antes el filtro por signo del total lo descartaba.
    expect(await screen.findByText("Pendiente de ago-26")).toBeInTheDocument();
    await user.click(await screen.findByText(/Le debés a Daniela/));

    // Dentro del perfil: el bloque de arriba (mensual, con "(ARS)" al lado)
    // y la fila de ago-26 en "Meses pendientes" deben coincidir en la
    // dirección -- antes decía "Daniela te debe (ARS)" arriba (el signo del
    // TOTAL) mientras ago-26 puntual era en contra. jul-26 sí es a favor de
    // verdad, así que no puede ser un "no aparece 'te debe' en ningún lado".
    expect(await screen.findByText("Meses pendientes con Daniela")).toBeInTheDocument();
    expect(screen.getByText("Le debés a Daniela (ARS)")).toBeInTheDocument();
    expect(screen.queryByText("Daniela te debe (ARS)")).not.toBeInTheDocument();
    expect(screen.getAllByText(/Le debés a Daniela/).length).toBeGreaterThanOrEqual(2);
    vi.useRealTimers();
  });

  it("Compartido: el detalle de una persona se abre en pantalla completa (ago-5)", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    api.ledger.mockResolvedValue({
      movimientos: [],
      saldos: { ARS: { Bea: 95000 } },
      transferencias: { ARS: [{ de: "Bea", a: "Martin", monto: 95000 }] },
    });
    const user = userEvent.setup();

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(screen.getByText("Gastos Compartidos"));
    await user.click(await screen.findByText(/Bea te debe/));

    const volver = await screen.findByRole("button", { name: "Volver a Resumen" });
    const overlay = volver.closest(".fixed.inset-0");
    expect(overlay).not.toBeNull();
  });

  it("Compartido: Personas -> Actividad reciente deshace un gasto y un cierre puntuales", async () => {
    // ago-5: a diferencia del Deshacer simple (pila global, solo la cima),
    // esto lista varios movimientos con esta persona y cada uno se
    // revierte por separado -- un gasto va a papelera, un cierre se marca
    // revertido.
    api.authStatus.mockResolvedValue({ enabled: false });
    api.ledger.mockResolvedValue({
      movimientos: [],
      saldos: { ARS: { Bea: 95000 } },
      transferencias: { ARS: [{ de: "Bea", a: "Martin", monto: 95000 }] },
    });
    api.ledgerActividad.mockResolvedValue({
      actividad: [
        {
          timestamp: "05/08/2026 10:00:00", tipo: "gasto", descripcion: "Super",
          monto: 5000, moneda: "ARS", revertible: true, revert: { tipo: "papelera", id: "lg-1" },
        },
        {
          timestamp: "04/08/2026 09:00:00", tipo: "cierre", descripcion: "Cerró jul-26, trasladó a ago-26",
          monto: 38600, moneda: "ARS", revertible: true,
          revert: { tipo: "cierre", periodo: "jul-26", persona: "Bea", moneda: "ARS" },
        },
      ],
    });
    const user = userEvent.setup();

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(screen.getByText("Gastos Compartidos"));
    await user.click(await screen.findByText(/Bea te debe/));

    await user.click(await screen.findByText("Actividad reciente"));
    expect(await screen.findByText("Super")).toBeInTheDocument();
    expect(screen.getByText("Cerró jul-26, trasladó a ago-26")).toBeInTheDocument();

    const deshacerBtns = screen.getAllByRole("button", { name: "↩️ Deshacer" });
    await user.click(deshacerBtns[0]);
    await waitFor(() => expect(api.ledgerEliminar).toHaveBeenCalledWith("lg-1", "solo", "Bea"));
    // Tras revertir, la lista se recarga (mismo mock, 2 ítems de nuevo) --
    // esperar a que vuelva a estar completa antes de tocar el segundo botón.
    await waitFor(() => expect(screen.getAllByRole("button", { name: "↩️ Deshacer" })).toHaveLength(2));

    await user.click(screen.getAllByRole("button", { name: "↩️ Deshacer" })[1]);
    await waitFor(() => expect(api.ledgerCerrarMesRevertir).toHaveBeenCalledWith(
      { tipo: "cierre", periodo: "jul-26", persona: "Bea", moneda: "ARS" }, "Bea"
    ));
  });

  it("Compartido: Actividad reciente que falla muestra el error y Reintentar (no 'Sin actividad')", async () => {
    // Auditoría UX 12-dic-26.
    api.authStatus.mockResolvedValue({ enabled: false });
    api.ledger.mockResolvedValue({
      movimientos: [],
      saldos: { ARS: { Bea: 95000 } },
      transferencias: { ARS: [{ de: "Bea", a: "Martin", monto: 95000 }] },
    });
    api.ledgerActividad.mockRejectedValueOnce(new Error("503"));
    api.ledgerActividad.mockResolvedValueOnce({
      actividad: [{ timestamp: "05/08/2026 10:00:00", tipo: "gasto", descripcion: "Super", monto: 5000, moneda: "ARS", revertible: false }],
    });
    const user = userEvent.setup();

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(screen.getByText("Gastos Compartidos"));
    await user.click(await screen.findByText(/Bea te debe/));
    await user.click(await screen.findByText("Actividad reciente"));

    expect(await screen.findByText("No se pudo cargar la actividad.")).toBeInTheDocument();
    expect(screen.queryByText(/Sin actividad reciente/)).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Reintentar" }));
    expect(await screen.findByText("Super")).toBeInTheDocument();
    expect(screen.queryByText("No se pudo cargar la actividad.")).not.toBeInTheDocument();
  });

  it("Compartido directo carga solo el ledger y difiere categorías hasta abrir el form", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    const llamadasPrevias = {
      resumen: api.resumen.mock.calls.length,
      proyectado: api.proyectado.mock.calls.length,
      mesActivo: api.mesActivo.mock.calls.length,
      categorias: api.categorias.mock.calls.length,
    };
    const user = userEvent.setup();

    renderApp("/compartido");
    await waitFor(() => expect(api.ledger).toHaveBeenCalled());

    expect(api.resumen).toHaveBeenCalledTimes(llamadasPrevias.resumen);
    expect(api.proyectado).toHaveBeenCalledTimes(llamadasPrevias.proyectado);
    expect(api.mesActivo).toHaveBeenCalledTimes(llamadasPrevias.mesActivo);
    expect(api.categorias).toHaveBeenCalledTimes(llamadasPrevias.categorias);

    expect(screen.queryByRole("button", { name: "Splitwise" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Más" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Buscar en Splitwise" })).not.toBeInTheDocument();

    await user.click(await screen.findByRole("button", { name: "Gastos" }));
    await user.click(await screen.findByRole("button", { name: "+ Gasto compartido" }));
    await waitFor(() => expect(api.categorias).toHaveBeenCalledTimes(llamadasPrevias.categorias + 1));
  });

  it("Compartido V2: la lista de Resumen no tiene botones de acción hasta que entrás a una persona (ago-5, reorganización)", async () => {
    // Segunda ronda (ago-5): ya no existe la pestaña "Personas" -- Resumen
    // ES la puerta de entrada. La LISTA de saldos sigue sin botones de
    // Liquidar/Cerrar mes (esos solo aparecen adentro del detalle de una
    // persona, después de clickear su fila), ver skill ledger-recurrencias.
    api.authStatus.mockResolvedValue({ enabled: false });
    api.ledger.mockResolvedValue({
      movimientos: [],
      saldos: { ARS: { Martin: 2500, Daniela: -2500 } },
      transferencias: { ARS: [{ de: "Daniela", a: "Martin", monto: 2500 }] },
    });
    const user = userEvent.setup();

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(screen.getByText("Gastos Compartidos"));

    await screen.findByText(/Le debés a Daniela/);
    expect(screen.queryByRole("button", { name: "Ingresar pago" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Cerrar mes" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Personas" })).not.toBeInTheDocument();

    await user.click(screen.getByText(/Le debés a Daniela/));
    expect(await screen.findByRole("button", { name: "Ingresar pago" })).toBeInTheDocument();
  });

  it("Compartido: Resumen muestra Deuda mensual y Total por persona cuando hay datos de período (ago-5)", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    api.ledger.mockResolvedValue({
      movimientos: [],
      saldos: { ARS: { Daniela: 1036498 }, USD: { Bea: 4375 } },
      transferencias: { ARS: [], USD: [] },
      periodos: [{ periodo: "jul-26", moneda: "ARS", persona: "Daniela", saldo: 95000, cerrado: false }],
    });
    const user = userEvent.setup();

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(screen.getByText("Gastos Compartidos"));

    // Con datos de período (Daniela/ARS): desglose nuevo.
    expect(await screen.findByText("Deuda mensual")).toBeInTheDocument();
    expect(screen.getByText("Total")).toBeInTheDocument();
    expect(screen.getByText(/\$\s*95\.000/)).toBeInTheDocument();
    // Aparece 2 veces: en la tarjeta compacta "Te deben" de arriba (única
    // persona con saldo en ARS, mismo total) y en el "Total" de la tarjeta
    // de Daniela más abajo.
    expect(screen.getAllByText(/\$\s*1\.036\.498/)).toHaveLength(2);

    // Sin datos de período (Bea/USD): sigue mostrando solo el total, como
    // siempre -- no inventa una "deuda mensual" que no existe. Aparece 2
    // veces por el mismo motivo que el caso ARS de arriba.
    expect(screen.getAllByText(/US\$\s*4,375/)).toHaveLength(2);
  });

  it("Compartido: Gastos -> borrar permite Cancelar antes de confirmar (ago-5)", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    api.ledger.mockResolvedValue({
      movimientos: [{ id: "lg-1", fecha: "30/07/2026", descripcion: "Super", categoria: "Supermercado",
                       monto: 5000, moneda: "ARS", pagado_por: "Martin", es_pago: false, origen: "webapp" }],
      saldos: {}, transferencias: {},
    });
    const user = userEvent.setup();

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(screen.getByText("Gastos Compartidos"));
    await user.click(await screen.findByRole("button", { name: "Gastos" }));

    await user.click(await screen.findByLabelText("Borrar Super"));
    expect(await screen.findByRole("button", { name: "Cancelar" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Cancelar" }));

    expect(screen.queryByRole("button", { name: "Solo esta" })).not.toBeInTheDocument();
    expect(api.ledgerEliminar).not.toHaveBeenCalled();
  });

  it("Compartido: Papelera muestra la fecha de borrado (ago-5)", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    api.ledger.mockResolvedValue({
      movimientos: [], saldos: {}, transferencias: {},
      papelera: [{ id: "lg-1", descripcion: "Super", monto: 5000, moneda: "ARS", eliminado_en: "05/08/2026 10:00:00" }],
    });
    const user = userEvent.setup();

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(screen.getByText("Gastos Compartidos"));
    await user.click(await screen.findByRole("button", { name: /Papelera/ }));

    expect(await screen.findByText("Borrado el 05/08/2026 10:00:00")).toBeInTheDocument();
  });

  it("Compartido V2: cargar un gasto con porcentajes valida en vivo y manda los splits", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    api.ledger.mockResolvedValue({ persona: "u-martin", persona_nombre: "Martin", movimientos: [], saldos: {}, transferencias: {} });
    const user = userEvent.setup();

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(screen.getByText("Gastos Compartidos"));
    await user.click(await screen.findByRole("button", { name: "Gastos" }));

    await user.click(await screen.findByRole("button", { name: "+ Gasto compartido" }));
    await user.type(screen.getByPlaceholderText("Supermercado"), "Cena afuera");
    await user.type(screen.getByPlaceholderText("50000"), "20000");
    const categoriaDiv = screen.getByText("Categoría").parentElement;
    await user.click(within(categoriaDiv).getByRole("combobox"));
    await user.click(await screen.findByRole("option", { name: "Supermercado" }));
    await user.click(screen.getByRole("button", { name: "Porcentajes" }));

    // Sin splits todavía: no suma 100%, el guardar queda deshabilitado
    expect(screen.getByRole("button", { name: "Guardar gasto" })).toBeDisabled();

    const inputsPct = screen.getAllByPlaceholderText("%");
    await user.type(inputsPct[0], "40");   // Martin
    await user.type(inputsPct[1], "60");   // Daniela
    await user.click(screen.getByRole("button", { name: "Guardar gasto" }));

    await waitFor(() => expect(api.ledgerCrearGasto).toHaveBeenCalledWith(
      expect.objectContaining({
        descripcion: "Cena afuera", monto: 20000, modo: "porcentaje",
        splits: { "u-martin": 40, "u-dani": 60 },
      }), "u-dani"
    ));
  });

  it("Compartido V2: un gasto creado desde la webapp sí se puede borrar (con confirmación)", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    api.ledger.mockResolvedValue({
      persona: "Martin",
      movimientos: [{ id: "lg-9", fecha: "31/07/2026", descripcion: "Kiosco", categoria: "",
                       monto: 3000, moneda: "ARS", pagado_por: "Martin", participantes: ["Martin", "Daniela"],
                       es_pago: false, origen: "webapp" }],
      saldos: {}, transferencias: {},
    });
    const user = userEvent.setup();

    renderApp();

    await screen.findByText("Resumen mensual");
    await user.click(screen.getByText("Gastos Compartidos"));
    await user.click(await screen.findByRole("button", { name: "Gastos" }));

    await user.click(await screen.findByLabelText("Borrar Kiosco"));
    await user.click(screen.getByLabelText("Confirmar borrar Kiosco"));

    await waitFor(() => expect(api.ledgerEliminar).toHaveBeenCalledWith("lg-9", "solo", "Daniela"));
  });

  it("Ajustes: Diccionario navega a la clasificación", async () => {
    // Reorg ago-26 (auditoría de Gemini): Diccionario se mudó de
    // "Herramientas" (Hoy) a Ajustes -- ya no vive escondido en una card
    // colapsable del flujo diario.
    api.authStatus.mockResolvedValue({ enabled: false });
    api.listarDiccionario.mockResolvedValue([
      { palabra: "farmacity", categoria: "Farmacia", veces_usada: 3 },
    ]);
    const user = userEvent.setup();

    renderApp("/ajustes");

    await screen.findByText("Diccionario de clasificación");
    await user.click(screen.getByRole("button", { name: /Abrir/ }));

    expect(await screen.findByText("Diccionario aprendido")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Farmacia 1 palabra/ }));
    expect(screen.getByText("farmacity")).toBeInTheDocument();
    expect(api.listarDiccionario).toHaveBeenCalled();
  });

  it("Ajustes: ofrece reconectar Mercado Pago y Gmail por separado, y cerrar sesión", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    api.conexionesEstado.mockResolvedValue({ mp: false, gmail: true });
    api.logout.mockResolvedValue({ ok: true });
    const user = userEvent.setup();

    renderApp("/ajustes");

    expect(await screen.findByText("Mercado Pago")).toBeInTheDocument();
    expect(screen.getByText("necesita conexión")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Conectar" }));
    expect(api.mpConectar).toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Reconectar" }));
    expect(api.gmailConectar).toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: /Salir/ }));
    await waitFor(() => expect(api.logout).toHaveBeenCalled());
  });

  it("Ajustes: muestra estado operativo y conciliaciones sin modificar datos", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    api.estadoOperativo.mockResolvedValue({
      status: "attention", checked_at: "2026-08-30T00:00:00Z",
      components: [{ key: "database", label: "Base de datos", status: "ok", detail: "Disponible" }],
      reconciliations: [
        { key: "pdf_jobs", label: "Importaciones con problemas", status: "attention", count: 2, detail: "1 fallidas, 1 demoradas" },
      ],
    });

    renderApp("/ajustes");

    expect(await screen.findByText("Hay elementos para revisar")).toBeInTheDocument();
    expect(screen.getByText("Importaciones con problemas")).toBeInTheDocument();
    expect(screen.getByText("1 fallidas, 1 demoradas")).toBeInTheDocument();
    expect(screen.getByText("Control de solo lectura. No modifica movimientos ni pagos.")).toBeInTheDocument();
    expect(api.estadoOperativo).toHaveBeenCalled();
  });

  it("Ajustes: gestiona categorías propias y protege las del sistema", async () => {
    api.authStatus.mockResolvedValue({ enabled: false });
    api.categorias.mockResolvedValue({ detalle: [
      { name: "Comida", is_base: true },
      { name: "Mascotas", is_base: false },
    ] });
    const user = userEvent.setup();

    renderApp("/ajustes");

    expect(await screen.findByText("Del sistema")).toBeInTheDocument();
    expect(screen.queryByLabelText("Renombrar Comida")).not.toBeInTheDocument();
    await user.type(screen.getByLabelText("Nueva categoría"), "Viajes");
    await user.click(screen.getByRole("button", { name: /Crear/ }));
    await waitFor(() => expect(api.crearCategoria).toHaveBeenCalledWith("Viajes"));

    await user.click(screen.getByLabelText("Renombrar Mascotas"));
    const nombre = screen.getByLabelText("Nuevo nombre de Mascotas");
    await user.clear(nombre);
    await user.type(nombre, "Animales");
    await user.click(screen.getByRole("button", { name: "Guardar" }));
    expect(api.renombrarCategoria).toHaveBeenCalledWith("Mascotas", "Animales");

    await user.click(screen.getByLabelText("Archivar Mascotas"));
    expect(screen.getByText(/Los gastos históricos quedan intactos/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Archivar" }));
    expect(api.archivarCategoria).toHaveBeenCalledWith("Mascotas");
  });
});
