import { describe, it, expect, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import ProyeccionTab from "./Proyeccion";

vi.mock("@/lib/api", () => ({
  api: { proyeccion: vi.fn() },
}));

import { api } from "@/lib/api";

const PROYECCION_MINIMA = {
  meses: ["oct-26"],
  datos: { "oct-26": { ingresos: 0, fijos: 0, variable: 0, cuotas: 0, total_egresos: 0, saldo: 0 } },
};

describe("ProyeccionTab: resumen_parcial (sin ingreso/fijo configurado)", () => {
  it("muestra el mensaje específico del backend y un link a Mis Pagos (409)", async () => {
    api.proyeccion.mockRejectedValue(
      Object.assign(new Error("PROYECCIÓN no está disponible: configurá al menos un ingreso y un gasto fijo."), { status: 409 }),
    );
    const irAPagos = vi.fn();
    render(<ProyeccionTab colapsadas={new Set()} toggleColapsada={vi.fn()} irAPagos={irAPagos} />);

    const boton = await screen.findByRole("button", { name: "Ir a Mis Pagos" });
    expect(screen.getByText(/configurá al menos un ingreso y un gasto fijo/)).toBeInTheDocument();
    await userEvent.click(boton);
    expect(irAPagos).toHaveBeenCalled();
  });

  it("no muestra el link a Pagos para un 404 (período fuera de rango, no es un tema de conceptos)", async () => {
    api.proyeccion.mockRejectedValue(
      Object.assign(new Error("RESUMEN no está disponible para períodos anteriores a ago-26."), { status: 404 }),
    );
    render(<ProyeccionTab colapsadas={new Set()} toggleColapsada={vi.fn()} irAPagos={vi.fn()} />);

    await screen.findByText(/RESUMEN no está disponible/);
    expect(screen.queryByRole("button", { name: "Ir a Mis Pagos" })).not.toBeInTheDocument();
  });
});
