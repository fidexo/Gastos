import { afterEach, beforeEach, describe, it, expect, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ToastProvider } from "@/components/Toast";
import { MisPagosCard, CargarManualCard, PagosWorkspace } from "./Pagos";

vi.mock("@/lib/api", () => ({
  api: {
    misPagos: vi.fn(),
    registrarMiPago: vi.fn(),
    estadoCargaManual: vi.fn(), cargarManual: vi.fn(), conceptosCarga: vi.fn(),
    crearConceptoCarga: vi.fn(), editarConceptoCarga: vi.fn(), archivarConceptoCarga: vi.fn(),
    // DeshacerCard (18-sep-26, hallazgo real: montada acá para poder
    // corregir un pago mal cargado).
    listarCambios: vi.fn().mockResolvedValue([]), deshacer: vi.fn(),
  },
  esRespuestaStale: vi.fn(() => false),
}));
import { api, esRespuestaStale } from "@/lib/api";

const ESTADO = {
  pagado_total: 0, corresponde_total: 4148453, pct: 0,
  conceptos: {
    Visa: { pagado: 0, corresponde: 1111222, cubierto: false },
  },
};

// Rediseño D (12-dic-26): "Marcar pagado", editar y archivar viven en el
// panel que se abre al tocar el nombre del concepto.
async function abrirPanel(user, nombre) {
  await user.click(await screen.findByRole("button", { name: new RegExp(`^${nombre}`) }));
}

describe("MisPagosCard: excedente pagado de más (18-sep-26, hallazgo real)", () => {
  it("muestra el excedente en el total y en la fila cuando se pagó de más", async () => {
    api.misPagos.mockResolvedValue({
      pagado_total: 4147937, corresponde_total: 4119826, pct: 101,
      conceptos: {
        Visa: { pagado: 1404608, corresponde: 1376497, cubierto: true },
        Master: { pagado: 1269518, corresponde: 1269518, cubierto: true },
      },
    });

    render(<ToastProvider><MisPagosCard mes="sep-26" /></ToastProvider>);

    // Total: $4.147.937 - $4.119.826 = $28.111 de más.
    expect(await screen.findByText("$ 28.111 de más")).toBeInTheDocument();
    // Visa: $1.404.608 - $1.376.497 = $28.111 de más, en su propia fila
    // (dentro de "Fijos pagados", plegado).
    await userEvent.click(screen.getByRole("button", { name: /Fijos pagados/ }));
    expect(screen.getByText("(+$ 28.111)")).toBeInTheDocument();
    // Master está exactamente cubierto -- sin nota de excedente en su fila.
    const filaMaster = screen.getByText("Master").closest("button");
    expect(filaMaster).not.toHaveTextContent("de más");
  });
});

describe("MisPagosCard: dato stale bloquea 'Marcar pagado' (auditoría cruzada 21-sep-26, hallazgo real)", () => {
  afterEach(() => { esRespuestaStale.mockReturnValue(false); });

  it("avisa y deshabilita 'Marcar pagado' cuando la respuesta viene de la cache por un 429/5xx", async () => {
    api.misPagos.mockResolvedValue(ESTADO);
    esRespuestaStale.mockReturnValue(true);

    render(<ToastProvider><MisPagosCard mes="sep-26" /></ToastProvider>);

    expect(await screen.findByText(/No se pudo actualizar\. Mostrando el último dato disponible\./))
      .toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Marcar Visa como pagado" })).toBeDisabled();
    await abrirPanel(userEvent, "Visa");
    expect(screen.getByRole("button", { name: "Marcar pagado" })).toBeDisabled();
  });
});

describe("MisPagosCard: refresh fallido tras pagar bloquea un segundo pago (auditoría 11-oct-26, hallazgo Alta)", () => {
  it("si el refresh posterior a 'Marcar pagado' falla, deshabilita el botón en vez de dejarlo repetible con el saldo viejo", async () => {
    api.misPagos.mockResolvedValueOnce(ESTADO);
    api.registrarMiPago.mockResolvedValue({ insertado: true });
    api.misPagos.mockRejectedValueOnce(new Error("502"));
    const user = userEvent.setup();

    render(<ToastProvider><MisPagosCard mes="sep-26" /></ToastProvider>);

    await abrirPanel(user, "Visa");
    await user.click(screen.getByRole("button", { name: "Marcar pagado" }));
    await user.click(screen.getByRole("button", { name: "Guardar" }));

    // El refresh post-pago falló: la pantalla sigue mostrando el saldo
    // VIEJO (Visa como no pagada) -- sin esto, "Marcar pagado" seguía
    // habilitado y un segundo click armaba un pago duplicado con otra
    // clave de idempotencia.
    await screen.findByText(/No se pudo actualizar/);
    expect(screen.getByRole("button", { name: "Marcar pagado" })).toBeDisabled();
  });
});

