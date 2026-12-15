import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { ToastProvider } from "@/components/Toast";
import { api } from "@/lib/api";
import DiccionarioTab from "./Diccionario";

vi.mock("@/lib/api", () => ({
  api: {
    categorias: vi.fn(),
    listarDiccionario: vi.fn(),
    agregarPalabra: vi.fn(),
    modificarPalabra: vi.fn(),
    eliminarPalabra: vi.fn(),
    restaurarPalabra: vi.fn(),
  },
}));

const palabras = [
  { palabra: "farmacity", categoria: "Farmacia", veces_usada: 3 },
  { palabra: "ibuprofeno", categoria: "Farmacia", veces_usada: 1 },
  { palabra: "coto", categoria: "Supermercado", veces_usada: 8 },
];

function renderDiccionario() {
  return render(
    <ToastProvider>
      <DiccionarioTab />
    </ToastProvider>,
  );
}

describe("DiccionarioTab", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.categorias.mockResolvedValue({ categorias: ["Farmacia", "Supermercado", "Transporte"] });
    api.listarDiccionario.mockResolvedValue(palabras);
    api.modificarPalabra.mockResolvedValue({ ok: true });
    api.eliminarPalabra.mockResolvedValue({ ok: true });
    api.agregarPalabra.mockResolvedValue({ ok: true });
    api.restaurarPalabra.mockResolvedValue({ ok: true });
  });

  it("muestra categorías con la cantidad de palabras, incluidas las vacías", async () => {
    renderDiccionario();

    expect(await screen.findByRole("button", { name: /Farmacia 2 palabras/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Supermercado 1 palabra/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Transporte 0 palabras/ })).toBeInTheDocument();
    expect(screen.queryByText("farmacity")).not.toBeInTheDocument();
  });

  it("si falla la carga deja de decir Cargando y permite reintentar", async () => {
    api.listarDiccionario
      .mockRejectedValueOnce(new Error("sin conexión"))
      .mockResolvedValueOnce(palabras);
    const user = userEvent.setup();
    renderDiccionario();

    expect(await screen.findByText("No se pudo cargar el diccionario")).toBeInTheDocument();
    expect(screen.queryByText("Cargando...")).not.toBeInTheDocument();
    // role="alert", no "status" (hallazgo real, auditoría 25-oct-26): un
    // error de carga debe interrumpir a un lector de pantalla, no quedar
    // como aviso "polite" que puede perderse.
    const aviso = screen.getByRole("alert");
    expect(aviso).toHaveTextContent("Error al cargar: sin conexión");

    await user.click(screen.getByRole("button", { name: "Reintentar" }));

    expect(await screen.findByText(/3 palabras en 3 categorías/)).toBeInTheDocument();
    expect(screen.queryByText(/Error al cargar/)).not.toBeInTheDocument();
  });

  it("al reintentar, si vuelve a fallar, lleva el foco al aviso de error", async () => {
    api.listarDiccionario
      .mockRejectedValueOnce(new Error("sin conexión"))
      .mockRejectedValueOnce(new Error("sigue sin conexión"));
    const user = userEvent.setup();
    renderDiccionario();

    await screen.findByText("No se pudo cargar el diccionario");
    await user.click(screen.getByRole("button", { name: "Reintentar" }));

    const aviso = await screen.findByRole("alert");
    expect(aviso).toHaveTextContent("sigue sin conexión");
    await waitFor(() => expect(aviso).toHaveFocus());
  });

  it("entra al detalle de una categoría y muestra sólo sus palabras", async () => {
    const user = userEvent.setup();
    renderDiccionario();

    await user.click(await screen.findByRole("button", { name: /Farmacia 2 palabras/ }));

    // CardTitle es un <div> sin rol semántico de heading -- confirmar el
    // título por su texto acompañante en vez de por rol.
    expect(screen.getByText("2 palabras en esta categoría")).toBeInTheDocument();
    expect(screen.getByText("farmacity")).toBeInTheDocument();
    expect(screen.getByText("ibuprofeno")).toBeInTheDocument();
    expect(screen.queryByText("coto")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Volver a categorías" })).toBeInTheDocument();
  });

  it("mantiene las acciones de cambiar categoría y eliminar una palabra", async () => {
    const user = userEvent.setup();
    renderDiccionario();

    await user.click(await screen.findByRole("button", { name: /Farmacia 2 palabras/ }));
    // Primer click convierte la etiqueta en un <Select> (cerrado); hace
    // falta un segundo click sobre el trigger para abrirlo y ver las opciones.
    await user.click(screen.getAllByRole("button", { name: "Farmacia" })[0]);
    await user.click(screen.getByRole("combobox", { name: "Cambiar categoría de farmacity" }));
    await user.click(screen.getByRole("option", { name: "Supermercado" }));
    await waitFor(() => expect(api.modificarPalabra).toHaveBeenCalledWith("farmacity", "Supermercado"));

    await user.click(screen.getByRole("button", { name: "Eliminar ibuprofeno" }));
    expect(screen.getByText('¿Eliminar "ibuprofeno" del diccionario?')).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Eliminar" }));
    await waitFor(() => expect(api.eliminarPalabra).toHaveBeenCalledWith("ibuprofeno"));
    expect(api.listarDiccionario.mock.calls.length).toBeGreaterThanOrEqual(3);
  });

  it("cancelar el Select de categoría sin elegir no deja la fila trabada (hallazgo real)", async () => {
    const user = userEvent.setup();
    renderDiccionario();

    await user.click(await screen.findByRole("button", { name: /Farmacia 2 palabras/ }));
    await user.click(screen.getAllByRole("button", { name: "Farmacia" })[0]);
    const combobox = screen.getByRole("combobox", { name: "Cambiar categoría de farmacity" });
    await user.click(combobox); // abre el dropdown
    expect(await screen.findByRole("option", { name: "Supermercado" })).toBeInTheDocument();

    await user.keyboard("{Escape}"); // cierra sin elegir

    await waitFor(() => expect(
      screen.queryByRole("combobox", { name: "Cambiar categoría de farmacity" }),
    ).not.toBeInTheDocument());
    // Volvió a ser el pill de categoría (no quedó trabada mostrando el
    // <Select> crudo) -- las dos filas de Farmacia (farmacity e
    // ibuprofeno) muestran el mismo botón otra vez.
    expect(screen.getAllByRole("button", { name: "Farmacia" })).toHaveLength(2);
    expect(api.modificarPalabra).not.toHaveBeenCalled();
  });

  it("eliminar una palabra ofrece Deshacer, que la restaura (hallazgo real)", async () => {
    const user = userEvent.setup();
    renderDiccionario();

    await user.click(await screen.findByRole("button", { name: /Farmacia 2 palabras/ }));
    await user.click(screen.getByRole("button", { name: "Eliminar ibuprofeno" }));
    await user.click(screen.getByRole("button", { name: "Eliminar" }));
    await waitFor(() => expect(api.eliminarPalabra).toHaveBeenCalledWith("ibuprofeno"));

    await user.click(await screen.findByRole("button", { name: "Deshacer" }));

    await waitFor(() => expect(api.restaurarPalabra).toHaveBeenCalledWith("ibuprofeno"));
    expect(await screen.findByText('"ibuprofeno" restaurada.')).toBeInTheDocument();
  });

  it("tras cambiar categoría avisa y lleva el foco a la lista (la fila desaparece)", async () => {
    const user = userEvent.setup();
    renderDiccionario();

    await user.click(await screen.findByRole("button", { name: /Farmacia 2 palabras/ }));
    await user.click(screen.getAllByRole("button", { name: "Farmacia" })[0]);
    await user.click(screen.getByRole("combobox", { name: "Cambiar categoría de farmacity" }));
    await user.click(screen.getByRole("option", { name: "Supermercado" }));

    expect(await screen.findByText('"farmacity" ahora está en Supermercado.')).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("region", { name: "Palabras de Farmacia" })).toHaveFocus());
  });

  it("la región con foco programático tiene indicador visible (focus-visible ring)", async () => {
    const user = userEvent.setup();
    renderDiccionario();
    await user.click(await screen.findByRole("button", { name: /Farmacia 2 palabras/ }));

    expect(screen.getByRole("region", { name: "Palabras de Farmacia" }).className).toMatch(/focus-visible:ring/);
  });

  it("una recarga vieja que llega tarde no pisa la lista nueva (eliminar + Deshacer)", async () => {
    const user = userEvent.setup();
    renderDiccionario();
    await user.click(await screen.findByRole("button", { name: /Farmacia 2 palabras/ }));

    let resolverVieja;
    api.listarDiccionario
      .mockImplementationOnce(() => new Promise((res) => { resolverVieja = res; })) // tras eliminar
      .mockResolvedValueOnce(palabras); // tras Deshacer
    await user.click(screen.getByRole("button", { name: "Eliminar ibuprofeno" }));
    await user.click(screen.getByRole("button", { name: "Eliminar" }));
    await user.click(await screen.findByRole("button", { name: "Deshacer" }));
    await waitFor(() => expect(api.restaurarPalabra).toHaveBeenCalled());
    await waitFor(() => expect(api.listarDiccionario).toHaveBeenCalledTimes(3));

    resolverVieja(palabras.filter((p) => p.palabra !== "ibuprofeno"));
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.getByText("ibuprofeno")).toBeInTheDocument();
  });

  it("agregar palabra: popover con éxito in-place, sin Toast, y se cierra solo", async () => {
    const user = userEvent.setup();
    renderDiccionario();

    await user.click(await screen.findByRole("button", { name: /Farmacia 2 palabras/ }));
    await user.click(screen.getByRole("button", { name: "Agregar palabra" }));

    const input = screen.getByPlaceholderText("ej. farmacity");
    await user.type(input, "genérico");
    await user.click(screen.getByRole("button", { name: "Confirmar palabra" }));

    await waitFor(() => expect(api.agregarPalabra).toHaveBeenCalledWith("genérico", "Farmacia"));
    expect(await screen.findByText("Agregada")).toBeInTheDocument();
    // Sin Toast redundante: la confirmación es la animación in-place.
    expect(screen.queryByText(/agregada\./i)).not.toBeInTheDocument();

    await waitFor(() => expect(screen.queryByPlaceholderText("ej. farmacity")).not.toBeInTheDocument(), { timeout: 2000 });
  });

  // Hallazgo real, auditoría UX 16-oct-26: antes mostraba el detail entero
  // serializado en JSON (la lista completa de categorías válidas del
  // backend) en vez de una explicación. El contrato ya existe en
  // CargarGasto.jsx -- acá solo falta leer `e.detail.mensaje`.
  it("agregar palabra a categoría archivada: toast con el mensaje, no el JSON crudo", async () => {
    const user = userEvent.setup();
    api.agregarPalabra.mockRejectedValueOnce(Object.assign(new Error('{"error":"categoria_archivada"}'), {
      status: 422,
      detail: { error: "categoria_archivada", categoria: "Farmacia", mensaje: "La categoría 'Farmacia' está archivada." },
    }));
    renderDiccionario();

    await user.click(await screen.findByRole("button", { name: /Farmacia 2 palabras/ }));
    await user.click(screen.getByRole("button", { name: "Agregar palabra" }));
    await user.type(screen.getByPlaceholderText("ej. farmacity"), "genérico");
    await user.click(screen.getByRole("button", { name: "Confirmar palabra" }));

    expect(await screen.findByText("La categoría 'Farmacia' está archivada.")).toBeInTheDocument();
  });

  // Síntesis de auditorías 3-nov-26: agregar una palabra que ya está en otra
  // categoría la movía en silencio. Ahora avisa y mover es explícito.
  it("agregar palabra que está en otra categoría: avisa y solo la mueve si se confirma", async () => {
    const user = userEvent.setup();
    api.agregarPalabra.mockRejectedValueOnce(Object.assign(new Error("conflicto"), {
      status: 409,
      detail: { error: "palabra_en_otra_categoria", palabra: "coto", categoria_actual: "Supermercado" },
    }));
    renderDiccionario();

    await user.click(await screen.findByRole("button", { name: /Farmacia 2 palabras/ }));
    await user.click(screen.getByRole("button", { name: "Agregar palabra" }));
    await user.type(screen.getByPlaceholderText("ej. farmacity"), "coto");
    await user.click(screen.getByRole("button", { name: "Confirmar palabra" }));

    expect(await screen.findByText('"coto" ya está en Supermercado.')).toBeInTheDocument();
    expect(api.modificarPalabra).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Mover a Farmacia" }));
    await waitFor(() => expect(api.modificarPalabra).toHaveBeenCalledWith("coto", "Farmacia"));
  });
});

