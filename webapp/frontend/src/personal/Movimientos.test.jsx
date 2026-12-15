import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { ToastProvider } from "@/components/Toast";
import { restaurar } from "./movimientosHelpers";

vi.mock("@/lib/api", () => ({
  api: {
    modificarGasto: vi.fn(),
    eliminarGasto: vi.fn(),
    modificarCompartidoGasto: vi.fn(),
    restaurarGasto: vi.fn(),
    restaurarGastoTC: vi.fn(),
    restaurarMail: vi.fn(),
    listarPapelera: vi.fn(),
    listarGastos: vi.fn(),
    listarGastosTC: vi.fn(),
    listarMails: vi.fn(),
    modificarGastoTC: vi.fn(),
    eliminarGastoTC: vi.fn(),
    modificarMail: vi.fn(),
    modificarCompartidoMail: vi.fn(),
    eliminarMail: vi.fn(),
    categorias: vi.fn(),
    ledgerRelaciones: vi.fn(),
    mesesDisponibles: vi.fn(),
    buscarMovimientos: vi.fn(),
    misPagos: vi.fn(),
  },
}));

import { api } from "@/lib/api";
import MovimientosTab from "./Movimientos";
import { pagosFijosComoFilas } from "./movimientosHelpers";
import { MemoryRouter } from "react-router-dom";

const RELACIONES = [
  { user_id: "u-daniela", full_name: "Daniela", first_name: "Daniela" },
  { user_id: "u-bea", full_name: "Bea", first_name: "Bea" },
];

const MANUAL = {
  fila: "00000000-0000-0000-0000-000000000007", hoja: "GASTOS BOT", mes: "dic-26", fecha: "2026-12-04",
  descripcion: "Netflix", monto: 5000, categoria: "Entretenimiento",
  compartido_tipo: null, compartido_valor: null, compartido_con: null, en_cuotas: false,
};
const COMPARTIDO = {
  ...MANUAL, fila: "00000000-0000-0000-0000-000000000008", descripcion: "Verdulería", monto: 10000,
  // compartido_valor en pesos aunque el tipo sea % (30% de 10.000).
  compartido_tipo: "%", compartido_valor: 3000, compartido_con: "u-bea",
};
const TARJETA = {
  fila: "00000000-0000-0000-0000-000000000042", hoja: "GASTOS TC", mes: "dic-26", fecha: null, medio: "Visa BNA",
  descripcion: "MERPAGO*MICROTEATRO", monto: 14000, categoria: "Espectáculos",
  compartido_tipo: null, compartido_valor: null, compartido_con: null, en_cuotas: false,
};

function montar(filas) {
  api.buscarMovimientos.mockResolvedValue({ resultados: filas });
  render(<ToastProvider><MovimientosTab /></ToastProvider>);
}

async function abrir(user, descripcion) {
  await user.click(await screen.findByRole("button", { name: new RegExp(`^Editar ${descripcion}`) }));
  return screen.getByRole("dialog");
}

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  localStorage.setItem("fincheck-movimientos-mes", "dic-26");
  api.categorias.mockResolvedValue({ categorias: ["Entretenimiento", "Hogar", "Espectáculos"] });
  api.ledgerRelaciones.mockResolvedValue({ relaciones: RELACIONES });
  api.mesesDisponibles.mockResolvedValue({ meses: ["dic-26"] });
  for (const fn of ["modificarGasto", "modificarCompartidoGasto", "modificarGastoTC", "eliminarGasto", "restaurarGasto"]) {
    api[fn].mockResolvedValue({ ok: true });
  }
});

