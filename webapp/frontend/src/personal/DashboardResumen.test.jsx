import { describe, it, expect, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { ResumenSegment, ResumenSemanalCard } from "./DashboardResumen";
import { historialSaldoPorMes } from "./dashboardResumenHelpers";

vi.mock("@/lib/api", () => ({
  api: { resumenAnual: vi.fn().mockResolvedValue({ mes_base: "sep-26", anios: [] }) },
}));

describe("historialSaldoPorMes: serie para el gráfico de Historial mensual", () => {
  it("respeta el orden cronológico de data.meses (ascendente), no el de la tabla", () => {
    const data = { meses: ["ago-26", "sep-26"], kpis: { "ago-26": { saldo: 1000 }, "sep-26": { saldo: -500 } } };
    expect(historialSaldoPorMes(data)).toEqual([
      { mes: "ago-26", saldo: 1000 },
      { mes: "sep-26", saldo: -500 },
    ]);
  });

  it("un mes sin saldo (resumen parcial en el mapa) da 0, no NaN", () => {
    const data = { meses: ["ago-26"], kpis: {} };
    expect(historialSaldoPorMes(data)).toEqual([{ mes: "ago-26", saldo: 0 }]);
  });
});

function datosMock(meses) {
  const kpis = Object.fromEntries(meses.map((m, i) => [m, { saldo: 1000 * (i + 1), total_mio: 500, ingresos: 2000, saldo_estructural: 900 }]));
  return { meses, kpis };
}

describe("ResumenSegment: no rompe al sumar el gráfico de saldo (recharts)", () => {
  it("con 2+ meses, el Historial mensual expandido muestra el gráfico", () => {
    const { container } = render(
      <ResumenSegment
        data={datosMock(["ago-26", "sep-26"])} mesElegido="sep-26" meses={["sep-26", "ago-26"]} setMesSel={vi.fn()}
        tieneFamilia={false} splitwiseValor={null} proyectado={null} proyectadoError={null}
        colapsadas={new Set(["resumen"])} toggleColapsada={vi.fn()} navigate={vi.fn()}
      />,
    );
    expect(container.querySelector('[data-slot="chart"]')).toBeInTheDocument();
  });

  it("con un solo mes, no muestra el gráfico (una sola línea no aporta)", () => {
    const { container } = render(
      <ResumenSegment
        data={datosMock(["sep-26"])} mesElegido="sep-26" meses={["sep-26"]} setMesSel={vi.fn()}
        tieneFamilia={false} splitwiseValor={null} proyectado={null} proyectadoError={null}
        colapsadas={new Set(["resumen"])} toggleColapsada={vi.fn()} navigate={vi.fn()}
      />,
    );
    expect(container.querySelector('[data-slot="chart"]')).not.toBeInTheDocument();
  });

  it("comunica con texto si el saldo sin cuotas está en contra aunque muestre el valor absoluto", () => {
    const data = datosMock(["sep-26"]);
    data.kpis["sep-26"].saldo_estructural = -900;
    render(
      <ResumenSegment
        data={data} mesElegido="sep-26" meses={["sep-26"]} setMesSel={vi.fn()}
        tieneFamilia={false} splitwiseValor={null} proyectado={null} proyectadoError={null}
        colapsadas={new Set()} toggleColapsada={vi.fn()} navigate={vi.fn()}
      />,
    );

    // Visible, no sr-only (síntesis de auditorías 3-nov-26): sin signo, el
    // color era la única pista para quien ve la pantalla.
    expect(screen.getByText("En contra")).not.toHaveClass("sr-only");
    expect(screen.getByText(/\$\s*900/)).not.toHaveTextContent("-");
  });

  it("saldo sin cuotas a favor lo dice con texto visible", () => {
    const data = datosMock(["sep-26"]);
    data.kpis["sep-26"].saldo_estructural = 900;
    render(
      <ResumenSegment
        data={data} mesElegido="sep-26" meses={["sep-26"]} setMesSel={vi.fn()}
        tieneFamilia={false} splitwiseValor={null} proyectado={null} proyectadoError={null}
        colapsadas={new Set()} toggleColapsada={vi.fn()} navigate={vi.fn()}
      />,
    );

    expect(screen.getByText("A favor")).not.toHaveClass("sr-only");
  });
});

describe("ResumenSemanalCard", () => {
  it("muestra total, variación y top categorías", () => {
    const { getByText } = render(<ResumenSemanalCard data={{
      hay_datos: true, total_ultimos_7_dias: 15000, diferencia_monto: 5000,
      variacion_porcentual: 50, top_categorias: [{ categoria: "Comida", monto: 9000 }],
    }} />);
    expect(getByText("Gastado en los últimos 7 días")).toBeInTheDocument();
    expect(getByText(/50% más/)).toBeInTheDocument();
    expect(getByText(/Comida/)).toBeInTheDocument();
  });

  it("maneja estado vacío y error", () => {
    const vacio = render(<ResumenSemanalCard data={{ hay_datos: false }} />);
    expect(vacio.getByText(/Todavía no hay gastos/)).toBeInTheDocument();
    vacio.unmount();
    const error = render(<ResumenSemanalCard error="falló" />);
    expect(error.getByText(/No se pudo cargar/)).toBeInTheDocument();
  });

  it("con error ofrece Reintentar (auditoría UX 19-28 nov-26)", () => {
    const onReintentar = vi.fn();
    const { getByRole } = render(<ResumenSemanalCard error="falló" onReintentar={onReintentar} />);
    getByRole("button", { name: "Reintentar" }).click();
    expect(onReintentar).toHaveBeenCalledTimes(1);
  });
});
