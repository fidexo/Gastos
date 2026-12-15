import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { ToastProvider } from "@/components/Toast";
import { api } from "@/lib/api";
import { mesActual, sumarMes } from "@/common/dates";
import CargarGastoTab from "./CargarGasto";

// CargarManualCard (concepto/monto self-service, ABM de conceptos) se mudó
// a Pagos.jsx (14-sep-26, pedido de Martin) -- sus tests viven en
// Pagos.test.jsx junto a MisPagosCard.
vi.mock("@/lib/api", () => ({
  api: {
    categorias: vi.fn(), ledgerRelaciones: vi.fn(), listarCambios: vi.fn(), crearGasto: vi.fn(),
    mesSugerido: vi.fn(), crearCategoria: vi.fn(),
  },
}));

describe("Cargar gasto compartido", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.removeItem("fincheck-cargar-gasto-mes");
    api.categorias.mockResolvedValue({ categorias: ["Comida"] });
    api.ledgerRelaciones.mockResolvedValue({
      relaciones: [
        { user_id: "u-martin", full_name: "Martin", first_name: "Martin" },
        { user_id: "u-bea", full_name: "Bea", first_name: "Bea" },
      ],
    });
    api.listarCambios.mockResolvedValue([]);
  });

  it("expone el estado del toggle compartido con aria-pressed", async () => {
    const user = userEvent.setup();
    render(<ToastProvider><CargarGastoTab /></ToastProvider>);

    const toggle = screen.getByRole("button", { name: /Es compartido/ });
    expect(toggle).toHaveAttribute("aria-pressed", "false");
    await user.click(toggle);
    expect(toggle).toHaveAttribute("aria-pressed", "true");
  });

  it("usa las contrapartes reales del usuario autenticado", async () => {
    const user = userEvent.setup();
    render(<ToastProvider><CargarGastoTab /></ToastProvider>);

    await waitFor(() => expect(api.ledgerRelaciones).toHaveBeenCalled());
    await user.click(screen.getByRole("button", { name: /Es compartido/ }));
    await user.click(screen.getByLabelText("Con quién"));

    expect(screen.getByRole("option", { name: "Martin" })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "Bea" })).toBeInTheDocument();
    expect(screen.queryByRole("option", { name: "Daniela" })).not.toBeInTheDocument();
  });

  it("cargar un gasto compartido no deja 'compartido' prendido para el siguiente (auditoría 16-sep-26)", async () => {
    api.crearGasto.mockResolvedValue({ categoria: "Comida", monto: 5000 });
    const user = userEvent.setup();
    render(<ToastProvider><CargarGastoTab /></ToastProvider>);

    await waitFor(() => expect(api.ledgerRelaciones).toHaveBeenCalled());
    await user.click(screen.getByRole("button", { name: /Es compartido/ }));
    await user.click(screen.getByLabelText("Con quién"));
    await user.click(screen.getByRole("option", { name: "Bea" }));
    await user.type(screen.getByLabelText("Descripción"), "Kiosco");
    await user.type(screen.getByLabelText("Monto"), "5000");
    await user.click(screen.getByRole("button", { name: "Cargar gasto" }));

    await waitFor(() => expect(api.crearGasto).toHaveBeenCalledWith(
      expect.objectContaining({ compartido: true, compartido_con: "u-bea" })));

    expect(await screen.findByRole("button", { name: /Es compartido/ })).toHaveTextContent("No");
    expect(screen.queryByLabelText("Con quién")).not.toBeInTheDocument();
  });

  // Hallazgo de auditoría (24-sep-26): el error solo se veía, sin
  // role="alert"/aria-live, sin aria-invalid en el campo y sin mover el
  // foco -- un lector de pantalla podía no enterarse de nada.
  it("error de campos obligatorios es accesible: role=alert, foco y aria-invalid en el campo vacío", async () => {
    const user = userEvent.setup();
    render(<ToastProvider><CargarGastoTab /></ToastProvider>);
    await waitFor(() => expect(api.ledgerRelaciones).toHaveBeenCalled());

    await user.click(screen.getByRole("button", { name: "Cargar gasto" }));

    const alerta = await screen.findByRole("alert");
    expect(alerta).toHaveTextContent("Descripción y monto son obligatorios.");
    const descripcion = screen.getByLabelText("Descripción");
    await waitFor(() => expect(descripcion).toHaveFocus());
    expect(descripcion).toHaveAttribute("aria-invalid", "true");
    expect(descripcion).toHaveAttribute("aria-describedby", "cargar-gasto-error");
    expect(screen.getByLabelText("Monto")).toHaveAttribute("aria-invalid", "true");
  });

  it("un error sin campo asociado (sin contrapartes) enfoca el mensaje en vez de un input", async () => {
    api.ledgerRelaciones.mockResolvedValue({ relaciones: [] });
    const user = userEvent.setup();
    render(<ToastProvider><CargarGastoTab /></ToastProvider>);
    await waitFor(() => expect(api.ledgerRelaciones).toHaveBeenCalled());

    await user.click(screen.getByRole("button", { name: /Es compartido/ }));
    await user.type(screen.getByLabelText("Descripción"), "Kiosco");
    await user.type(screen.getByLabelText("Monto"), "5000");
    await user.click(screen.getByRole("button", { name: "Cargar gasto" }));

    const alerta = await screen.findByRole("alert");
    expect(alerta).toHaveTextContent("No tenés contrapartes activas en Gastos Compartidos.");
    await waitFor(() => expect(alerta).toHaveFocus());
    expect(screen.getByLabelText("Descripción")).toHaveAttribute("aria-invalid", "false");
  });

  it("ofrece reactivar una categoría archivada y reintenta el gasto con ella", async () => {
    const user = userEvent.setup();
    api.crearGasto
      .mockRejectedValueOnce(Object.assign(new Error("422"), { status: 422, detail: { error: "categoria_archivada", categoria: "Mascotas" } }))
      .mockResolvedValueOnce({ categoria: "Mascotas", monto: 5000 });
    api.crearCategoria.mockResolvedValue({ ok: true });
    render(<ToastProvider><CargarGastoTab /></ToastProvider>);

    await user.type(screen.getByLabelText(/Descripción/i), "veterinaria");
    await user.type(screen.getByLabelText(/Monto/i), "5000");
    await user.click(screen.getByRole("button", { name: "Cargar gasto" }));
    await user.click(await screen.findByRole("button", { name: "Reactivar y cargar" }));

    await waitFor(() => expect(api.crearGasto).toHaveBeenCalledTimes(2));
    expect(api.crearCategoria).toHaveBeenCalledWith("Mascotas");
    expect(api.crearGasto.mock.calls[1][0].categoria).toBe("Mascotas");
  });

  it("'Elegir otra categoría' cierra el diálogo, no reactiva y deja el foco en el desplegable", async () => {
    const user = userEvent.setup();
    api.crearGasto.mockRejectedValueOnce(Object.assign(new Error("422"), { status: 422, detail: { error: "categoria_archivada", categoria: "Mascotas" } }));
    render(<ToastProvider><CargarGastoTab /></ToastProvider>);

    await user.type(screen.getByLabelText(/Descripción/i), "veterinaria");
    await user.type(screen.getByLabelText(/Monto/i), "5000");
    await user.click(screen.getByRole("button", { name: "Cargar gasto" }));
    await user.click(await screen.findByRole("button", { name: "Elegir otra categoría" }));

    expect(api.crearCategoria).not.toHaveBeenCalled();
    await waitFor(() => expect(document.getElementById("cargar-gasto-categoria")).toHaveFocus());
  });

  // Auditoría 17-oct-26: el mes persistido en localStorage nunca se compara
  // contra el mes calendario al abrir la pantalla, sólo al cambiar a una
  // tarjeta -- con Efectivo/Débito/Transferencia un mes viejo podía quedar
  // elegido en silencio.
  it("avisa si el mes persistido quedó desactualizado respecto al mes actual", async () => {
    localStorage.setItem("fincheck-cargar-gasto-mes", sumarMes(mesActual(), -1));
    render(<ToastProvider><CargarGastoTab /></ToastProvider>);

    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent(/sigue en/i));
  });

  it("no avisa nada si el mes persistido ya es el mes actual", async () => {
    localStorage.setItem("fincheck-cargar-gasto-mes", mesActual());
    render(<ToastProvider><CargarGastoTab /></ToastProvider>);
    await waitFor(() => expect(api.ledgerRelaciones).toHaveBeenCalled());

    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });
});
