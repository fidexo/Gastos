import { describe, it, expect, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { DeshacerCard } from "./DeshacerCard";

vi.mock("@/lib/api", () => ({
  api: { listarCambios: vi.fn(), deshacer: vi.fn() },
}));
import { api } from "@/lib/api";

// Code review (Codex, 4-sep-26): un error de listarCambios hacía
// `return null` -- indistinguible de "no hay nada que deshacer". Esta
// card en particular ya tuvo incidentes reales (ver memoria
// deshacer_modificar_cobertura_incompleta), así que el estado de error
// necesita ser visible y reintentable, no silencioso.
describe("DeshacerCard: error visible y reintentable, no silencioso", () => {
  it("un error muestra la card con Reintentar, no la esconde", async () => {
    api.listarCambios.mockRejectedValue(new Error("Sheets caído"));
    render(<DeshacerCard />);

    expect(await screen.findByText("No se pudo cargar el último cambio.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reintentar" })).toBeInTheDocument();
  });

  it("Reintentar vuelve a pedir y muestra el último cambio si ahora funciona", async () => {
    api.listarCambios.mockRejectedValueOnce(new Error("Sheets caído"));
    api.listarCambios.mockResolvedValueOnce([{ tipo: "gasto_bot", descripcion: "Kiosco", monto: 5000 }]);
    const user = userEvent.setup();
    render(<DeshacerCard />);

    await user.click(await screen.findByRole("button", { name: "Reintentar" }));

    expect(await screen.findByText(/Gasto: Kiosco/)).toBeInTheDocument();
    expect(screen.queryByText("No se pudo cargar el último cambio.")).not.toBeInTheDocument();
  });

  it("sin cambios (lista vacía, no error) no renderiza nada", async () => {
    api.listarCambios.mockResolvedValue([]);
    const { container } = render(<DeshacerCard />);

    await waitFor(() => expect(api.listarCambios).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });

  it("deshacer el único cambio deja visible el mensaje de confirmación", async () => {
    api.listarCambios.mockResolvedValueOnce([{ tipo: "gasto_bot", descripcion: "Kiosco", monto: 5000 }]);
    api.listarCambios.mockResolvedValueOnce([]);
    api.deshacer.mockResolvedValue({ hechos: ["Gasto eliminado"] });
    const user = userEvent.setup();
    render(<DeshacerCard />);

    await user.click(await screen.findByRole("button", { name: /Deshacer/ }));

    expect(await screen.findByText("Gasto eliminado")).toBeInTheDocument();
  });

  it("reversión parcial: muestra qué se revirtió y qué falló, como alerta", async () => {
    api.listarCambios.mockResolvedValueOnce([{ tipo: "gasto_bot", descripcion: "Kiosco", monto: 5000 }]);
    api.listarCambios.mockResolvedValueOnce([{ tipo: "gasto_bot", descripcion: "Kiosco", monto: 5000 }]);
    api.deshacer.mockResolvedValue({ hechos: ["Gasto eliminado"], error: "No pude revertir el ledger" });
    const user = userEvent.setup();
    render(<DeshacerCard />);

    await user.click(await screen.findByRole("button", { name: /Deshacer/ }));

    const alerta = await screen.findByRole("alert");
    expect(alerta).toHaveTextContent("Gasto eliminado");
    expect(alerta).toHaveTextContent("No pude revertir el ledger");
    expect(alerta).toHaveClass("text-destructive");
  });

  it("reversión parcial: deshabilita el botón para no repetir la acción sin refrescar", async () => {
    // Hallazgo real (auditoría UX 3-oct-26): el backend avisa "no repitas
    // esta acción, refrescá la página" pero el botón quedaba habilitado --
    // un segundo toque repetía _revertir_cambio sobre una entrada ya
    // revertida y podía pisar en silencio una edición distinta más reciente.
    api.listarCambios.mockResolvedValueOnce([{ tipo: "gasto_bot", descripcion: "Kiosco", monto: 5000 }]);
    api.listarCambios.mockResolvedValueOnce([{ tipo: "gasto_bot", descripcion: "Kiosco", monto: 5000 }]);
    api.deshacer.mockResolvedValue({ hechos: ["Gasto eliminado"], error: "No pude revertir el ledger" });
    const user = userEvent.setup();
    render(<DeshacerCard />);

    const boton = await screen.findByRole("button", { name: /Deshacer/ });
    await user.click(boton);

    await screen.findByRole("alert");
    expect(boton).toBeDisabled();
  });
});
