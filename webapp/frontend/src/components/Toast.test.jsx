import { describe, it, expect } from "vitest";
import { render, screen } from "@testing-library/react";
import { ToastProvider } from "./Toast";
import { useToast } from "./toast-context";

function Disparador({ mensaje, tipo }) {
  const toast = useToast();
  toast(mensaje, tipo);
  return null;
}

// Hallazgo real (auditoría 25-oct-26): error/warning usaban role="status"
// (polite) -- un lector de pantalla podía no anunciarlos nunca antes de
// que el toast se auto-cerrara a los 3.2s. role="alert" (assertive)
// interrumpe y sí se anuncia.
describe("Toast -- role por tipo", () => {
  it("error usa role=alert", () => {
    render(<ToastProvider><Disparador mensaje="Algo falló" tipo="error" /></ToastProvider>);
    expect(screen.getByRole("alert")).toHaveTextContent("Algo falló");
  });

  it("warning usa role=alert", () => {
    render(<ToastProvider><Disparador mensaje="Ojo con esto" tipo="warning" /></ToastProvider>);
    expect(screen.getByRole("alert")).toHaveTextContent("Ojo con esto");
  });

  it("success usa role=status (no interrumpe)", () => {
    render(<ToastProvider><Disparador mensaje="Listo" tipo="success" /></ToastProvider>);
    expect(screen.getByRole("status")).toHaveTextContent("Listo");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});
