import { beforeEach, describe, it, expect, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

import { ToastProvider } from "@/components/Toast";
import { SolicitudesConexionCard, ConexionesCard, CategoriasCard } from "./Ajustes";

vi.mock("@/lib/api", () => ({
  getVerComo: vi.fn(() => null),
  setVerComo: vi.fn(),
  api: {
    ledgerConexiones: vi.fn(),
    ledgerAceptarConexion: vi.fn().mockResolvedValue({ ok: true }),
    ledgerRechazarConexion: vi.fn().mockResolvedValue({ ok: true }),
    conexionesEstado: vi.fn(),
    mpConectar: vi.fn(),
    gmailConectar: vi.fn(),
    categorias: vi.fn(),
    crearCategoria: vi.fn(),
    renombrarCategoria: vi.fn(),
    archivarCategoria: vi.fn(),
  },
}));

import { api } from "@/lib/api";

function renderCard(props = {}) {
  return render(
    <ToastProvider>
      <MemoryRouter><SolicitudesConexionCard {...props} /></MemoryRouter>
    </ToastProvider>,
  );
}

describe("SolicitudesConexionCard", () => {
  beforeEach(() => vi.clearAllMocks());

  it("muestra nombres y permite aceptar un pedido recibido", async () => {
    api.ledgerConexiones
      .mockResolvedValueOnce({ conexiones: [
        { id: "req-1", rol: "recibido", actor_name: "Martin", placeholder_name: "Bea", real_name: "Soledad", status: "pending" },
        { id: "req-2", rol: "recibido", actor_name: "Daniela", placeholder_name: "Sole", real_name: "Soledad", status: "pending" },
        { id: "req-3", rol: "enviado", actor_name: "Martin", placeholder_name: "Tomas", real_name: "Tomas Perez", status: "pending" },
      ] })
      .mockResolvedValue({ conexiones: [] });
    const user = userEvent.setup();

    renderCard();

    expect(await screen.findByText("Martin")).toBeInTheDocument();
    expect(screen.getAllByText(/tiene gastos compartidos con vos/)).toHaveLength(2);
    expect(screen.getByText("Tomas Perez")).toBeInTheDocument();
    await user.click(screen.getAllByRole("button", { name: "Aceptar" })[0]);
    // Fusionar es irreversible (9 tablas del lado de Postgres) -- "Aceptar"
    // abre un ConfirmDialog en vez de llamar la API directo.
    expect(api.ledgerAceptarConexion).not.toHaveBeenCalled();
    expect(await screen.findByRole("dialog")).toHaveTextContent("Martin confirma que vos sos Bea");
    await user.click(screen.getByRole("button", { name: "Fusionar cuentas" }));
    await waitFor(() => expect(api.ledgerAceptarConexion).toHaveBeenCalledWith("req-1"));
    expect(api.ledgerAceptarConexion).toHaveBeenCalledTimes(1);
  });

  it("tras confirmar, el foco queda en un destino estable y no se pierde en el body", async () => {
    api.ledgerConexiones
      .mockResolvedValueOnce({ conexiones: [
        { id: "req-1", rol: "recibido", actor_name: "Martin", placeholder_name: "Bea", real_name: "Soledad", status: "pending" },
        { id: "req-2", rol: "recibido", actor_name: "Daniela", placeholder_name: "Sole", real_name: "Soledad", status: "pending" },
      ] })
      .mockResolvedValue({ conexiones: [
        { id: "req-1", rol: "recibido", actor_name: "Martin", placeholder_name: "Bea", real_name: "Soledad", status: "accepted" },
        { id: "req-2", rol: "recibido", actor_name: "Daniela", placeholder_name: "Sole", real_name: "Soledad", status: "pending" },
      ] });
    const user = userEvent.setup();

    renderCard();

    await user.click((await screen.findAllByRole("button", { name: "Aceptar" }))[0]);
    await user.click(await screen.findByRole("button", { name: "Fusionar cuentas" }));
    await waitFor(() => expect(api.ledgerAceptarConexion).toHaveBeenCalledWith("req-1"));
    await waitFor(() => expect(screen.getByRole("region", { name: "Solicitudes de conexión" })).toHaveFocus());
  });

  it("avisa a la app al resolver una solicitud, para refrescar el contador de Hoy", async () => {
    api.ledgerConexiones
      .mockResolvedValueOnce({ conexiones: [
        { id: "req-1", rol: "recibido", actor_name: "Martin", placeholder_name: "Bea", real_name: "Soledad", status: "pending" },
      ] })
      .mockResolvedValue({ conexiones: [] });
    const onResuelta = vi.fn();
    const user = userEvent.setup();

    renderCard({ onResuelta });

    await user.click(await screen.findByRole("button", { name: "Rechazar" }));
    await user.click(await screen.findByRole("button", { name: "Sí, rechazar" }));
    await waitFor(() => expect(onResuelta).toHaveBeenCalledTimes(1));
  });

  it("cancelar la confirmación de fusión no llama a la API", async () => {
    api.ledgerConexiones.mockResolvedValueOnce({ conexiones: [
      { id: "req-1", rol: "recibido", actor_name: "Martin", placeholder_name: "Bea", real_name: "Soledad", status: "pending" },
    ] });
    const user = userEvent.setup();

    renderCard();
    await user.click(await screen.findByRole("button", { name: "Aceptar" }));
    await user.click(await screen.findByRole("button", { name: "Cancelar" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(api.ledgerAceptarConexion).not.toHaveBeenCalled();
  });

  it("permite rechazar un pedido recibido tras confirmar", async () => {
    api.ledgerConexiones
      .mockResolvedValueOnce({ conexiones: [
        { id: "req-2", rol: "recibido", actor_name: "Daniela", placeholder_name: "Sole", real_name: "Soledad", status: "pending" },
      ] })
      .mockResolvedValue({ conexiones: [] });
    const user = userEvent.setup();

    renderCard();
    await user.click(await screen.findByRole("button", { name: "Rechazar" }));
    // Auditoría UX 25-sep-26: "Rechazar" resolvía en un solo click, sin
    // explicar la consecuencia -- ahora pide confirmar, igual que "Aceptar".
    expect(api.ledgerRechazarConexion).not.toHaveBeenCalled();
    expect(await screen.findByRole("dialog")).toHaveTextContent("Daniela va a tener que pedirte la conexión de nuevo");
    await user.click(screen.getByRole("button", { name: "Sí, rechazar" }));
    await waitFor(() => expect(api.ledgerRechazarConexion).toHaveBeenCalledWith("req-2"));
  });

  it("cancelar el rechazo no llama a la API", async () => {
    api.ledgerConexiones.mockResolvedValueOnce({ conexiones: [
      { id: "req-2", rol: "recibido", actor_name: "Daniela", placeholder_name: "Sole", real_name: "Soledad", status: "pending" },
    ] });
    const user = userEvent.setup();

    renderCard();
    await user.click(await screen.findByRole("button", { name: "Rechazar" }));
    await user.click(await screen.findByRole("button", { name: "Cancelar" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(api.ledgerRechazarConexion).not.toHaveBeenCalled();
  });
});

describe("ConexionesCard: consume el resultado de volver de MP/Gmail (14-sep-26, auditoría cruzada)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.history.pushState({}, "", "/ajustes");
  });

  it("mp_conectado=1 muestra confirmación, refresca el estado y limpia la URL", async () => {
    window.history.pushState({}, "", "/ajustes?mp_conectado=1");
    api.conexionesEstado.mockResolvedValue({ mp: true, gmail: false });

    render(<ToastProvider><MemoryRouter><ConexionesCard /></MemoryRouter></ToastProvider>);

    expect(await screen.findByText("Mercado Pago conectado.")).toBeInTheDocument();
    await waitFor(() => expect(api.conexionesEstado).toHaveBeenCalledTimes(2)); // carga inicial + refresh
    expect(window.location.search).toBe("");
  });

  it("mp_error=1 muestra un error, no una confirmación falsa", async () => {
    window.history.pushState({}, "", "/ajustes?mp_error=1");
    api.conexionesEstado.mockResolvedValue({ mp: false, gmail: false });

    render(<ToastProvider><MemoryRouter><ConexionesCard /></MemoryRouter></ToastProvider>);

    expect(await screen.findByText(/No se pudo conectar Mercado Pago/)).toBeInTheDocument();
  });

  it("sin query param no muestra ningún toast", async () => {
    api.conexionesEstado.mockResolvedValue({ mp: false, gmail: false });

    render(<ToastProvider><MemoryRouter><ConexionesCard /></MemoryRouter></ToastProvider>);

    await waitFor(() => expect(api.conexionesEstado).toHaveBeenCalledTimes(1));
    expect(screen.queryByText(/conectado/)).not.toBeInTheDocument();
  });
});

describe("ConexionesCard: reintentar tras un error (8-oct-26, a11y)", () => {
  it("anuncia el error, mantiene 'Reintentar' montado mientras carga y deja el foco en un destino estable", async () => {
    api.conexionesEstado.mockRejectedValueOnce(new Error("sin red")).mockResolvedValueOnce({ mp: true, gmail: true });
    const user = userEvent.setup();
    render(<ToastProvider><MemoryRouter><ConexionesCard /></MemoryRouter></ToastProvider>);

    expect(await screen.findByRole("alert")).toHaveTextContent("sin red");
    await user.click(screen.getByRole("button", { name: /Reintentar/ }));

    expect(await screen.findByText("Mercado Pago")).toBeInTheDocument();
    await waitFor(() => expect(document.activeElement).not.toBe(document.body));
  });
});

describe("CategoriasCard: error de crear/renombrar/archivar es accesible (17-oct-26, a11y)", () => {
  beforeEach(() => {
    api.categorias.mockResolvedValue({ detalle: [{ name: "Mascotas", is_base: false }] });
  });

  it("crear anuncia el error con role=alert y mueve el foco", async () => {
    api.crearCategoria.mockRejectedValueOnce(new Error("Ya existe esa categoría."));
    const user = userEvent.setup();
    render(<ToastProvider><CategoriasCard /></ToastProvider>);
    await waitFor(() => expect(api.categorias).toHaveBeenCalled());

    await user.type(screen.getByLabelText("Nueva categoría"), "Mascotas");
    await user.click(screen.getByRole("button", { name: /Crear/ }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Ya existe esa categoría.");
    await waitFor(() => expect(screen.getByRole("alert")).toHaveFocus());
  });

  it("archivar anuncia el error con role=alert y mueve el foco", async () => {
    api.archivarCategoria.mockRejectedValueOnce(new Error("No se pudo archivar."));
    const user = userEvent.setup();
    render(<ToastProvider><CategoriasCard /></ToastProvider>);
    await waitFor(() => expect(api.categorias).toHaveBeenCalled());

    await user.click(screen.getByRole("button", { name: "Archivar Mascotas" }));
    await user.click(screen.getByRole("button", { name: "Archivar" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("No se pudo archivar.");
    await waitFor(() => expect(screen.getByRole("alert")).toHaveFocus());
  });

  it("un error de la carga inicial (background) no roba el foco al montar", async () => {
    api.categorias.mockRejectedValueOnce(new Error("sin red"));
    render(<ToastProvider><CategoriasCard /></ToastProvider>);

    expect(await screen.findByRole("alert")).toHaveTextContent("sin red");
    expect(document.activeElement).toBe(document.body);
  });
});
