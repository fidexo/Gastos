import { describe, it, expect, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { CollapsibleCard, MesSelector } from "./DashboardShared";

// Modo controlado (`open`/`onToggleOpen`, agregado para Agenda en Hoy --
// ver DashboardParaHoy.jsx) coexiste con el modo persistido de siempre
// (`id`/`colapsadas`/`onToggle`/`defaultCollapsed`, usado por Herramientas/
// Resumen/Cuotas/Categorías) sin que uno pise al otro.
describe("CollapsibleCard: modo controlado", () => {
  it("open=true muestra el contenido y clickear llama a onToggleOpen, nunca a onToggle", async () => {
    const onToggle = vi.fn();
    const onToggleOpen = vi.fn();
    const user = userEvent.setup();
    render(
      <CollapsibleCard
        open onToggleOpen={onToggleOpen}
        id="ignorado-en-modo-controlado" colapsadas={new Set()} onToggle={onToggle}
        title="Título" summary={3}
      >
        <div>Contenido</div>
      </CollapsibleCard>,
    );
    expect(screen.getByText("Contenido")).toBeInTheDocument();

    await user.click(screen.getByText("Título"));
    expect(onToggleOpen).toHaveBeenCalledTimes(1);
    expect(onToggle).not.toHaveBeenCalled();
  });

  it("open=false oculta el contenido (desmontado, igual que antes) pero el panel que declara aria-controls sigue en el DOM", () => {
    render(
      <CollapsibleCard open={false} onToggleOpen={() => {}} title="Título">
        <div>Contenido</div>
      </CollapsibleCard>,
    );
    expect(screen.queryByText("Contenido")).not.toBeInTheDocument();
    const boton = screen.getByRole("button", { name: "Título" });
    const panel = document.getElementById(boton.getAttribute("aria-controls"));
    expect(panel).toBeInTheDocument(); // el id de aria-controls siempre existe, aunque esté hidden
    expect(panel).not.toBeVisible();
  });

  it("sin `open` (modo persistido de siempre) no cambió: defaultCollapsed + colapsadas deciden igual que antes", () => {
    const onToggle = vi.fn();
    render(
      <CollapsibleCard id="x" colapsadas={new Set()} onToggle={onToggle} defaultCollapsed title="Título">
        <div>Contenido</div>
      </CollapsibleCard>,
    );
    expect(screen.queryByText("Contenido")).not.toBeInTheDocument(); // defaultCollapsed=true, "x" no está en el set
  });
});

describe("CollapsibleCard: accesibilidad (auditoría UI 4-nov-26)", () => {
  it("el título sigue siendo un heading y el botón vive adentro (no al revés)", () => {
    render(
      <CollapsibleCard open={false} onToggleOpen={() => {}} title="Título" summary={3}>
        <div>Contenido</div>
      </CollapsibleCard>,
    );
    const heading = screen.getByRole("heading", { name: "Título" });
    const boton = screen.getByRole("button", { name: "Título" });
    expect(heading).toContainElement(boton);
    expect(boton).toHaveAttribute("aria-expanded", "false");
  });

  it("teclado y click en el resto del header pliegan una sola vez", async () => {
    const onToggleOpen = vi.fn();
    const user = userEvent.setup();
    render(
      <CollapsibleCard open onToggleOpen={onToggleOpen} title="Título" summary={3}>
        <div>Contenido</div>
      </CollapsibleCard>,
    );
    screen.getByRole("button", { name: "Título" }).focus();
    await user.keyboard("{Enter}");
    await user.keyboard(" ");
    await user.click(screen.getByText("3"));
    expect(onToggleOpen).toHaveBeenCalledTimes(3);
  });
});

describe("MesSelector: ids únicos por instancia (14-sep-26, auditoría cruzada)", () => {
  it("dos instancias simultáneas (ej. Desde/Hasta) no comparten id, y cada label apunta a su propio control", () => {
    render(
      <>
        <MesSelector meses={["ago-26", "sep-26"]} value="ago-26" onChange={() => {}} label="Desde:" />
        <MesSelector meses={["ago-26", "sep-26"]} value="sep-26" onChange={() => {}} label="Hasta:" />
      </>,
    );

    const desde = screen.getByLabelText("Desde:");
    const hasta = screen.getByLabelText("Hasta:");
    expect(desde.id).not.toBe(hasta.id);
  });
});