describe("Movimientos v3: lista", () => {
  it("abre en Todo, agrupa manuales por día y Tarjeta en un bloque por tarjeta", async () => {
    montar([MANUAL, TARJETA]);

    expect(await screen.findByRole("region", { name: "Viernes 4 dic" })).toBeInTheDocument();
    const bloque = screen.getByRole("region", { name: "Resumen Visa BNA" });
    expect(within(bloque).getByText("MERPAGO*MICROTEATRO")).toBeInTheDocument();
    expect(within(bloque).getByText(/1 consumo/)).toBeInTheDocument();
    expect(api.buscarMovimientos).toHaveBeenCalledWith({ mes: "dic-26", fuente: "todas" });
  });

  it("muestra cuánto es tuyo y cuánto de otros, y a quién le toca cada gasto compartido", async () => {
    montar([MANUAL, COMPARTIDO]);

    expect(await screen.findByText(/a Bea le toca \$\s?3\.000/)).toBeInTheDocument();
    const resumen = screen.getByText("Parte de otros").closest("div");
    expect(resumen).toHaveTextContent("3.000");
  });

  it("filtro Compartidos deja solo los compartidos", async () => {
    const user = userEvent.setup();
    montar([MANUAL, COMPARTIDO]);
    await screen.findByText("Netflix");

    await user.click(screen.getByRole("button", { name: "Compartidos" }));

    expect(screen.queryByText("Netflix")).not.toBeInTheDocument();
    expect(screen.getByText("Verdulería")).toBeInTheDocument();
  });
});

