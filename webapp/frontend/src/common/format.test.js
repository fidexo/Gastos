import { describe, it, expect } from "vitest";
import { parseMontoArg } from "./format";

describe("parseMontoArg (auditoría UX 20-sep-26, hallazgo real)", () => {
  it("interpreta un solo punto con 3 dígitos finales como separador de miles", () => {
    expect(parseMontoArg("15.000")).toBe(15000);
    expect(parseMontoArg("858.249")).toBe(858249);
  });

  it("interpreta más de un separador como miles, sin importar el largo del último grupo", () => {
    expect(parseMontoArg("2.083.590")).toBe(2083590);
  });

  it("interpreta un separador con 1-2 dígitos finales como decimal", () => {
    expect(parseMontoArg("1500.5")).toBe(1500.5);
    expect(parseMontoArg("15,50")).toBe(15.5);
  });

  it("con punto y coma juntos, el último que aparece es el decimal (revisión de auditor, 21-sep-26)", () => {
    expect(parseMontoArg("1.234,56")).toBe(1234.56);
    expect(parseMontoArg("1,234.56")).toBe(1234.56);
  });

  it("sin separadores, deja el número tal cual", () => {
    expect(parseMontoArg("15000")).toBe(15000);
  });

  it("vacío o inválido da NaN, no un número silenciosamente incorrecto", () => {
    expect(Number.isNaN(parseMontoArg(""))).toBe(true);
    expect(Number.isNaN(parseMontoArg("abc"))).toBe(true);
  });
});