describe("MarcarPagadoForm: precarga el restante (1-sep-26, pedido de Martin)", () => {
  it("precarga el monto con lo que falta pagar, sin que el usuario lo tipee", async () => {
    api.misPagos.mockResolvedValue(ESTADO);
    render(<ToastProvider><MisPagosCard mes="sep-26" /></ToastProvider>);

    await abrirPanel(userEvent, "Visa");
    await userEvent.click(screen.getByRole("button", { name: "Marcar pagado" }));

    const input = screen.getByLabelText("Monto");
    expect(input).toHaveValue("1111222");
  });

  it("guardar sin tocar nada registra el pago por el total restante", async () => {
    api.misPagos.mockResolvedValue(ESTADO);
    api.registrarMiPago.mockResolvedValue({});
    render(<ToastProvider><MisPagosCard mes="sep-26" /></ToastProvider>);

    await abrirPanel(userEvent, "Visa");
    await userEvent.click(screen.getByRole("button", { name: "Marcar pagado" }));
    await userEvent.click(screen.getByRole("button", { name: "Guardar" }));

    expect(api.registrarMiPago).toHaveBeenCalledWith(
      expect.objectContaining({ mes: "sep-26", concepto: "Visa", monto: "1111222" }));
  });

  it("un concepto ya parcialmente pagado precarga solo el saldo pendiente", async () => {
    api.misPagos.mockResolvedValue({
      ...ESTADO,
      conceptos: { Visa: { pagado: 111222, corresponde: 1111222, cubierto: false } },
    });
    render(<ToastProvider><MisPagosCard mes="sep-26" /></ToastProvider>);

    await abrirPanel(userEvent, "Visa");
    await userEvent.click(screen.getByRole("button", { name: "Marcar pagado" }));

    expect(screen.getByLabelText("Monto")).toHaveValue("1000000");
  });
});

