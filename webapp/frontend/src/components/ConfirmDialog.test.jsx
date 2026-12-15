import { useState } from "react";
import { describe, it, expect, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { ConfirmDialog } from "./ConfirmDialog";

// Envoltorio con un botón disparador real -- así se puede probar foco
// inicial y restauración de foco sin depender del caller real.
function Envoltorio({ danger, description = "Descripción de prueba" }) {
  const [open, setOpen] = useState(false);
  return (
    <div>
      <button onClick={() => setOpen(true)}>Abrir</button>
      <ConfirmDialog
        open={open}
        title="Título de prueba"
        description={description}
        danger={danger}
        onCancel={() => setOpen(false)}
        onConfirm={() => setOpen(false)}
      />
    </div>
  );
}

describe("ConfirmDialog", () => {
  it("no renderiza nada si open es false", () => {
    render(<ConfirmDialog open={false} title="X" onCancel={vi.fn()} onConfirm={vi.fn()} />);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("expone role=dialog, aria-modal y aria-labelledby/describedby cuando hay descripción", () => {
    render(<ConfirmDialog open title="Título" description="Detalle" onCancel={vi.fn()} onConfirm={vi.fn()} />);
    const dialogo = screen.getByRole("dialog");
    expect(dialogo).toHaveAttribute("aria-modal", "true");
    expect(dialogo).toHaveAttribute("aria-labelledby");
    expect(dialogo).toHaveAttribute("aria-describedby");
    expect(document.getElementById(dialogo.getAttribute("aria-labelledby"))).toHaveTextContent("Título");
    expect(document.getElementById(dialogo.getAttribute("aria-describedby"))).toHaveTextContent("Detalle");
  });

  it("no deja aria-describedby colgante si no hay descripción", () => {
    render(<ConfirmDialog open title="Título" onCancel={vi.fn()} onConfirm={vi.fn()} />);
    expect(screen.getByRole("dialog")).not.toHaveAttribute("aria-describedby");
  });

  it("enfoca Cancelar al abrirse, nunca la acción destructiva", async () => {
    const user = userEvent.setup();
    render(<Envoltorio danger />);
    await user.click(screen.getByText("Abrir"));
    await waitFor(() => expect(screen.getByRole("button", { name: "Cancelar" })).toHaveFocus());
  });

  it("Escape llama a onCancel una sola vez", async () => {
    const onCancel = vi.fn();
    const user = userEvent.setup();
    render(<ConfirmDialog open title="Título" onCancel={onCancel} onConfirm={vi.fn()} />);
    await user.keyboard("{Escape}");
    expect(onCancel).toHaveBeenCalledTimes(1);
  });

  it("Tab desde el último control vuelve al primero (trampa de foco)", async () => {
    const user = userEvent.setup();
    render(<ConfirmDialog open title="Título" onCancel={vi.fn()} onConfirm={vi.fn()} />);
    const cancelar = screen.getByRole("button", { name: "Cancelar" });
    const confirmar = screen.getByRole("button", { name: "Confirmar" });
    confirmar.focus();
    await user.tab();
    expect(cancelar).toHaveFocus();
  });

  it("Shift+Tab desde el primer control va al último (trampa de foco)", async () => {
    const user = userEvent.setup();
    render(<ConfirmDialog open title="Título" onCancel={vi.fn()} onConfirm={vi.fn()} />);
    const cancelar = screen.getByRole("button", { name: "Cancelar" });
    const confirmar = screen.getByRole("button", { name: "Confirmar" });
    cancelar.focus();
    await user.tab({ shift: true });
    expect(confirmar).toHaveFocus();
  });

  it("devuelve el foco al disparador al cerrarse", async () => {
    const user = userEvent.setup();
    render(<Envoltorio />);
    const disparador = screen.getByText("Abrir");
    await user.click(disparador);
    await user.keyboard("{Escape}");
    await waitFor(() => expect(disparador).toHaveFocus());
  });

  it("no falla si el disparador ya no está en el DOM al cerrar", async () => {
    const onCancel = vi.fn();
    const { rerender } = render(<ConfirmDialog open title="Título" onCancel={onCancel} onConfirm={vi.fn()} />);
    // No hay disparador real montado acá -- document.activeElement es el
    // body u otro nodo que puede desaparecer; no debe tirar al cerrar.
    rerender(<ConfirmDialog open={false} title="Título" onCancel={onCancel} onConfirm={vi.fn()} />);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("usa la variante destructiva cuando danger es true, y default cuando no", () => {
    const { rerender } = render(<ConfirmDialog open danger title="T" onCancel={vi.fn()} onConfirm={vi.fn()} />);
    expect(screen.getByRole("button", { name: "Confirmar" })).toHaveAttribute("data-variant", "destructive-solid");
    rerender(<ConfirmDialog open title="T" onCancel={vi.fn()} onConfirm={vi.fn()} />);
    expect(screen.getByRole("button", { name: "Confirmar" })).toHaveAttribute("data-variant", "default");
  });

  it("mantiene los callbacks de Cancelar y Confirmar intactos", async () => {
    const onCancel = vi.fn();
    const onConfirm = vi.fn();
    const user = userEvent.setup();
    render(<ConfirmDialog open title="T" onCancel={onCancel} onConfirm={onConfirm} />);
    await user.click(screen.getByRole("button", { name: "Confirmar" }));
    expect(onConfirm).toHaveBeenCalledTimes(1);
    expect(onCancel).not.toHaveBeenCalled();
  });

  it("usa las etiquetas personalizadas de confirmLabel/cancelLabel", () => {
    render(
      <ConfirmDialog open title="T" confirmLabel="Fusionar cuentas" cancelLabel="Volver" onCancel={vi.fn()} onConfirm={vi.fn()} />,
    );
    expect(screen.getByRole("button", { name: "Fusionar cuentas" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Volver" })).toBeInTheDocument();
  });

  it("apila las acciones en viewports angostos y las alinea en fila desde sm", () => {
    render(<ConfirmDialog open title="T" onCancel={vi.fn()} onConfirm={vi.fn()} />);
    const acciones = screen.getByRole("button", { name: "Cancelar" }).parentElement;
    expect(acciones).toHaveClass("flex-col", "sm:flex-row");
  });
});
