import { describe, it, expect, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { PanelHoja } from "./PanelHoja";

describe("PanelHoja: bloqueado (auditoría UX 13-dic-26)", () => {
  it("sin bloquear, ✕ y Escape cierran", async () => {
    const onCerrar = vi.fn();
    const user = userEvent.setup();
    render(<PanelHoja tituloId="t" onCerrar={onCerrar} pie={null}><h2 id="t">Panel</h2></PanelHoja>);
    await user.click(screen.getByRole("button", { name: "Cerrar" }));
    await user.keyboard("{Escape}");
    expect(onCerrar).toHaveBeenCalledTimes(2);
  });

  it("bloqueado: la ✕ se ve deshabilitada y ni Escape ni el fondo cierran", async () => {
    const onCerrar = vi.fn();
    const user = userEvent.setup();
    const { container } = render(
      <PanelHoja tituloId="t" onCerrar={onCerrar} pie={null} bloqueado><h2 id="t">Panel</h2></PanelHoja>);
    expect(screen.getByRole("button", { name: "Cerrar" })).toBeDisabled();
    expect(screen.getByRole("dialog")).toHaveAttribute("aria-busy", "true");
    await user.keyboard("{Escape}");
    await user.pointer({ keys: "[MouseLeft]", target: container.firstChild });
    expect(onCerrar).not.toHaveBeenCalled();
  });
});
