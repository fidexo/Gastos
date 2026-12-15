import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { ToastProvider } from "@/components/Toast";
import DashboardTab from "./Dashboard";

vi.mock("@/lib/api", () => ({
  api: {
    paraHoy: vi.fn(),
    dashboardCategorias: vi.fn(),
    mesActivo: vi.fn(),
    movimientosPendientesLedger: vi.fn(),
    movimientosHistorial: vi.fn(),
  },
  esRespuestaStale: () => false,
}));
// ParaHoyCard real pide muchas cosas más; acá solo importa que reciba onRefresh.
vi.mock("./DashboardParaHoy", () => ({
  ParaHoyCard: ({ onRefresh }) => <button onClick={onRefresh}>Refrescar Hoy</button>,
}));
vi.mock("./Registros", () => ({
  SubirResumenCards: () => null,
  HistorialMovimientosCard: () => null,
  LedgerPendientesBanner: () => null,
}));
import { api } from "@/lib/api";

const HOY = { movimientos: [], vencimientos: [], conexiones: { mp: true, gmail: true }, sincronizaciones_pendientes: [] };

describe("Dashboard / Hoy: refresh fallido con datos previos", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.mesActivo.mockResolvedValue({ mes: "oct-26" });
  });

  it("avisa que se ven datos anteriores en vez de callar el error (auditoría 7-oct-26)", async () => {
    api.paraHoy.mockResolvedValueOnce(HOY).mockRejectedValueOnce(new Error("sin red"));
    const user = userEvent.setup();
    render(<ToastProvider><MemoryRouter initialEntries={["/"]}><DashboardTab perfil={{}} /></MemoryRouter></ToastProvider>);

    await user.click(await screen.findByRole("button", { name: "Refrescar Hoy" }));

    const aviso = await screen.findByRole("alert");
    expect(aviso).toHaveTextContent(/datos anteriores/);
    expect(aviso).toHaveTextContent("sin red");
    // La card con los datos previos sigue visible debajo.
    expect(screen.getByRole("button", { name: "Refrescar Hoy" })).toBeInTheDocument();
  });

  it("el aviso desaparece cuando el reintento funciona", async () => {
    api.paraHoy.mockResolvedValueOnce(HOY).mockRejectedValueOnce(new Error("sin red")).mockResolvedValueOnce(HOY);
    const user = userEvent.setup();
    render(<ToastProvider><MemoryRouter initialEntries={["/"]}><DashboardTab perfil={{}} /></MemoryRouter></ToastProvider>);

    await user.click(await screen.findByRole("button", { name: "Refrescar Hoy" }));
    await user.click(await screen.findByRole("button", { name: /Reintentar/ }));

    await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());
  });
});

// Auditoría UI 28-oct-26: tras un "Reintentar" que vuelve a fallar con el
// MISMO mensaje, el foco tiene que volver al aviso (antes caía a <body>:
// setError con el mismo string no re-disparaba el efecto de foco).
describe("Dashboard: foco tras reintento fallido", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.mesActivo.mockResolvedValue({ mes: "oct-26" });
  });

  it("Finanzas (/categorias): el foco vuelve al aviso de error", async () => {
    api.paraHoy.mockResolvedValue(HOY);
    api.dashboardCategorias.mockRejectedValue(new Error("sin red"));
    const user = userEvent.setup();
    render(<ToastProvider><MemoryRouter initialEntries={["/categorias"]}><DashboardTab perfil={{}} /></MemoryRouter></ToastProvider>);

    await user.click(await screen.findByRole("button", { name: /Reintentar/ }));

    await waitFor(() => expect(api.dashboardCategorias).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.getByRole("alert")).toHaveFocus());
  });

  it("Hoy: el foco vuelve al aviso de error", async () => {
    api.paraHoy.mockRejectedValue(new Error("sin red"));
    const user = userEvent.setup();
    render(<ToastProvider><MemoryRouter initialEntries={["/"]}><DashboardTab perfil={{}} /></MemoryRouter></ToastProvider>);

    await user.click(await screen.findByRole("button", { name: /Reintentar/ }));

    await waitFor(() => expect(api.paraHoy).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.getByRole("alert")).toHaveFocus());
  });
});