// Condición de carrera real (code review de Codex, post-deploy): cerrar y
// reabrir el popover mientras el setTimeout de éxito de un agregar()
// anterior no disparó todavía pisaba la instancia nueva (la cerraba sola y
// borraba lo que el usuario ya había tecleado). agregarReqRef invalida el
// callback viejo -- se prueba con fake timers, mismo patrón que
// Registros.test.jsx::MovimientoPendienteRow.
describe("DiccionarioTab: agregar palabra, cierre/reapertura durante el timeout de éxito", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.useFakeTimers({ shouldAdvanceTime: true });
    api.categorias.mockResolvedValue({ categorias: ["Farmacia", "Supermercado", "Transporte"] });
    api.listarDiccionario.mockResolvedValue(palabras);
    api.agregarPalabra.mockResolvedValue({ ok: true });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("reabrir antes de los 900ms no cierra la instancia nueva ni borra lo tecleado", async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderDiccionario();

    await user.click(await screen.findByRole("button", { name: /Farmacia 2 palabras/ }));
    await user.click(screen.getByRole("button", { name: "Agregar palabra" }));
    await user.type(screen.getByPlaceholderText("ej. farmacity"), "primera");
    await user.click(screen.getByRole("button", { name: "Confirmar palabra" }));
    expect(await screen.findByText("Agregada")).toBeInTheDocument();

    // Cierra (trigger toggle) y reabre ANTES de que el timeout de 900ms dispare.
    await user.click(screen.getByRole("button", { name: "Agregar palabra" }));
    await user.click(screen.getByRole("button", { name: "Agregar palabra" }));
    await user.type(screen.getByPlaceholderText("ej. farmacity"), "segunda");

    await vi.advanceTimersByTimeAsync(1000);

    expect(screen.getByPlaceholderText("ej. farmacity")).toHaveValue("segunda");
    expect(api.agregarPalabra).toHaveBeenCalledTimes(1); // el segundo intento nunca se confirmó
  });
});

