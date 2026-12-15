import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";

import { CuotasSegment } from "./DashboardCuotas";

describe("DashboardCuotas", () => {
  it("no corta los nombres largos (sin truncate/title, el texto completo queda visible y accesible por touch/teclado)", () => {
    // Hallazgo real (auditoría UX 4-oct-26): `truncate` + `title` corta el
    // texto visualmente y sólo ofrece el valor completo vía hover de mouse
    // -- inalcanzable en mobile/touch y para navegación por teclado. El CSS
    // truncado tampoco saca nada del DOM, así que un `aria-label` redundante
    // no resolvía el problema real (lo vio Codex en una segunda revisión).
    // El fix es dejar que el texto haga wrap en vez de cortarlo (mismo
    // patrón ya usado en CompartidoCard.jsx para descripciones largas).
    render(
      <CuotasSegment
        data={{
          mesnum: { "oct-26": 24321 },
          cuotas: [{
            n: "Compra con una descripción muy larga", t: "Visa", m: 1000,
            ini: 24321, fin: 24321,
          }],
          vencs: [{
            tarjeta: "Mastercard", desc: "Resumen con descripción extensa",
            fecha: "2099-12-31", monto: 5000,
          }],
        }}
        mesElegido="oct-26"
        meses={["oct-26"]}
        setMesSel={vi.fn()}
        colapsadas={new Set(["vencimientos"])}
        toggleColapsada={vi.fn()}
        verTotalGeneralCuotas={false}
        setVerTotalGeneralCuotas={vi.fn()}
      />,
    );

    const cuota = screen.getByText("Compra con una descripción muy larga");
    expect(cuota).not.toHaveClass("truncate");
    expect(cuota).toHaveClass("whitespace-normal", "break-words");
    expect(cuota).not.toHaveAttribute("title");

    const liberacion = screen.getByText(/Terminan Compra con una descripción muy larga/);
    expect(liberacion).not.toHaveClass("truncate");
    expect(liberacion).toHaveClass("whitespace-normal", "break-words");

    const vencimiento = screen.getByText("Mastercard").parentElement;
    expect(vencimiento).not.toHaveClass("truncate");
    expect(vencimiento).toHaveClass("whitespace-normal", "break-words");
    expect(vencimiento).toHaveTextContent("Resumen con descripción extensa");
  });
});
