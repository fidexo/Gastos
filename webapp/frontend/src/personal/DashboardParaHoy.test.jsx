import { describe, it, expect, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import userEvent from "@testing-library/user-event";
import { ToastProvider } from "@/components/Toast";
import { recalcularAccionables, recalcularTotal } from "./paraHoyTotal";
import { ParaHoyCard } from "./DashboardParaHoy";

vi.mock("@/lib/api", () => ({
  api: {
    categorias: vi.fn(),
    // MovimientoPendienteRow (renderizado dentro de ParaHoyCard) pide los
    // integrantes de Gastos Compartidos al montar (25-ago-26, migración
    // del ledger a Postgres) -- sin esto, cualquier test que monte una
    // fila de pendiente explota con "ledgerRelaciones is not a function".
    ledgerRelaciones: vi.fn().mockResolvedValue({ relaciones: [] }),
    // MarcarPagadoForm, inlineado desde Hoy (10-sep-26, ver test de abajo).
    registrarMiPago: vi.fn(),
    ledgerCerrarMesRevertir: vi.fn(),
  },
}));
import { api } from "@/lib/api";

// recalcularTotal ("Hoy confiable", ago-26): réplica de la fórmula del
// backend (webapp/backend/main.py::para_hoy) -- un test por cada tipo de
// bloque para que un cambio ahí sin actualizar acá se note acá, no en
// producción con un contador desincronizado. "pagos" salió de acá (ago-26,
// ver Pagos.jsx): ya no existe la sección "Pagos familiares pendientes".
describe("recalcularTotal", () => {
  const BASE = {
    vencimientos: [], movimientos: [],
    conexiones: { mp: true, gmail: true },
    sincronizaciones_pendientes: [],
  };

  it("todo vacío y todo conectado da 0", () => {
    expect(recalcularTotal(BASE)).toBe(0);
  });

  it("cada vencimiento cuenta 1", () => {
    expect(recalcularTotal({ ...BASE, vencimientos: [{}, {}] })).toBe(2);
  });

  it("cada movimiento cuenta 1", () => {
    expect(recalcularTotal({ ...BASE, movimientos: [{ id: "1" }] })).toBe(1);
  });

  it("cada carga manual pendiente (sueldo/depto/expensas/garage) cuenta 1", () => {
    expect(recalcularTotal({ ...BASE, cargas_manuales_pendientes: ["sueldo"] })).toBe(1);
    expect(recalcularTotal({ ...BASE, cargas_manuales_pendientes: ["sueldo", "depto"] })).toBe(2);
  });

  it("combina todos los bloques a la vez", () => {
    const data = {
      vencimientos: [{}, {}],
      movimientos: [{ id: "1" }, { id: "2" }],
      cargas_manuales_pendientes: ["sueldo"],
    };
    // 2 + 2 + 1 = 5
    expect(recalcularTotal(data)).toBe(5);
  });

  it("retirar un movimiento localmente recalcula el total sin tocar los demás bloques", () => {
    const antes = {
      vencimientos: [{}],
      movimientos: [{ id: "1" }, { id: "2" }],
      sincronizaciones_pendientes: [], cargas_manuales_pendientes: ["sueldo"],
    };
    expect(recalcularTotal(antes)).toBe(4); // 1 venc + 2 movimientos + 1 carga manual pendiente

    const despues = { ...antes, movimientos: antes.movimientos.filter((m) => m.id !== "1") };
    expect(recalcularTotal(despues)).toBe(3); // 1 venc + 1 movimiento + 1 carga manual pendiente
    // Los otros bloques quedan intactos.
    expect(despues.vencimientos).toBe(antes.vencimientos);
    expect(despues.cargas_manuales_pendientes).toBe(antes.cargas_manuales_pendientes);
  });

  it("tolera data sin algunos campos (undefined) sin explotar", () => {
    expect(recalcularTotal({})).toBe(0);
    expect(recalcularTotal(undefined)).toBe(0);
  });

  it("cada solicitud de conexion recibida cuenta 1 (29-sep-26)", () => {
    expect(recalcularTotal({ ...BASE, solicitudes_conexion: [{ id: "c1" }] })).toBe(1);
    expect(recalcularTotal({ ...BASE, recurrencias_bloqueadas: [{ id: "r1" }] })).toBe(1);
  });

  it("cada conexion rota cuenta 1 (1-sep-26, pedido de Martin: volvio a ser urgente)", () => {
    expect(recalcularTotal({ ...BASE, conexiones_rotas: ["gmail"] })).toBe(1);
    expect(recalcularTotal({ ...BASE, conexiones_rotas: ["mp", "gmail"] })).toBe(2);
  });
});

describe("ParaHoyCard: aviso si falla la carga de categorías (24-ago-26)", () => {
  const PROPS_BASE = {
    perfil: null, mesActivoPagos: "ago-26", onRefresh: () => {}, onIrAPagos: () => {},
    onQuitarMovimiento: () => {}, onAdvertencia: () => {}, advertidos: new Set(),
    colapsadas: new Set(), toggleColapsada: () => {},
  };
  const CON_UN_MOVIMIENTO = {
    total: 1, vencimientos: [],
    movimientos: [{ id: "1", detalle: "Kiosco", monto: 1000, fecha_deteccion: "26/07/2026" }],
    conexiones: { mp: true, gmail: true }, sincronizaciones_pendientes: [],
  };

  it("un fallo de /api/categorias avisa por toast en vez de quedar mudo", async () => {
    api.categorias.mockRejectedValueOnce(new Error("Sheets caído"));
    render(<MemoryRouter><ToastProvider><ParaHoyCard data={CON_UN_MOVIMIENTO} {...PROPS_BASE} /></ToastProvider></MemoryRouter>);

    expect(await screen.findByText(/No pude cargar tus categorías: Sheets caído/)).toBeInTheDocument();
  });
});

// Síntesis de auditorías 3-nov-26 (hueco de cobertura del fix 31-oct): el
// título nombra el mes que manda el backend (el activo de RESUMEN, el mismo
// que abre Mis Pagos), no "este mes".
describe("ParaHoyCard: Falta cargar nombra el mes del backend", () => {
  const PROPS = {
    perfil: null, mesActivoPagos: "nov-26", onRefresh: () => {}, onIrAPagos: () => {},
    onQuitarMovimiento: () => {}, onAdvertencia: () => {}, advertidos: new Set(),
    colapsadas: new Set(), toggleColapsada: () => {},
  };
  const DATA = {
    total: 1, vencimientos: [], movimientos: [],
    conexiones: { mp: true, gmail: true }, sincronizaciones_pendientes: [],
    cargas_manuales_pendientes: ["depto"],
  };

  it("con cargas_manuales_mes muestra el mes explícito", () => {
    render(<MemoryRouter><ToastProvider><ParaHoyCard data={{ ...DATA, cargas_manuales_mes: "nov-26" }} {...PROPS} /></ToastProvider></MemoryRouter>);
    expect(screen.getByText("Falta cargar en nov-26")).toBeInTheDocument();
  });

  it("sin cargas_manuales_mes cae en 'este mes'", () => {
    render(<MemoryRouter><ToastProvider><ParaHoyCard data={DATA} {...PROPS} /></ToastProvider></MemoryRouter>);
    expect(screen.getByText("Falta cargar este mes")).toBeInTheDocument();
  });
});

// "Marcar pagado" inline (10-sep-26, plan de mejoras UX de la crítica de
// diseño): antes navegaba a /pagos y el usuario tenía que reencontrar el
// concepto ahí -- ahora abre MarcarPagadoForm en la misma fila. El test
// cubre que el toggle abre/cierra el form y que `restante` llega directo
// de `a.monto` (sin pedirle nada más al backend para eso).
describe("ParaHoyCard: Marcar pagado abre el form inline (10-sep-26)", () => {
  const PROPS_BASE = {
    perfil: null, mesActivoPagos: "ago-26", onRefresh: () => {}, onIrAPagos: () => {},
    onQuitarMovimiento: () => {}, onAdvertencia: () => {}, advertidos: new Set(),
    colapsadas: new Set(), toggleColapsada: () => {},
  };
  const CON_PAGO_VENCIDO = {
    total: 1, vencimientos: [], movimientos: [],
    // concepto = slug estable, label = nombre visible (15-sep-26, fix de
    // identidad de concepto) -- el backend manda los dos desde
    // alertas_para_hoy_postgres.
    mis_pagos_vencidos: [{ tipo: "mi_pago", concepto: "expensas", label: "Expensas", monto: 305612, fecha: "2026-09-10", dias: 0 }],
    conexiones: { mp: true, gmail: true }, sincronizaciones_pendientes: [],
  };

  it("clickear 'Marcar pagado' muestra el form ahí mismo, sin navegar", async () => {
    const user = userEvent.setup();
    render(<MemoryRouter><ToastProvider><ParaHoyCard data={CON_PAGO_VENCIDO} {...PROPS_BASE} /></ToastProvider></MemoryRouter>);

    // Muestra el label ("Expensas"), no el slug crudo ("expensas").
    expect(screen.getByText(/Expensas/)).toBeInTheDocument();
    expect(screen.queryByText("Guardar")).not.toBeInTheDocument();
    const boton = screen.getByRole("button", { name: "Marcar pagado" });
    // Hallazgo real, auditoría UI/a11y 20-sep-26: el toggle no anunciaba su
    // estado a un lector de pantalla.
    expect(boton).toHaveAttribute("aria-expanded", "false");
    await user.click(boton);
    expect(screen.getByText("Guardar")).toBeInTheDocument();
    expect(boton).toHaveAttribute("aria-expanded", "true");
    // Precargado con el restante real de la alerta (305612), no un default en 0.
    expect(screen.getByLabelText("Monto")).toHaveValue("305612");
  });

  it("clickear de nuevo lo cierra", async () => {
    const user = userEvent.setup();
    render(<MemoryRouter><ToastProvider><ParaHoyCard data={CON_PAGO_VENCIDO} {...PROPS_BASE} /></ToastProvider></MemoryRouter>);

    const boton = screen.getByRole("button", { name: "Marcar pagado" });
    await user.click(boton);
    expect(screen.getByText("Guardar")).toBeInTheDocument();
    await user.click(boton);
    expect(screen.queryByText("Guardar")).not.toBeInTheDocument();
    expect(boton).toHaveAttribute("aria-expanded", "false");
  });
});

describe("ParaHoyCard: pagar un vencido espera a que Hoy se refresque (auditoría Codex 12-dic-26)", () => {
  it("el form y el botón quedan bloqueados hasta que vuelve el refresh", async () => {
    const { api } = await import("@/lib/api");
    api.registrarMiPago.mockResolvedValue({});
    let terminarRefresh;
    const onRefresh = vi.fn(() => new Promise((r) => { terminarRefresh = r; }));
    const user = userEvent.setup();
    render(<MemoryRouter><ToastProvider><ParaHoyCard
      data={{ total: 1, vencimientos: [], movimientos: [], conexiones: { mp: true, gmail: true }, sincronizaciones_pendientes: [],
              mis_pagos_vencidos: [{ tipo: "mi_pago", concepto: "expensas", label: "Expensas", monto: 1000, fecha: "2026-09-10", dias: 0 }] }}
      perfil={null} mesActivoPagos="ago-26" onRefresh={onRefresh} onIrAPagos={() => {}} onQuitarMovimiento={() => {}}
      onAdvertencia={() => {}} advertidos={new Set()} colapsadas={new Set()} toggleColapsada={() => {}} />
    </ToastProvider></MemoryRouter>);

    const boton = screen.getByRole("button", { name: "Marcar pagado" });
    await user.click(boton);
    await user.click(screen.getByText("Guardar"));
    await waitFor(() => expect(onRefresh).toHaveBeenCalled());
    // Pago guardado pero Hoy todavía no se refrescó: no se puede volver a pagar.
    expect(boton).toBeDisabled();
    expect(screen.getByText("Guardar")).toBeInTheDocument();

    terminarRefresh();
    await waitFor(() => expect(screen.queryByText("Guardar")).not.toBeInTheDocument());
    expect(boton).toBeEnabled();
  });
});

describe("recalcularAccionables", () => {
  const BASE = { vencimientos: [], movimientos: [], conexiones: { mp: true, gmail: true }, sincronizaciones_pendientes: [] };

  it("excluye próximos y cierres del badge, pero cuenta lo que requiere acción", () => {
    expect(recalcularAccionables({
      ...BASE,
      vencimientos: [
        { tipo: "vencimiento", dias: 0 },
        { tipo: "vencimiento", dias: 8 },
        { tipo: "cierre", dias: 0 },
      ],
      movimientos: [{ id: "1" }],
    })).toBe(2);
  });

  it("cuenta cada carga manual pendiente (sueldo/depto/expensas/garage)", () => {
    expect(recalcularAccionables({ ...BASE, cargas_manuales_pendientes: ["sueldo", "depto"] })).toBe(2);
  });

  it("cuenta cada conexion rota (1-sep-26)", () => {
    expect(recalcularAccionables({ ...BASE, conexiones_rotas: ["gmail"] })).toBe(1);
  });

  it("cuenta cada solicitud de conexion recibida (29-sep-26)", () => {
    expect(recalcularAccionables({ ...BASE, solicitudes_conexion: [{ id: "c1" }] })).toBe(1);
    expect(recalcularAccionables({ ...BASE, recurrencias_bloqueadas: [{ id: "r1" }] })).toBe(1);
  });
});

describe("ParaHoyCard: conexiones rotas (1-sep-26, pedido de Martin)", () => {
  const PROPS_BASE = {
    perfil: null, mesActivoPagos: "ago-26", onRefresh: () => {}, onIrAPagos: () => {},
    onQuitarMovimiento: () => {}, onAdvertencia: () => {}, advertidos: new Set(),
    colapsadas: new Set(), toggleColapsada: () => {},
  };

  it("muestra la tarjeta de conexion rota y no la de 'Todo al dia'", async () => {
    const data = {
      total: 1, vencimientos: [], movimientos: [],
      conexiones: { mp: true, gmail: false }, conexiones_rotas: ["gmail"],
    };
    render(<MemoryRouter><ToastProvider><ParaHoyCard data={data} {...PROPS_BASE} /></ToastProvider></MemoryRouter>);

    expect(await screen.findByText(/Dejamos de leer tus gastos/)).toBeInTheDocument();
    expect(screen.getByText(/Gmail/)).toBeInTheDocument();
    expect(screen.queryByText(/Todo al día/)).not.toBeInTheDocument();
  });

  it("muestra la solicitud de conexion recibida y lleva a Ajustes (29-sep-26)", async () => {
    const data = {
      total: 1, vencimientos: [], movimientos: [],
      conexiones: { mp: true, gmail: true }, conexiones_rotas: [],
      solicitudes_conexion: [{ id: "c1", actor_name: "Martin", placeholder_name: "Daniela" }],
    };
    render(<MemoryRouter><ToastProvider><ParaHoyCard data={data} {...PROPS_BASE} /></ToastProvider></MemoryRouter>);

    expect(await screen.findByText("Solicitud de conexión")).toBeInTheDocument();
    expect(screen.getByText("Daniela")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Revisar en Ajustes" })).toBeInTheDocument();
    expect(screen.queryByText(/Todo al día/)).not.toBeInTheDocument();
  });

  it("avisa la serie recurrente detenida por un mes cerrado y lleva a Compartido (8-oct-26)", async () => {
    const data = {
      total: 1, vencimientos: [], movimientos: [],
      conexiones: { mp: true, gmail: true }, conexiones_rotas: [],
      recurrencias_bloqueadas: [{ id: "r1", descripcion: "Expensas", periodo: "dic-26" }],
    };
    render(<MemoryRouter><ToastProvider><ParaHoyCard data={data} {...PROPS_BASE} /></ToastProvider></MemoryRouter>);

    expect(await screen.findByText("Gastos recurrentes detenidos")).toBeInTheDocument();
    expect(screen.getByText(/de dic-26 no se generó porque ese mes está cerrado/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Revisar en Compartido" })).toBeInTheDocument();
    expect(screen.queryByText(/Todo al día/)).not.toBeInTheDocument();
  });

  it("reabre el período cerrado desde Hoy, sin pasar por la actividad de Compartido (9-oct-26)", async () => {
    api.ledgerCerrarMesRevertir.mockResolvedValue({ ok: true });
    const onRefresh = vi.fn();
    const data = {
      total: 1, vencimientos: [], movimientos: [],
      conexiones: { mp: true, gmail: true }, conexiones_rotas: [],
      recurrencias_bloqueadas: [{ id: "r1", descripcion: "Expensas", periodo: "dic-26", persona: "u-dani", moneda: "ARS" }],
    };
    render(<MemoryRouter><ToastProvider><ParaHoyCard data={data} {...PROPS_BASE} onRefresh={onRefresh} /></ToastProvider></MemoryRouter>);

    await userEvent.click(await screen.findByRole("button", { name: "Reabrir dic-26" }));
    await userEvent.click(await screen.findByRole("button", { name: "Reabrir" }));

    expect(api.ledgerCerrarMesRevertir).toHaveBeenCalledWith(
      { periodo: "dic-26", persona: "u-dani", moneda: "ARS" }, "u-dani");
    await vi.waitFor(() => expect(onRefresh).toHaveBeenCalled());
  });

  it("si el mes siguiente también está cerrado, ofrece reabrirlo primero (auditoría 9-nov-26)", async () => {
    const err = Object.assign(new Error("El mes siguiente (ene-27) está cerrado y ya incluye el saldo trasladado -- reabrilo primero."), { status: 409 });
    api.ledgerCerrarMesRevertir.mockReset();
    api.ledgerCerrarMesRevertir.mockRejectedValueOnce(err).mockResolvedValueOnce({ ok: true });
    const onRefresh = vi.fn();
    const data = {
      total: 1, vencimientos: [], movimientos: [],
      conexiones: { mp: true, gmail: true }, conexiones_rotas: [],
      recurrencias_bloqueadas: [{ id: "r1", descripcion: "Expensas", periodo: "dic-26", persona: "u-dani", moneda: "ARS" }],
    };
    render(<MemoryRouter><ToastProvider><ParaHoyCard data={data} {...PROPS_BASE} onRefresh={onRefresh} /></ToastProvider></MemoryRouter>);

    await userEvent.click(await screen.findByRole("button", { name: "Reabrir dic-26" }));
    await userEvent.click(await screen.findByRole("button", { name: "Reabrir" }));
    await userEvent.click(await screen.findByRole("button", { name: "Reabrir ene-27" }));

    expect(api.ledgerCerrarMesRevertir).toHaveBeenLastCalledWith(
      { periodo: "ene-27", persona: "u-dani", moneda: "ARS" }, "u-dani");
    await vi.waitFor(() => expect(onRefresh).toHaveBeenCalled());
    expect(await screen.findByText(/Ahora ya podés reabrir dic-26/)).toBeInTheDocument();
  });

  it("sin conexiones rotas y todo al día, no muestra la tarjeta de alerta", async () => {
    const data = {
      total: 0, vencimientos: [], movimientos: [],
      conexiones: { mp: true, gmail: true }, conexiones_rotas: [],
    };
    render(<MemoryRouter><ToastProvider><ParaHoyCard data={data} {...PROPS_BASE} /></ToastProvider></MemoryRouter>);

    expect(await screen.findByText(/Todo al día/)).toBeInTheDocument();
    expect(screen.queryByText(/Dejamos de leer tus gastos/)).not.toBeInTheDocument();
  });

  it("una sección degradada avisa y ofrece reintentar, incluso sin nada más pendiente (auditoría 11-oct-26)", async () => {
    // Hallazgo real: /api/para-hoy no pudo chequear recurrencias_bloqueadas
    // y la reemplazó por [] -- antes esto se veía EXACTAMENTE igual que
    // "Todo al día", sin ningún aviso de que no se revisó todo.
    const onRefresh = vi.fn();
    const data = {
      total: 0, vencimientos: [], movimientos: [],
      conexiones: { mp: true, gmail: true }, conexiones_rotas: [],
      secciones_degradadas: ["recurrencias_bloqueadas"],
    };
    render(<MemoryRouter><ToastProvider><ParaHoyCard data={data} {...PROPS_BASE} onRefresh={onRefresh} /></ToastProvider></MemoryRouter>);

    expect(await screen.findByRole("alert")).toHaveTextContent("No pudimos revisar una sección de Hoy");
    expect(screen.queryByText("Todo al día")).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Reintentar" }));
    expect(onRefresh).toHaveBeenCalled();
  });

  it("sin secciones degradadas y todo al día, no muestra el aviso de revisión parcial", async () => {
    const data = {
      total: 0, vencimientos: [], movimientos: [],
      conexiones: { mp: true, gmail: true }, conexiones_rotas: [],
    };
    render(<MemoryRouter><ToastProvider><ParaHoyCard data={data} {...PROPS_BASE} /></ToastProvider></MemoryRouter>);

    await screen.findByText(/Todo al día/);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});

// ParaHoyCard: Agenda y el cierre de HOY (code review, ago-12) -- el bug
// real no era el cálculo en sí, sino CUÁNDO se evalúa. ParaHoyCard puede
// quedar montado horas sin remontar (el usuario deja la pestaña abierta y
// solo dispara un refetch puntual como onRefresh, no una navegación), así
// que un cierre nuevo tiene que forzar la apertura de Agenda vía re-render
// con props nuevas -- no solo al momento de montar.
describe("ParaHoyCard: Agenda reacciona a un cierre nuevo sin remontar", () => {
  const PROPS_BASE = {
    perfil: null, mesActivoPagos: "ago-26", onRefresh: () => {}, onIrAPagos: () => {},
    onQuitarMovimiento: () => {}, onAdvertencia: () => {}, advertidos: new Set(),
    colapsadas: new Set(), toggleColapsada: () => {},
  };
  const SIN_CIERRE_HOY = {
    total: 1,
    vencimientos: [{ tipo: "vencimiento", tarjeta: "Visa", fecha: "2026-08-20", dias: 8, monto: 1000, descripcion: "" }],
    movimientos: [], conexiones: { mp: true, gmail: true }, sincronizaciones_pendientes: [],
  };
  const CON_CIERRE_HOY = {
    ...SIN_CIERRE_HOY,
    vencimientos: [...SIN_CIERRE_HOY.vencimientos, { tipo: "cierre", tarjeta: "Amex", fecha: "2026-08-12", dias: 0, descripcion: "" }],
  };

  it("un refetch (mismo componente, sin desmontar) que trae un cierre hoy abre Agenda sola", () => {
    const { rerender } = render(
      <MemoryRouter><ToastProvider><ParaHoyCard data={SIN_CIERRE_HOY} {...PROPS_BASE} /></ToastProvider></MemoryRouter>,
    );
    expect(screen.getByText("Agenda")).toBeInTheDocument();
    expect(screen.queryByText("Próximamente")).not.toBeInTheDocument();

    rerender(<MemoryRouter><ToastProvider><ParaHoyCard data={CON_CIERRE_HOY} {...PROPS_BASE} /></ToastProvider></MemoryRouter>);

    expect(screen.getByText("Próximamente")).toBeInTheDocument();
    expect(screen.getByText("Información")).toBeInTheDocument();
  });

  it("el cierre muestra la fecha además de los días (29-oct-26)", () => {
    render(<MemoryRouter><ToastProvider><ParaHoyCard data={CON_CIERRE_HOY} {...PROPS_BASE} /></ToastProvider></MemoryRouter>);
    expect(screen.getByText("Amex · cierra hoy · 12/08/2026")).toBeInTheDocument();
    expect(screen.getByText("Visa · vence en 8 días")).toBeInTheDocument();
  });

  it("la apertura automática no llama a toggleColapsada (no toca localStorage)", () => {
    const toggleColapsada = vi.fn();
    render(
      <MemoryRouter><ToastProvider><ParaHoyCard data={CON_CIERRE_HOY} {...PROPS_BASE} toggleColapsada={toggleColapsada} /></ToastProvider></MemoryRouter>,
    );
    expect(screen.getByText("Próximamente")).toBeInTheDocument(); // abierta sola
    expect(toggleColapsada).not.toHaveBeenCalled(); // ninguna escritura al set persistido
  });

  it("cerrar Agenda a mano durante un cierre hoy sobrevive a un refetch equivalente", async () => {
    const user = userEvent.setup();
    const { rerender } = render(
      <MemoryRouter><ToastProvider><ParaHoyCard data={CON_CIERRE_HOY} {...PROPS_BASE} /></ToastProvider></MemoryRouter>,
    );
    expect(screen.getByText("Próximamente")).toBeInTheDocument();

    await user.click(screen.getByText("Agenda"));
    expect(screen.queryByText("Próximamente")).not.toBeInTheDocument();

    // Refetch con el MISMO cierre (nueva referencia de objeto, mismo hayCierreHoy) --
    // el useLayoutEffect no debe reabrirla porque el valor no cambió.
    rerender(<MemoryRouter><ToastProvider><ParaHoyCard data={{ ...CON_CIERRE_HOY }} {...PROPS_BASE} /></ToastProvider></MemoryRouter>);
    expect(screen.queryByText("Próximamente")).not.toBeInTheDocument();
  });

  it("cuando el cierre desaparece, Agenda vuelve a leer la preferencia persistida (no queda pegada abierta)", () => {
    // colapsadas vacío = preferencia real del usuario es "plegada" (default).
    const { rerender } = render(
      <MemoryRouter><ToastProvider><ParaHoyCard data={CON_CIERRE_HOY} {...PROPS_BASE} colapsadas={new Set()} /></ToastProvider></MemoryRouter>,
    );
    expect(screen.getByText("Próximamente")).toBeInTheDocument(); // forzada abierta por el cierre

    rerender(<MemoryRouter><ToastProvider><ParaHoyCard data={SIN_CIERRE_HOY} {...PROPS_BASE} colapsadas={new Set()} /></ToastProvider></MemoryRouter>);
    expect(screen.queryByText("Próximamente")).not.toBeInTheDocument(); // vuelve a plegada, no queda "abierta" por inercia
  });
});