// Hallazgo de auditoría (24-sep-26): "Deshacer" es la ÚNICA forma de
// recuperar una palabra borrada, y vivía en un toast que se auto-cerraba a
// los 3.2s sin importar que el usuario lo estuviera mirando o apuntando --
// crítico para navegación por teclado/lectores de pantalla. Fix en
// components/Toast.jsx: pausar el timer en hover/focus, reiniciarlo completo
// al salir.
describe("DiccionarioTab: el toast de Deshacer no se autocierra mientras se lo mira", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.useFakeTimers({ shouldAdvanceTime: true });
    api.categorias.mockResolvedValue({ categorias: ["Farmacia", "Supermercado", "Transporte"] });
    api.listarDiccionario.mockResolvedValue(palabras);
    api.eliminarPalabra.mockResolvedValue({ ok: true });
    api.restaurarPalabra.mockResolvedValue({ ok: true });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  const eliminarIbuprofenoYObtenerDeshacer = async (user) => {
    await user.click(await screen.findByRole("button", { name: /Farmacia 2 palabras/ }));
    await user.click(screen.getByRole("button", { name: "Eliminar ibuprofeno" }));
    await user.click(screen.getByRole("button", { name: "Eliminar" }));
    return screen.findByRole("button", { name: "Deshacer" });
  };

  it("con el mouse encima, sobrevive mucho más de los 3.2s normales", async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderDiccionario();
    const deshacer = await eliminarIbuprofenoYObtenerDeshacer(user);

    await user.hover(deshacer);
    await vi.advanceTimersByTimeAsync(5000);

    expect(screen.getByRole("button", { name: "Deshacer" })).toBeInTheDocument();
  });

  it("al sacar el mouse, se cierra recién después de un ciclo completo nuevo", async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderDiccionario();
    const deshacer = await eliminarIbuprofenoYObtenerDeshacer(user);

    await user.hover(deshacer);
    await vi.advanceTimersByTimeAsync(5000);
    await user.unhover(deshacer);
    await vi.advanceTimersByTimeAsync(3400); // 3200 de duración + 180 de animación de salida

    expect(screen.queryByRole("button", { name: "Deshacer" })).not.toBeInTheDocument();
  });

  it("con foco de teclado en la acción, tampoco se autocierra", async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderDiccionario();
    const deshacer = await eliminarIbuprofenoYObtenerDeshacer(user);

    deshacer.focus();
    await vi.advanceTimersByTimeAsync(5000);

    expect(screen.getByRole("button", { name: "Deshacer" })).toBeInTheDocument();
  });
});