describe("MarcarPagadoForm: estados durante el POST (14-sep-26, auditoría cruzada)", () => {
  it("Cancelar queda deshabilitado mientras el pago está en vuelo", async () => {
    api.misPagos.mockResolvedValue(ESTADO);
    let resolverPago;
    api.registrarMiPago.mockImplementation(() => new Promise((resolve) => { resolverPago = resolve; }));
    const user = userEvent.setup();
    render(<ToastProvider><MisPagosCard mes="sep-26" /></ToastProvider>);

    await abrirPanel(user, "Visa");
    await user.click(screen.getByRole("button", { name: "Marcar pagado" }));
    await user.click(screen.getByRole("button", { name: "Guardar" }));

    expect(screen.getByRole("button", { name: "Cancelar" })).toBeDisabled();
    resolverPago({});
  });

  it("el error de guardar se anuncia con role alert", async () => {
    api.misPagos.mockResolvedValue(ESTADO);
    api.registrarMiPago.mockRejectedValue(new Error("Postgres caído"));
    const user = userEvent.setup();
    render(<ToastProvider><MisPagosCard mes="sep-26" /></ToastProvider>);

    await abrirPanel(user, "Visa");
    await user.click(screen.getByRole("button", { name: "Marcar pagado" }));
    await user.click(screen.getByRole("button", { name: "Guardar" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Postgres caído");
  });
});

describe("MisPagosCard: no pisa el mes vigente con una respuesta vieja (code review, 4-sep-26)", () => {
  it("cambiar de mes rápido y que la respuesta del mes anterior llegue tarde no lo deja pisar el vigente", async () => {
    const resolvers = {};
    api.misPagos.mockImplementation((mes) => new Promise((resolve) => { resolvers[mes] = resolve; }));

    const { rerender } = render(<ToastProvider><MisPagosCard mes="sep-26" /></ToastProvider>);
    rerender(<ToastProvider><MisPagosCard mes="ago-26" /></ToastProvider>);

    // Resuelve primero el pedido VIEJO (sep-26, ya no elegido), después el vigente (ago-26).
    resolvers["sep-26"]({ pagado_total: 0, corresponde_total: 100, pct: 0,
      conceptos: { abl: { label: "ABL", corresponde: 100, pagado: 0, cubierto: false } } });
    resolvers["ago-26"]({ pagado_total: 50, corresponde_total: 100, pct: 50,
      conceptos: { abl: { label: "ABL", corresponde: 100, pagado: 50, cubierto: false } } });

    // ago-26: pagado $50 y falta $50; sep-26 (viejo) tenía falta $100.
    expect((await screen.findAllByText("$ 50")).length).toBeGreaterThan(0);
    expect(screen.queryByText("$ 100")).not.toBeInTheDocument();
  });

  it("cambiar de mes cierra un formulario de Marcar pagado abierto (auditoría Codex 16-sep-26)", async () => {
    // Antes: el monto quedaba precargado del mes viejo pero el pago se
    // mandaba contra el mes nuevo -- riesgo real de plata mal imputada.
    api.misPagos.mockResolvedValue(ESTADO);
    const user = userEvent.setup();
    const { rerender } = render(<ToastProvider><MisPagosCard mes="sep-26" /></ToastProvider>);

    await abrirPanel(user, "Visa");
    await user.click(screen.getByRole("button", { name: "Marcar pagado" }));
    expect(screen.getByLabelText("Monto")).toBeInTheDocument();

    rerender(<ToastProvider><MisPagosCard mes="ago-26" /></ToastProvider>);

    await waitFor(() => expect(screen.queryByLabelText("Monto")).not.toBeInTheDocument());
  });
});

describe("MisPagosCard: no pierde datos buenos si un refresh del mismo mes falla (code review, 4-sep-26)", () => {
  it("un refresh que falla conserva el estado ya cargado en vez de vaciar la pantalla", async () => {
    vi.clearAllMocks();
    let resolverRefresh;
    api.misPagos
      .mockResolvedValueOnce(ESTADO) // carga inicial
      .mockImplementationOnce(() => new Promise((_, reject) => { resolverRefresh = reject; })); // refresh tras guardar
    api.registrarMiPago.mockResolvedValue({});
    const user = userEvent.setup();
    render(<ToastProvider><MisPagosCard mes="sep-26" /></ToastProvider>);

    expect(await screen.findByText("Falta")).toBeInTheDocument();

    await abrirPanel(user, "Visa");
    await user.click(screen.getByRole("button", { name: "Marcar pagado" }));
    await user.click(screen.getByRole("button", { name: "Guardar" }));
    await waitFor(() => expect(api.misPagos).toHaveBeenCalledTimes(2)); // el refresh ya arrancó

    resolverRefresh(new Error("Sheets caído"));

    // El resumen ya cargado antes sigue en pantalla en vez de desaparecer
    // cuando el refresh (mismo mes) falla -- se espera un tick para
    // confirmar que se queda, no solo que todavía no desapareció.
    await new Promise((r) => setTimeout(r, 0));
    expect(screen.getByText("Falta")).toBeInTheDocument();
  });

  it("un refresh que falla avisa el error y ofrece Reintentar, no se queda mudo (auditoría Codex 16-sep-26)", async () => {
    // Antes: el error quedaba guardado en estado de React pero la UI solo
    // lo mostraba si NO había datos previos -- con datos viejos en pantalla,
    // el usuario nunca se enteraba de que el refresh había fallado.
    vi.clearAllMocks();
    let resolverRefresh;
    api.misPagos
      .mockResolvedValueOnce(ESTADO)
      .mockImplementationOnce(() => new Promise((_, reject) => { resolverRefresh = reject; }));
    api.registrarMiPago.mockResolvedValue({});
    const user = userEvent.setup();
    render(<ToastProvider><MisPagosCard mes="sep-26" /></ToastProvider>);

    await screen.findByText("Falta");
    await abrirPanel(user, "Visa");
    await user.click(screen.getByRole("button", { name: "Marcar pagado" }));
    await user.click(screen.getByRole("button", { name: "Guardar" }));
    await waitFor(() => expect(api.misPagos).toHaveBeenCalledTimes(2));

    resolverRefresh(new Error("Sheets caído"));

    const mensaje = await screen.findByText(/No se pudo actualizar/);
    expect(screen.getByRole("button", { name: /Reintentar/ })).toBeInTheDocument();
    // getByRole("status") a secas choca con el toast de éxito de "Guardar"
    // (Toast.jsx también usa role="status") -- se busca el status específico
    // de este aviso, no cualquiera en pantalla (bug real dejado por Codex,
    // auditoría mutua 19-sep-26).
    const aviso = mensaje.closest('[role="status"]');
    expect(aviso).toHaveAttribute("aria-live", "polite");
  });
});

// CargarManualCard (14-sep-26, pedido de Martin: "unificar todo en Mis
// Pagos, prácticamente no uso carga manual") -- movido acá desde
// CargarGasto.jsx, tests movidos con él. El mes y el catálogo de conceptos
// ahora llegan por prop desde PagosWorkspace (unificación de mes, mismo
// pedido) en vez de manejarlos con estado/fetch propio -- estos tests pasan
// `mes`/`conceptos` directo en vez de mockear api.conceptosCarga.
describe("CargarManualCard: carga manual genérica", () => {
  const CONCEPTOS = [
    { concept: "sueldo", label: "Sueldo", bucket: "ingreso" },
    { concept: "expensas", label: "Expensas", bucket: "fijo", due_day: 10, ajustar_habil: false },
    { concept: "papá movistar", label: "Papá movistar", bucket: "fijo" },
  ];

  beforeEach(() => {
    vi.clearAllMocks();
    api.estadoCargaManual.mockResolvedValue({
      concepto: "sueldo", mes: "ago-26", monto: 0, pendiente: true,
    });
  });

  it("permite elegir cualquier concepto y sumar sobre un valor existente", async () => {
    const user = userEvent.setup();
    api.cargarManual
      .mockRejectedValueOnce(Object.assign(new Error("Ya existe"), {
        status: 409, detail: { error: "carga_manual_existente", monto: 10000 },
      }))
      .mockResolvedValueOnce({ concepto: "expensas", mes: "ago-26", monto: 15000 });

    render(<ToastProvider><CargarManualCard mes="ago-26" conceptos={CONCEPTOS} /></ToastProvider>);

    await user.click(screen.getByLabelText("Concepto"));
    await user.click(screen.getByRole("option", { name: "Expensas" }));
    await user.type(screen.getByLabelText("Monto"), "5000");
    await user.click(screen.getByRole("button", { name: "Guardar carga manual" }));

    expect(await screen.findByText(/Ya hay.*10\.000.*cargados/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Sumar" }));

    await waitFor(() => expect(api.cargarManual).toHaveBeenLastCalledWith({
      concepto: "expensas", mes: "ago-26", monto: "5000", accion: "sumar",
    }));
  });

  it("cambiar de concepto limpia el monto previamente ingresado", async () => {
    // 14-sep-26, auditoría cruzada: el fix ya estaba (commit eafedbb,
    // 12-sep-26) pero ningún test lo cubría -- el test de arriba elige
    // el concepto ANTES de tipear el monto, nunca ejercita este caso.
    const user = userEvent.setup();
    render(<ToastProvider><CargarManualCard mes="ago-26" conceptos={CONCEPTOS} /></ToastProvider>);

    await user.type(screen.getByLabelText("Monto"), "12345");
    expect(screen.getByLabelText("Monto")).toHaveValue("12345");

    await user.click(screen.getByLabelText("Concepto"));
    await user.click(screen.getByRole("option", { name: "Expensas" }));

    expect(screen.getByLabelText("Monto")).toHaveValue("");
  });

  it("arranca con el concepto pasado por prop (navegación desde Hoy)", async () => {
    render(<ToastProvider><CargarManualCard mes="ago-26" conceptos={CONCEPTOS} conceptoInicial="expensas" /></ToastProvider>);

    expect(screen.getByLabelText("Concepto")).toHaveTextContent("Expensas");
  });

  it("permite crear un concepto nuevo y cargarle un monto en el mismo paso", async () => {
    const user = userEvent.setup();
    api.crearConceptoCarga.mockResolvedValue({ concepto: "reintegro mati" });
    api.cargarManual.mockResolvedValue({ concepto: "reintegro mati", mes: "ago-26", monto: 20000 });
    const onConceptosChange = vi.fn().mockResolvedValue();

    render(<ToastProvider><CargarManualCard mes="ago-26" conceptos={CONCEPTOS}
                                            onConceptosChange={onConceptosChange} /></ToastProvider>);

    await user.click(screen.getByLabelText("Concepto"));
    await user.click(screen.getByRole("option", { name: "+ Nuevo concepto..." }));
    await user.type(screen.getByLabelText("Nombre"), "Reintegro Mati");
    await user.type(screen.getByLabelText("Monto"), "20000");
    await user.click(screen.getByRole("button", { name: "Guardar carga manual" }));

    await waitFor(() => expect(api.crearConceptoCarga).toHaveBeenCalledWith({
      concepto: "Reintegro Mati", label: "Reintegro Mati", bucket: "fijo",
      due_day: null, ajustar_habil: false,
    }));
    await waitFor(() => expect(api.cargarManual).toHaveBeenCalledWith({
      concepto: "reintegro mati", mes: "ago-26", monto: "20000", accion: null,
    }));
    expect(onConceptosChange).toHaveBeenCalled();
  });

  it("permite asignar un día de vencimiento al crear un concepto fijo nuevo", async () => {
    const user = userEvent.setup();
    api.crearConceptoCarga.mockResolvedValue({ concepto: "garage" });
    api.cargarManual.mockResolvedValue({ concepto: "garage", mes: "ago-26", monto: 30000 });

    render(<ToastProvider><CargarManualCard mes="ago-26" conceptos={CONCEPTOS} /></ToastProvider>);

    await user.click(screen.getByLabelText("Concepto"));
    await user.click(screen.getByRole("option", { name: "+ Nuevo concepto..." }));
    await user.type(screen.getByLabelText("Nombre"), "Garage");
    await user.type(screen.getByLabelText("Día de vencimiento (opcional)"), "15");
    await user.click(screen.getByRole("checkbox", { name: /próximo día hábil/ }));
    await user.type(screen.getByLabelText("Monto"), "30000");
    await user.click(screen.getByRole("button", { name: "Guardar carga manual" }));

    await waitFor(() => expect(api.crearConceptoCarga).toHaveBeenCalledWith({
      concepto: "Garage", label: "Garage", bucket: "fijo", due_day: 15, ajustar_habil: true,
    }));
  });

  it("ingreso (sueldo) sigue mostrando editar/archivar en el selector; fijo (expensas) ya no", async () => {
    // Editar/archivar un FIJO se mudó a su fila de Mis Pagos -- acá solo
    // queda para INGRESO, que no aparece en Mis Pagos.
    const user = userEvent.setup();
    render(<ToastProvider><CargarManualCard mes="ago-26" conceptos={CONCEPTOS} /></ToastProvider>);

    expect(screen.getByText("✏️")).toBeInTheDocument();
    expect(screen.getByText("🗑️")).toBeInTheDocument();

    await user.click(screen.getByLabelText("Concepto"));
    await user.click(screen.getByRole("option", { name: "Expensas" }));

    expect(screen.queryByText("✏️")).not.toBeInTheDocument();
    expect(screen.queryByText("🗑️")).not.toBeInTheDocument();
  });

  it("sin 'sueldo' en el catálogo no lo consulta: usa el primer concepto activo", async () => {
    // Auditoría UX 14-nov-26: el default fijo "sueldo" daba 404 si estaba
    // archivado o la cuenta nunca lo tuvo.
    const sinSueldo = CONCEPTOS.filter((c) => c.concept !== "sueldo");
    render(<ToastProvider><CargarManualCard mes="ago-26" conceptos={sinSueldo} /></ToastProvider>);

    await waitFor(() => expect(api.estadoCargaManual).toHaveBeenCalledWith("expensas", "ago-26"));
    expect(api.estadoCargaManual).not.toHaveBeenCalledWith("sueldo", expect.anything());
  });
});

describe("MisPagosCard: editar/archivar un concepto fijo desde su fila (14-sep-26, pedido de Martin)", () => {
  const CONCEPTOS = [
    { concept: "expensas", label: "Expensas", bucket: "fijo", due_day: 10, ajustar_habil: false },
  ];
  // Clave = concept (slug estable), no label (15-sep-26, fix de identidad
  // de concepto) -- así matchea catalogoPorConcept, armado a partir de
  // CONCEPTOS (que también usa `concept` como identidad).
  const ESTADO_CON_EXPENSAS = {
    pagado_total: 0, corresponde_total: 50000, pct: 0,
    conceptos: { expensas: { label: "Expensas", pagado: 0, corresponde: 50000, cubierto: false } },
  };

  beforeEach(() => vi.clearAllMocks());

  it("Visa (tarjeta, no self-service) no se puede editar ni sacar del menú", async () => {
    api.misPagos.mockResolvedValue(ESTADO);
    render(<ToastProvider><MisPagosCard mes="sep-26" conceptos={[]} /></ToastProvider>);

    await abrirPanel(userEvent, "Visa");
    expect(screen.queryByRole("button", { name: "Editar Visa" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Archivar Visa" })).not.toBeInTheDocument();
  });

  it("Expensas (fijo self-service) se edita desde su panel, precargado con su due_day", async () => {
    api.misPagos.mockResolvedValue(ESTADO_CON_EXPENSAS);
    const user = userEvent.setup();
    render(<ToastProvider><MisPagosCard mes="sep-26" conceptos={CONCEPTOS} /></ToastProvider>);

    await abrirPanel(user, "Expensas");
    const editar = screen.getByRole("button", { name: "Editar Expensas" });
    expect(editar).toHaveAttribute("aria-expanded", "false");
    await user.click(editar);

    expect(screen.getByLabelText("Nombre")).toHaveValue("Expensas");
    expect(screen.getByLabelText("Día de vencimiento")).toHaveValue("10");
    // Lector de pantalla: el botón dice que el formulario está abierto (11-dic-26).
    expect(editar).toHaveAttribute("aria-expanded", "true");
  });

  it("guardar la edición llama a editarConceptoCarga y refresca catálogo + estado", async () => {
    api.misPagos.mockResolvedValue(ESTADO_CON_EXPENSAS);
    api.editarConceptoCarga.mockResolvedValue({ ok: true });
    const onConceptosChange = vi.fn();
    const user = userEvent.setup();
    render(<ToastProvider><MisPagosCard mes="sep-26" conceptos={CONCEPTOS}
                                        onConceptosChange={onConceptosChange} /></ToastProvider>);

    await abrirPanel(user, "Expensas");
    await user.click(screen.getByRole("button", { name: "Editar Expensas" }));
    await user.clear(screen.getByLabelText("Día de vencimiento"));
    await user.type(screen.getByLabelText("Día de vencimiento"), "20");
    await user.click(screen.getByRole("button", { name: "Guardar" }));

    await waitFor(() => expect(api.editarConceptoCarga).toHaveBeenCalledWith("expensas", {
      label: "Expensas", due_day: 20, ajustar_habil: false,
    }));
    expect(onConceptosChange).toHaveBeenCalled();
  });

  it("archivar pide confirmación y llama a archivarConceptoCarga", async () => {
    api.misPagos.mockResolvedValue(ESTADO_CON_EXPENSAS);
    api.archivarConceptoCarga.mockResolvedValue({ ok: true });
    const user = userEvent.setup();
    render(<ToastProvider><MisPagosCard mes="sep-26" conceptos={CONCEPTOS} /></ToastProvider>);

    await abrirPanel(user, "Expensas");
    await user.click(screen.getByRole("button", { name: "Archivar Expensas" }));
    expect(screen.getByText(/Sacar "Expensas" del menú/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Sacar" }));

    await waitFor(() => expect(api.archivarConceptoCarga).toHaveBeenCalledWith("expensas"));
  });

  it("dos conceptos con el mismo label se muestran como filas separadas (15-sep-26, fix de identidad)", async () => {
    const conceptos = [
      { concept: "depto", label: "Depto", bucket: "fijo", due_day: 10, ajustar_habil: false },
      { concept: "depto_centro", label: "Depto", bucket: "fijo", due_day: null, ajustar_habil: false },
    ];
    api.misPagos.mockResolvedValue({
      pagado_total: 0, corresponde_total: 240000, pct: 0,
      conceptos: {
        depto: { label: "Depto", pagado: 150000, corresponde: 150000, cubierto: true },
        depto_centro: { label: "Depto", pagado: 0, corresponde: 90000, cubierto: false },
      },
    });
    render(<ToastProvider><MisPagosCard mes="sep-26" conceptos={conceptos} /></ToastProvider>);

    await screen.findByText("Falta");
    // Dos filas distintas -- si se mezclaran por label, una desaparecería:
    // la pendiente con su ✓ y la pagada dentro de "Fijos pagados".
    expect(screen.getAllByRole("button", { name: "Marcar Depto como pagado" })).toHaveLength(1);
    await userEvent.click(screen.getByRole("button", { name: /Fijos pagados/ }));
    expect(screen.getAllByText("Depto")).toHaveLength(2);
  });
});

describe("PagosWorkspace: Hoy -> /pagos?concepto=... inicializa el concepto (14-sep-26)", () => {
  afterEach(() => {
    window.history.pushState({}, "", "/pagos");
  });

  it("PagosWorkspace lee el query param y lo pasa a CargarManualCard", async () => {
    window.history.pushState({}, "", "/pagos?concepto=expensas");
    api.misPagos.mockResolvedValue(ESTADO);
    api.conceptosCarga.mockResolvedValue([
      { concept: "sueldo", label: "Sueldo", bucket: "ingreso" },
      { concept: "expensas", label: "Expensas", bucket: "fijo" },
    ]);
    api.estadoCargaManual.mockResolvedValue({ concepto: "expensas", mes: "ago-26", monto: 0, pendiente: true });

    render(<ToastProvider><PagosWorkspace mes="sep-26" onMesChange={() => {}} mesesDisponibles={[]}
                                          adicionales={{}} loading={false} error={null} /></ToastProvider>);
    await waitFor(() => expect(api.conceptosCarga).toHaveBeenCalled());

    expect(screen.getByLabelText("Concepto")).toHaveTextContent("Expensas");
  });
});

describe("PagosWorkspace: avisa si falla la carga de conceptos (auditoría UX 21-sep-26, hallazgo real)", () => {
  // Este describe también monta <PagosWorkspace/> -> <DeshacerCard/>, que
  // llama a api.listarCambios() al montar -- sin limpiar, esa llamada
  // quedaba contada en el describe siguiente (DeshacerCard se refresca),
  // que espera exactamente 1 llamada tras SU propio montaje.
  afterEach(() => vi.clearAllMocks());

  it("muestra un toast de error en vez de dejar el catálogo vacío en silencio", async () => {
    api.misPagos.mockResolvedValue(ESTADO);
    api.conceptosCarga.mockRejectedValue(new Error("Sheets caído"));

    render(<ToastProvider><PagosWorkspace mes="sep-26" onMesChange={() => {}} mesesDisponibles={[]}
                                          adicionales={{}} loading={false} error={null} /></ToastProvider>);

    expect(await screen.findByText(/No pude cargar los conceptos de carga: Sheets caído/)).toBeInTheDocument();
  });
});

describe("PagosWorkspace: DeshacerCard se refresca tras registrar un pago (18-sep-26, hallazgo real)", () => {
  it("registrar un pago desde Mis Pagos dispara un nuevo listarCambios sin navegar", async () => {
    api.misPagos.mockResolvedValue(ESTADO);
    api.conceptosCarga.mockResolvedValue([]);
    api.registrarMiPago.mockResolvedValue({});
    const user = userEvent.setup();

    render(<ToastProvider><PagosWorkspace mes="sep-26" onMesChange={() => {}} mesesDisponibles={[]}
                                          adicionales={{}} loading={false} error={null} /></ToastProvider>);
    await waitFor(() => expect(api.listarCambios).toHaveBeenCalledTimes(1));

    await abrirPanel(user, "Visa");
    await user.click(screen.getByRole("button", { name: "Marcar pagado" }));
    await user.click(screen.getByRole("button", { name: "Guardar" }));

    await waitFor(() => expect(api.registrarMiPago).toHaveBeenCalled());
    await waitFor(() => expect(api.listarCambios.mock.calls.length).toBeGreaterThanOrEqual(2));
  });
});

describe("MisPagosCard: rediseño D (12-dic-26)", () => {
  // Fechas relativas a hoy para que "vence en N días" no dependa del día en que corre.
  const isoEn = (dias) => { const d = new Date(); d.setDate(d.getDate() + dias); return d.toLocaleDateString("en-CA"); };
  const CONCEPTOS = [
    { concept: "expensas", label: "Expensas", bucket: "fijo", due_day: 10, ajustar_habil: false },
    { concept: "metrogas", label: "Metrogas", bucket: "fijo", due_day: 18, ajustar_habil: false },
    { concept: "abl", label: "ABL", bucket: "fijo", due_day: 20, ajustar_habil: false },
  ];
  const ESTADO_D = {
    pagado_total: 96300, corresponde_total: 96300 + 612450 + 185300 + 19800, pct: 10,
    conceptos: {
      Visa: { label: "Visa", tarjeta: true, pagado: 0, corresponde: 612450, cubierto: false, vence: isoEn(1), pagos: [] },
      MP: { label: "MP", tarjeta: true, pagado: 96300, corresponde: 96300, cubierto: true, vence: isoEn(-2),
            pagos: [{ id: "p1", fecha: isoEn(-3), monto: 96300 }] },
      abl: { label: "ABL", pagado: 0, corresponde: 19800, cubierto: false, vence: isoEn(8), pagos: [] },
      expensas: { label: "Expensas", pagado: 0, corresponde: 185300, cubierto: false, vence: isoEn(-2), pagos: [] },
      metrogas: { label: "Metrogas", pagado: 0, corresponde: 0, cubierto: false, vence: isoEn(6), pagos: [] },
    },
  };

  beforeEach(() => vi.clearAllMocks());

  it("separa tarjetas, ordena los fijos por urgencia y suma lo vencido", async () => {
    api.misPagos.mockResolvedValue(ESTADO_D);
    render(<ToastProvider><MisPagosCard mes="dic-26" conceptos={CONCEPTOS} /></ToastProvider>);

    expect(await screen.findByText("Venció hace 2 días")).toBeInTheDocument();
    expect(screen.getByText("Vence mañana")).toBeInTheDocument();
    // Vencido = solo lo impago con vencimiento pasado (Expensas); MP ya está pagada.
    expect(screen.getByText("Vencido").nextSibling).toHaveTextContent("$ 185.300");
    // Expensas (vencida) antes que ABL (en 8 días).
    const ordenFijos = screen.getAllByRole("button", { name: /^Marcar (Expensas|ABL) como pagado$/ }).map((b) => b.getAttribute("aria-label"));
    expect(ordenFijos).toEqual(["Marcar Expensas como pagado", "Marcar ABL como pagado"]);
    // Metrogas sin monto va a "Falta cargar", sin ✓.
    expect(screen.getByRole("button", { name: "Cargar el monto de Metrogas" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Marcar Metrogas como pagado" })).not.toBeInTheDocument();
  });

  it("el ✓ de la fila registra lo que falta con fecha de hoy", async () => {
    api.misPagos.mockResolvedValue(ESTADO_D);
    api.registrarMiPago.mockResolvedValue({});
    const onPagoRegistrado = vi.fn();
    const user = userEvent.setup();
    render(<ToastProvider><MisPagosCard mes="dic-26" conceptos={CONCEPTOS} onPagoRegistrado={onPagoRegistrado} /></ToastProvider>);

    await user.click(await screen.findByRole("button", { name: "Marcar Expensas como pagado" }));

    await waitFor(() => expect(api.registrarMiPago).toHaveBeenCalledWith(
      { mes: "dic-26", concepto: "expensas", monto: "185300", fecha_pago: isoEn(0) }));
    expect(onPagoRegistrado).toHaveBeenCalled();
  });

  it("el monto del mes se carga desde el panel (reemplaza si ya había uno)", async () => {
    api.misPagos.mockResolvedValue(ESTADO_D);
    api.cargarManual.mockResolvedValue({ concepto: "metrogas", monto: 41200, mes: "dic-26" });
    const user = userEvent.setup();
    render(<ToastProvider><MisPagosCard mes="dic-26" conceptos={CONCEPTOS} /></ToastProvider>);

    await user.click(await screen.findByRole("button", { name: "Cargar el monto de Metrogas" }));
    await user.type(screen.getByLabelText("Monto de dic-26"), "41200");
    await user.click(screen.getByRole("button", { name: "Guardar monto" }));
    await waitFor(() => expect(api.cargarManual).toHaveBeenCalledWith(
      { concepto: "metrogas", mes: "dic-26", monto: "41200", accion: null }));

    await user.click(screen.getByRole("button", { name: "Cerrar" }));
    await abrirPanel(user, "ABL");
    expect(screen.getByLabelText("Monto de dic-26")).toHaveValue("19800");
    await user.click(screen.getByRole("button", { name: "Guardar monto" }));
    await waitFor(() => expect(api.cargarManual).toHaveBeenLastCalledWith(
      expect.objectContaining({ concepto: "abl", accion: "reemplazar" })));
  });

  it("mientras llega el catálogo, el panel de un fijo dice 'cargando' y después muestra el campo (auditoría UX 13-dic-26)", async () => {
    api.misPagos.mockResolvedValue(ESTADO_D);
    const user = userEvent.setup();
    const { rerender } = render(<ToastProvider><MisPagosCard mes="dic-26" conceptos={[]} conceptosCargando /></ToastProvider>);

    await user.click(await screen.findByRole("button", { name: "Cargar el monto de Metrogas" }));
    expect(screen.getByText("Cargando el concepto…")).toBeInTheDocument();
    expect(screen.queryByLabelText("Monto de dic-26")).not.toBeInTheDocument();

    rerender(<ToastProvider><MisPagosCard mes="dic-26" conceptos={CONCEPTOS} /></ToastProvider>);
    expect(screen.getByLabelText("Monto de dic-26")).toBeInTheDocument();
    expect(screen.queryByText("Cargando el concepto…")).not.toBeInTheDocument();
  });

  it("tras un ✓, los ✓ quedan bloqueados hasta que el refresh muestra el pago (revisión de Codex)", async () => {
    let terminarRefresh;
    api.misPagos.mockResolvedValueOnce(ESTADO_D)
      .mockImplementationOnce(() => new Promise((resolve) => { terminarRefresh = resolve; }));
    api.registrarMiPago.mockResolvedValue({});
    const user = userEvent.setup();
    render(<ToastProvider><MisPagosCard mes="dic-26" conceptos={CONCEPTOS} /></ToastProvider>);

    await user.click(await screen.findByRole("button", { name: "Marcar Expensas como pagado" }));
    await waitFor(() => expect(api.registrarMiPago).toHaveBeenCalledTimes(1));
    // Refresh todavía en vuelo: la fila figura impaga, pero no se puede volver a pagar.
    expect(screen.getByRole("button", { name: "Marcar Expensas como pagado" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Marcar ABL como pagado" })).toBeDisabled();

    terminarRefresh(ESTADO_D);
    await waitFor(() => expect(screen.getByRole("button", { name: "Marcar ABL como pagado" })).toBeEnabled());
  });

  it("el panel no se cierra mientras el pago del formulario está en vuelo", async () => {
    api.misPagos.mockResolvedValue(ESTADO_D);
    let terminarPago;
    api.registrarMiPago.mockImplementation(() => new Promise((resolve) => { terminarPago = resolve; }));
    const user = userEvent.setup();
    render(<ToastProvider><MisPagosCard mes="dic-26" conceptos={CONCEPTOS} /></ToastProvider>);

    await abrirPanel(user, "Expensas");
    await user.click(screen.getByRole("button", { name: "Marcar pagado" }));
    await user.click(screen.getByRole("button", { name: "Guardar" }));
    await user.keyboard("{Escape}");
    await user.click(screen.getByRole("button", { name: "Cerrar" }));
    expect(screen.getByRole("dialog")).toBeInTheDocument();

    terminarPago({});
    await waitFor(() => expect(screen.queryByLabelText("Fecha")).not.toBeInTheDocument());
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("lo pagado de más en un concepto no achica lo que falta de otro (auditoría Codex)", async () => {
    api.misPagos.mockResolvedValue({
      pagado_total: 150, corresponde_total: 200, pct: 75,
      conceptos: {
        Visa: { label: "Visa", tarjeta: true, corresponde: 100, pagado: 150, cubierto: true, pagos: [] },
        expensas: { label: "Expensas", corresponde: 100, pagado: 0, cubierto: false, pagos: [] },
      },
    });
    render(<ToastProvider><MisPagosCard mes="dic-26" conceptos={CONCEPTOS} /></ToastProvider>);

    expect((await screen.findByText("Falta")).nextSibling).toHaveTextContent(/\$\s100$/);
    expect(screen.getByText(/\$\s50 de más/)).toBeInTheDocument();
  });

  it("una tarjeta con el resumen en $0 dice 'Sin saldo a pagar', no 'Falta cargar'", async () => {
    api.misPagos.mockResolvedValue({
      pagado_total: 0, corresponde_total: 0, pct: 100,
      conceptos: { Amex: { label: "Amex", tarjeta: true, corresponde: 0, pagado: 0, cubierto: true, pagos: [] } },
    });
    render(<ToastProvider><MisPagosCard mes="dic-26" conceptos={[]} /></ToastProvider>);

    expect(await screen.findByText("Sin saldo a pagar")).toBeInTheDocument();
    expect(screen.queryByText(/Falta cargar/)).not.toBeInTheDocument();
  });

  it("la tarjeta muestra su vencimiento del resumen y sus pagos, sin editar el monto", async () => {
    api.misPagos.mockResolvedValue(ESTADO_D);
    const user = userEvent.setup();
    render(<ToastProvider><MisPagosCard mes="dic-26" conceptos={CONCEPTOS} /></ToastProvider>);

    await abrirPanel(user, "MP");
    expect(screen.getByText("Sale del resumen de la tarjeta.")).toBeInTheDocument();
    expect(screen.queryByLabelText("Monto de dic-26")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Listo" })).toBeInTheDocument();
  });
});

describe("PagosWorkspace: ingresos del mes (rediseño D, 12-dic-26)", () => {
  afterEach(() => vi.clearAllMocks());

  it("muestra el sueldo cargado y al tocarlo abre Carga manual con ese concepto", async () => {
    api.misPagos.mockResolvedValue(ESTADO);
    api.conceptosCarga.mockResolvedValue([
      { concept: "sueldo", label: "Sueldo", bucket: "ingreso" },
      { concept: "expensas", label: "Expensas", bucket: "fijo" },
    ]);
    api.estadoCargaManual.mockResolvedValue({ concepto: "sueldo", mes: "sep-26", monto: 1850000, pendiente: false });
    const user = userEvent.setup();

    render(<ToastProvider><PagosWorkspace mes="sep-26" onMesChange={() => {}} mesesDisponibles={[]}
                                          adicionales={{}} loading={false} error={null} /></ToastProvider>);

    const sueldo = await screen.findByRole("button", { name: /Sueldo\s*\$\s1\.850\.000/ });
    expect(screen.queryByLabelText("Concepto")).not.toBeInTheDocument();
    await user.click(sueldo);
    expect(await screen.findByLabelText("Concepto")).toHaveTextContent("Sueldo");
  });
});
