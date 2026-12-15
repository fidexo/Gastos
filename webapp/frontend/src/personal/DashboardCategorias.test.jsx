import { describe, it, expect, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { CategoriasSegment } from "./DashboardCategorias";
import { distribucionPorCategoria } from "./dashboardCategoriasHelpers";

describe("distribucionPorCategoria: agrupación para la dona del Ranking del mes", () => {
  const ranking = [
    { cat: "Super", v: 5000 }, { cat: "Nafta", v: 4000 }, { cat: "Delivery", v: 3000 },
    { cat: "Ropa", v: 2000 }, { cat: "Salidas", v: 1000 }, { cat: "Farmacia", v: 500 }, { cat: "Varios", v: 300 },
  ];

  it("con más de maxVisible categorías, agrupa el resto en una porción Otras", () => {
    expect(distribucionPorCategoria(ranking, 5)).toEqual([
      ...ranking.slice(0, 5),
      { cat: "Otras", v: 800 },
    ]);
  });

  it("con maxVisible categorías o menos, no agrega Otras", () => {
    const corto = ranking.slice(0, 3);
    expect(distribucionPorCategoria(corto, 5)).toEqual(corto);
  });
});

describe("CategoriasSegment: nombres de categoría largos no se cortan sin alternativa", () => {
  // Hallazgo real (auditoría UX 4-oct-26, ampliado tras segunda revisión de
  // Codex): `truncate` + `title` deja el nombre cortado para quien usa
  // touch/teclado, sin forma de ver el resto. El fix es dejar que el texto
  // haga wrap (mismo patrón que CompartidoCard.jsx), no agregar un
  // `aria-label` redundante. Cubre las filas visibles por default,
  // incluidas las que viven DENTRO de un <button> (ranking y detalle) --
  // ahí especialmente no corresponde agregar un control interactivo nuevo
  // para "expandir", como señaló Codex.
  it("no trunca el nombre largo en 'Para mirar', en el ranking ni en el detalle expandido", () => {
    const nombreLargo = "Una categoría con un nombre extremadamente largo para forzar el corte";
    const data = {
      meses: ["sep-26"],
      series: { [nombreLargo]: [5000] },
      promedios: {},
    };
    render(
      <MemoryRouter>
        <CategoriasSegment
          data={data} mesElegido="sep-26" meses={["sep-26"]} setMesSel={vi.fn()}
          catModo="actual" setCatModo={vi.fn()}
          mesComp1Sel={null} setMesComp1Sel={vi.fn()} mesComp2Sel={null} setMesComp2Sel={vi.fn()}
          colapsadas={new Set(["categorias"])} toggleColapsada={vi.fn()}
        />
      </MemoryRouter>,
    );

    const apariciones = screen.getAllByText(nombreLargo);
    // "Principal destino", "Para mirar", ranking y detalle expandido.
    expect(apariciones.length).toBeGreaterThanOrEqual(4);
    for (const el of apariciones) {
      expect(el).not.toHaveClass("truncate");
      expect(el).not.toHaveAttribute("title");
    }
    const conWrap = apariciones.filter((el) => el.classList.contains("whitespace-normal"));
    expect(conWrap.length).toBeGreaterThanOrEqual(3); // los 3 que antes truncaban
    for (const el of conWrap) {
      expect(el).toHaveClass("break-words");
    }
  });
});

describe("CategoriasSegment: no rompe al sumar la dona (recharts)", () => {
  it("renderiza el ranking con más de 5 categorías sin tirar", () => {
    const meses = ["ago-26", "sep-26"];
    const cats = ["Super", "Nafta", "Delivery", "Ropa", "Salidas", "Farmacia", "Varios"];
    const data = {
      meses,
      series: Object.fromEntries(cats.map((cat, i) => [cat, [1000, (7 - i) * 500]])),
      promedios: {},
    };
    const { container } = render(
      <MemoryRouter>
        <CategoriasSegment
          data={data} mesElegido="sep-26" meses={[...meses].reverse()} setMesSel={vi.fn()}
          catModo="actual" setCatModo={vi.fn()}
          mesComp1Sel={null} setMesComp1Sel={vi.fn()} mesComp2Sel={null} setMesComp2Sel={vi.fn()}
          colapsadas={new Set()} toggleColapsada={vi.fn()}
        />
      </MemoryRouter>,
    );
    expect(container.querySelector('[data-slot="chart"]')).toBeInTheDocument();
  });
});