describe("Movimientos v3: panel de edición", () => {
  it("guarda varios campos juntos, acepta montos con miles y centavos", async () => {
    const user = userEvent.setup();
    montar([MANUAL]);
    const panel = await abrir(user, "Netflix");

    const monto = within(panel).getByLabelText("Monto");
    await user.clear(monto);
    await user.type(monto, "15.000,50");
    await user.click(within(panel).getByRole("button", { name: "Hogar" }));
    await user.click(within(panel).getByRole("button", { name: "Guardar" }));

    await waitFor(() => expect(api.modificarGasto).toHaveBeenCalledWith(MANUAL.fila, "monto", "15000.5"));
    expect(api.modificarGasto).toHaveBeenCalledWith(MANUAL.fila, "categoria", "Hogar");
    expect(api.modificarCompartidoGasto).not.toHaveBeenCalled();
  });

  it("Enter guarda y Deshacer vuelve atrás lo que se cambió", async () => {
    const user = userEvent.setup();
    montar([MANUAL]);
    const panel = await abrir(user, "Netflix");

    const descripcion = within(panel).getByLabelText("Descripción");
    await user.clear(descripcion);
    await user.type(descripcion, "Netflix familiar{Enter}");
    await waitFor(() => expect(api.modificarGasto).toHaveBeenCalledWith(MANUAL.fila, "descripcion", "Netflix familiar"));

    await user.click(await screen.findByRole("button", { name: "Deshacer" }));
    await waitFor(() => expect(api.modificarGasto).toHaveBeenLastCalledWith(MANUAL.fila, "descripcion", "Netflix"));
  });

  it("si falla a mitad, vuelve atrás lo aplicado y deja el panel abierto con el error", async () => {
    api.modificarGasto.mockImplementation((_id, campo) => (campo === "mes"
      ? Promise.reject(new Error("Ese periodo ya esta cerrado.")) : Promise.resolve({ ok: true })));
    const user = userEvent.setup();
    montar([MANUAL]);
    const panel = await abrir(user, "Netflix");

    await user.click(within(panel).getByRole("button", { name: "Hogar" }));
    await user.click(within(panel).getByRole("combobox", { name: "Mes" }));
    await user.click(await screen.findByRole("option", { name: "nov-26" }));
    await user.click(within(panel).getByRole("button", { name: "Guardar" }));

    expect(await within(panel).findByRole("alert")).toHaveTextContent("No se guardó ningún cambio");
    expect(api.modificarGasto).toHaveBeenCalledWith(MANUAL.fila, "categoria", "Hogar");
    expect(api.modificarGasto).toHaveBeenLastCalledWith(MANUAL.fila, "categoria", "Entretenimiento");
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("bajar el monto por debajo de la parte compartida ajusta el reparto antes", async () => {
    const user = userEvent.setup();
    montar([{ ...COMPARTIDO, compartido_tipo: "$", compartido_valor: 8000 }]);
    const panel = await abrir(user, "Verdulería");

    const monto = within(panel).getByLabelText("Monto");
    await user.clear(monto);
    await user.type(monto, "5000");
    const propio = within(panel).getByLabelText("Reparto propio");
    await user.clear(propio);
    await user.type(propio, "2000");
    await user.click(within(panel).getByRole("button", { name: "Guardar" }));

    await waitFor(() => expect(api.modificarGasto).toHaveBeenCalledWith(COMPARTIDO.fila, "monto", "5000"));
    const ordenCompartir = api.modificarCompartidoGasto.mock.invocationCallOrder[0];
    expect(ordenCompartir).toBeLessThan(api.modificarGasto.mock.invocationCallOrder[0]);
    expect(api.modificarCompartidoGasto).toHaveBeenCalledWith(COMPARTIDO.fila, {
      compartido: true, compartido_con: "u-bea", compartido_tipo: "$", compartido_valor: 2000,
    });
  });

  it("un monto no numérico no llega a la API", async () => {
    const user = userEvent.setup();
    montar([MANUAL]);
    const panel = await abrir(user, "Netflix");

    const monto = within(panel).getByLabelText("Monto");
    await user.clear(monto);
    await user.type(monto, "abc");
    await user.click(within(panel).getByRole("button", { name: "Guardar" }));

    expect(within(panel).getByRole("alert")).toHaveTextContent("Ingresá un monto");
    expect(api.modificarGasto).not.toHaveBeenCalled();
  });

  it("compartir desde Nadie usa 50% por defecto", async () => {
    const user = userEvent.setup();
    montar([MANUAL]);
    const panel = await abrir(user, "Netflix");

    await user.click(within(panel).getByRole("button", { name: "Daniela" }));
    expect(within(panel).getByText(/A Daniela le toca/)).toHaveTextContent("2.500");
    await user.click(within(panel).getByRole("button", { name: "Guardar" }));

    await waitFor(() => expect(api.modificarCompartidoGasto).toHaveBeenCalledWith(MANUAL.fila, {
      compartido: true, compartido_con: "u-daniela", compartido_tipo: "%", compartido_valor: 50,
    }));
  });

  it("conserva un reparto propio (30%) y permite pasarlo a monto fijo", async () => {
    const user = userEvent.setup();
    montar([COMPARTIDO]);
    const panel = await abrir(user, "Verdulería");

    const propio = within(panel).getByLabelText("Reparto propio");
    expect(propio).toHaveValue("30%");
    await user.clear(propio);
    await user.type(propio, "4.000");
    await user.click(within(panel).getByRole("button", { name: "Guardar" }));

    await waitFor(() => expect(api.modificarCompartidoGasto).toHaveBeenCalledWith(COMPARTIDO.fila, {
      compartido: true, compartido_con: "u-bea", compartido_tipo: "$", compartido_valor: 4000,
    }));
  });

  it("un porcentaje mayor a 100 no llega a la API", async () => {
    const user = userEvent.setup();
    montar([COMPARTIDO]);
    const panel = await abrir(user, "Verdulería");

    const propio = within(panel).getByLabelText("Reparto propio");
    await user.clear(propio);
    await user.type(propio, "150%");
    await user.click(within(panel).getByRole("button", { name: "Guardar" }));

    expect(within(panel).getByRole("alert")).toHaveTextContent("entre 0 y 100");
    expect(api.modificarCompartidoGasto).not.toHaveBeenCalled();
  });

  it("dejar de compartir eligiendo Nadie", async () => {
    const user = userEvent.setup();
    montar([COMPARTIDO]);
    const panel = await abrir(user, "Verdulería");

    await user.click(within(panel).getByRole("button", { name: "Nadie" }));
    await user.click(within(panel).getByRole("button", { name: "Guardar" }));

    await waitFor(() => expect(api.modificarCompartidoGasto).toHaveBeenCalledWith(COMPARTIDO.fila, { compartido: false }));
  });

  it("compartido sin con quién obliga a elegir antes de guardar (auditoría UX 3-oct-26)", async () => {
    const user = userEvent.setup();
    montar([{ ...COMPARTIDO, compartido_con: null }]);
    const panel = await abrir(user, "Verdulería");

    expect(within(panel).getByText(/no dice con quién/)).toBeInTheDocument();
    await user.click(within(panel).getByRole("button", { name: "Guardar" }));

    expect(within(panel).getByRole("alert")).toHaveTextContent("elegí con quién");
    expect(api.modificarCompartidoGasto).not.toHaveBeenCalled();
  });

  it("muestra la categoría actual aunque esté archivada", async () => {
    const user = userEvent.setup();
    montar([{ ...MANUAL, categoria: "Gimnasio" }]);
    const panel = await abrir(user, "Netflix");

    expect(within(panel).getByRole("button", { name: "Gimnasio (archivada)" })).toHaveAttribute("aria-pressed", "true");
  });

  it("en una carga manual se puede cambiar el día; en Tarjeta no", async () => {
    const user = userEvent.setup();
    montar([MANUAL, TARJETA]);
    let panel = await abrir(user, "Netflix");

    const dia = within(panel).getByLabelText("Día");
    await user.clear(dia);
    await user.type(dia, "2026-12-14");
    await user.click(within(panel).getByRole("button", { name: "Guardar" }));
    await waitFor(() => expect(api.modificarGasto).toHaveBeenCalledWith(MANUAL.fila, "fecha", "2026-12-14"));

    panel = await abrir(user, "MERPAGO\\*MICROTEATRO");
    expect(within(panel).queryByLabelText("Día")).not.toBeInTheDocument();
  });

  it("en una compra en cuotas el monto no se edita y avisa por qué", async () => {
    const user = userEvent.setup();
    montar([{ ...TARJETA, en_cuotas: true }]);
    const panel = await abrir(user, "MERPAGO\\*MICROTEATRO");

    expect(within(panel).getByLabelText("Monto")).toBeDisabled();
    expect(within(panel).getByText(/el monto sale del resumen/)).toBeInTheDocument();
  });

  it("un consumo de Tarjeta se comparte por el endpoint de compartido (bug real 23-nov-26)", async () => {
    const user = userEvent.setup();
    montar([TARJETA]);
    const panel = await abrir(user, "MERPAGO\\*MICROTEATRO");

    await user.click(within(panel).getByRole("button", { name: "Bea" }));
    await user.click(within(panel).getByRole("button", { name: "Guardar" }));

    await waitFor(() => expect(api.modificarCompartidoGasto).toHaveBeenCalledWith(TARJETA.fila, {
      compartido: true, compartido_con: "u-bea", compartido_tipo: "%", compartido_valor: 50,
    }));
  });

  it("eliminar deja Deshacer, que lo restaura", async () => {
    const user = userEvent.setup();
    montar([MANUAL]);
    const panel = await abrir(user, "Netflix");

    await user.click(within(panel).getByRole("button", { name: "Eliminar" }));
    await waitFor(() => expect(api.eliminarGasto).toHaveBeenCalledWith(MANUAL.fila));
    await user.click(await screen.findByRole("button", { name: "Deshacer" }));

    await waitFor(() => expect(api.restaurarGasto).toHaveBeenCalledWith(MANUAL.fila));
  });
});

describe("Movimientos v3: selección múltiple", () => {
  it("pone la misma categoría a varios de una vez", async () => {
    const user = userEvent.setup();
    montar([MANUAL, COMPARTIDO]);
    await screen.findByText("Netflix");

    await user.click(screen.getByRole("button", { name: "Seleccionar varios" }));
    await user.click(screen.getByRole("button", { name: /^Seleccionar Netflix/ }));
    await user.click(screen.getByRole("button", { name: /^Seleccionar Verdulería/ }));
    await user.click(within(screen.getByRole("group", { name: "Poner categoría" })).getByRole("button", { name: "Hogar" }));

    await waitFor(() => expect(api.modificarGasto).toHaveBeenCalledTimes(2));
    expect(api.modificarGasto).toHaveBeenCalledWith(MANUAL.fila, "categoria", "Hogar");
    expect(api.modificarGasto).toHaveBeenCalledWith(COMPARTIDO.fila, "categoria", "Hogar");
  });
});

describe("restaurar -- routea Papelera por hoja/banco (Fase 2, ago-18)", () => {
  it("Manual -> restaurarGasto", () => {
    restaurar({ hoja: "GASTOS BOT", fila: "id-7" });
    expect(api.restaurarGasto).toHaveBeenCalledWith("id-7");
  });

  it("Tarjeta -> restaurarGastoTC", () => {
    restaurar({ hoja: "GASTOS TC", fila: "id-50" });
    expect(api.restaurarGastoTC).toHaveBeenCalledWith("id-50");
  });

  it("Mails -> restaurarMail con el banco de la fila", () => {
    restaurar({ hoja: "MAILS_BNA", banco: "BNA", fila: "id-2" });
    restaurar({ hoja: "MAILS_SANTANDER", banco: "SANTANDER", fila: "id-3" });
    expect(api.restaurarMail).toHaveBeenCalledWith("BNA", "id-2");
    expect(api.restaurarMail).toHaveBeenCalledWith("SANTANDER", "id-3");
  });
});

describe("Movimientos: Papelera", () => {
  async function abrirPapelera(user, filas) {
    api.listarPapelera.mockResolvedValue(filas);
    montar([]);
    await user.click(await screen.findByRole("button", { name: "Ver papelera" }));
  }

  it("separa los mails reemplazados por el resumen de lo eliminado de verdad (24-nov-26)", async () => {
    const user = userEvent.setup();
    await abrirPapelera(user, [
      { fila: "tx-1", hoja: "MAILS_BNA", banco: "BNA", descripcion: "NETFLIX.COM", monto: 19999,
        categoria: "Servicios digitales", eliminado_en: "22/11/2026 18:02", reemplazado_por_resumen: true },
      { fila: "tx-2", hoja: "MAILS_BNA", banco: "BNA", descripcion: "EMOVA SUBTE", monto: 1913,
        categoria: "Transportes", eliminado_en: "25/10/2026 12:00", reemplazado_por_resumen: false },
    ]);

    expect(await screen.findByText("EMOVA SUBTE")).toBeInTheDocument();
    expect(screen.getByText("1 movimiento")).toBeInTheDocument();
    const seccion = screen.getByText("Reemplazados por el resumen (1)").closest("details");
    expect(within(seccion).getByText("NETFLIX.COM")).toBeInTheDocument();
    // 29-nov-26: restaurar un reemplazado duplicaba el gasto; ya no se ofrece.
    expect(within(seccion).queryByRole("button", { name: "Restaurar" })).not.toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Restaurar" })).toHaveLength(1);
  });

  it("sin eliminados reales dice 'No hay nada eliminado' aunque haya reemplazados", async () => {
    const user = userEvent.setup();
    await abrirPapelera(user, [
      { fila: "tx-1", hoja: "MAILS_BNA", banco: "BNA", descripcion: "NETFLIX.COM", monto: 19999,
        categoria: "Servicios digitales", eliminado_en: "22/11/2026 18:02", reemplazado_por_resumen: true },
    ]);

    expect(await screen.findByText("No hay nada eliminado.")).toBeInTheDocument();
  });

  it("no deja buscar en todo el historial mientras se ve Papelera (auditoría 16-sep-26)", async () => {
    const user = userEvent.setup();
    await abrirPapelera(user, []);

    await user.click(screen.getByRole("button", { name: "Buscar" }));
    await user.type(screen.getByLabelText("Filtrar por descripción o categoría"), "kiosco");

    expect(screen.getByRole("button", { name: "Buscar en todo" })).toBeDisabled();
  });
});

describe("Movimientos: error de carga no se confunde con 'Sin movimientos' (auditoría 11-oct-26)", () => {
  it("anuncia el error y 'Reintentar' vuelve a pedir lo mismo", async () => {
    api.buscarMovimientos.mockRejectedValueOnce(new Error("No se pudo conectar."));
    api.buscarMovimientos.mockResolvedValueOnce({ resultados: [] });
    const user = userEvent.setup();
    render(<ToastProvider><MovimientosTab /></ToastProvider>);

    expect(await screen.findByRole("alert")).toHaveTextContent("No se pudo conectar.");
    expect(screen.queryByText("Sin movimientos")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Reintentar" }));

    await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());
    expect(screen.getByText("Sin movimientos")).toBeInTheDocument();
  });
});

describe("Movimientos: drill-down de categoría desde Dashboard pide filtro exacto (bug real 26-oct-26)", () => {
  it("pide categoria exacta, no texto libre", async () => {
    localStorage.setItem("fincheck-movimientos-busqueda", "Hogar");
    localStorage.setItem("fincheck-movimientos-categoria-auto", "1");
    montar([]);

    await waitFor(() => expect(api.buscarMovimientos).toHaveBeenCalledWith({ categoria: "Hogar", fuente: "todas" }));
    expect(localStorage.getItem("fincheck-movimientos-categoria-auto")).toBeNull();
  });
});


describe("Movs - Fijos (pagos de gastos fijos de Mis Pagos, 10-dic-26)", () => {
  const ESTADO = {
    conceptos: {
      expensas: { label: "Expensas", tarjeta: false, pagos: [
        { id: "p1", fecha: "2026-12-10", monto: 308514, nota: "Vinculado: CONS DE PROP FICCION 1000" }] },
      Visa: { label: "Visa", tarjeta: true, pagos: [{ id: "p2", fecha: "2026-12-02", monto: 1458617, nota: "" }] },
    },
  };

  it("lista los pagos de gastos fijos pero no el de las tarjetas", () => {
    expect(pagosFijosComoFilas(ESTADO)).toEqual([{
      fila: "fijo-p1", hoja: "MIS PAGOS", fijo: true, descripcion: "Expensas", categoria: "Gasto fijo",
      monto: 308514, fecha: "2026-12-10", nota: "Vinculado: CONS DE PROP FICCION 1000",
    }]);
  });

  it("el filtro Fijos muestra las expensas pagadas con link a Mis Pagos", async () => {
    api.categorias.mockResolvedValue({ categorias: [] });
    api.ledgerRelaciones.mockResolvedValue({ relaciones: [] });
    api.mesesDisponibles.mockResolvedValue({ meses: [] });
    api.buscarMovimientos.mockResolvedValue({ resultados: [] });
    api.misPagos.mockResolvedValue(ESTADO);
    render(<MemoryRouter><ToastProvider><MovimientosTab /></ToastProvider></MemoryRouter>);

    await userEvent.click(await screen.findByRole("button", { name: "Fijos" }));

    const link = await screen.findByRole("link", { name: /Expensas, .*pagado en Mis Pagos/ });
    expect(link).toHaveAttribute("href", "/pagos");
    expect(screen.queryByText("Visa")).not.toBeInTheDocument();
    // Solo lectura: sin "Seleccionar varios" (11-dic-26, auditoría UX).
    expect(screen.queryByRole("button", { name: "Seleccionar varios" })).not.toBeInTheDocument();
  });
});
