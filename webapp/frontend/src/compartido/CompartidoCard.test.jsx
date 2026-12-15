import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { ToastProvider } from "@/components/Toast";
import { api } from "@/lib/api";
import CompartidoCard, { GastoLedgerForm } from "./CompartidoCard";

vi.mock("@/lib/api", () => ({
  api: {
    ledger: vi.fn(),
    ledgerRelaciones: vi.fn(),
    ledgerRecurrencias: vi.fn(),
    ledgerCompartido: vi.fn(),
    ledgerIntegrantes: vi.fn(),
    ledgerArchivarIntegrante: vi.fn(),
    ledgerReactivarIntegrante: vi.fn(),
    ledgerAgregarIntegrante: vi.fn(),
    ledgerEditarGasto: vi.fn(),
    ledgerLiquidar: vi.fn(),
    categorias: vi.fn(),
  },
}));

describe("CompartidoCard durante el corte a Postgres", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.ledgerRelaciones.mockResolvedValue({ relaciones: [{ user_id: "u-dani", full_name: "Daniela", first_name: "Daniela", group_id: "g-dani" }] });
    api.ledger.mockResolvedValue({
      persona: "u-martin", persona_nombre: "Martin", movimientos: [], saldados: [], papelera: [],
      saldos: {}, transferencias: {}, periodos: [], sincronizados_ahora: [],
    });
    api.ledgerRecurrencias.mockResolvedValue({ recurrencias: [] });
    api.ledgerIntegrantes.mockResolvedValue({
      integrantes: [
        { user_id: "u-martin", full_name: "Martin", first_name: "Martin", estado: "activo" },
        { user_id: "u-dani", full_name: "Daniela", first_name: "Daniela", estado: "activo" },
      ],
    });
    api.ledgerAgregarIntegrante.mockResolvedValue({ ok: true, nombre: "Bea", id: "u-bea", group_id: "g-bea" });
    api.ledgerEditarGasto.mockResolvedValue({ ok: true });
    api.categorias.mockResolvedValue({ categorias: ["Hogar", "Supermercado"] });
    // /api/ledger/compartido se arma con los mocks por persona de los tests:
    // el contrato es el mismo que los tres endpoints viejos juntos.
    api.ledgerCompartido.mockImplementation(async () => {
      const { relaciones } = await api.ledgerRelaciones();
      const por_persona = {};
      await Promise.all(relaciones.map(async (rel) => {
        const [ledger, rec] = await Promise.all([
          api.ledger(rel.user_id),
          api.ledgerRecurrencias(rel.user_id).catch(() => null),
        ]);
        por_persona[rel.user_id] = { ledger, recurrencias: rec ? rec.recurrencias : null };
      }));
      return { relaciones, por_persona };
    });
  });

  it("expone el estado del toggle recurrente con aria-pressed", async () => {
    const user = userEvent.setup();
    render(
      <ToastProvider>
        <GastoLedgerForm
          categorias={["Hogar"]}
          integrantes={["Martin", "Daniela"]}
          onGuardado={() => {}}
          onCancelar={() => {}}
        />
      </ToastProvider>,
    );

    const toggle = screen.getByRole("button", { name: /Es recurrente/ });
    expect(toggle).toHaveAttribute("aria-pressed", "false");
    await user.click(toggle);
    expect(toggle).toHaveAttribute("aria-pressed", "true");
  });

  it("muestra los integrantes existentes y permite agregar uno nuevo (ago-20, Postgres ya soporta el alta)", async () => {
    const user = userEvent.setup();
    render(<ToastProvider><CompartidoCard /></ToastProvider>);

    const abrirGestionar = await screen.findByText("Gestionar integrantes");
    await user.click(abrirGestionar);
    await waitFor(() => expect(api.ledgerIntegrantes).toHaveBeenCalledTimes(1));

    expect(screen.getAllByText("Daniela").length).toBeGreaterThan(0);

    await user.click(screen.getByRole("button", { name: "+ Agregar persona" }));
    await user.type(screen.getByLabelText("Nombre de la persona"), "Bea");
    await user.click(screen.getByRole("button", { name: "Agregar" }));

    await waitFor(() => expect(api.ledgerAgregarIntegrante).toHaveBeenCalledWith("Bea", undefined));
  });

  it("envia la version numerica del gasto al editar", async () => {
    const user = userEvent.setup();
    render(
      <ToastProvider>
        <GastoLedgerForm
          categorias={["Hogar"]}
          integrantes={["Martin", "Daniela"]}
          inicial={{
            id: "exp-1", descripcion: "Super", fecha: "18/08/2026", monto: 1000,
            moneda: "ARS", categoria: "Hogar", pagado_por: "Martin",
            participantes: ["Martin", "Daniela"], modo: "igual", splits: {},
            version: 7, actualizado_en: "2026-08-20T10:00:00+00:00",
          }}
          onGuardado={() => {}}
          onCancelar={() => {}}
        />
      </ToastProvider>,
    );

    await user.click(screen.getByRole("button", { name: "Guardar gasto" }));
    await waitFor(() => expect(api.ledgerEditarGasto).toHaveBeenCalledTimes(1));
    expect(api.ledgerEditarGasto.mock.calls[0][1]).toMatchObject({ version: "7" });
  });

  it("interpreta el punto de miles del monto (15.000 no es 15)", async () => {
    // Auditoría UX 11-nov-26: Number("15.000") daba 15 y se guardaba esa deuda.
    const user = userEvent.setup();
    render(
      <ToastProvider>
        <GastoLedgerForm
          categorias={["Hogar"]}
          integrantes={["Martin", "Daniela"]}
          inicial={{
            id: "exp-1", descripcion: "Super", fecha: "18/08/2026", monto: 1000,
            moneda: "ARS", categoria: "Hogar", pagado_por: "Martin",
            participantes: ["Martin", "Daniela"], modo: "igual", splits: {}, version: 1,
          }}
          onGuardado={() => {}}
          onCancelar={() => {}}
        />
      </ToastProvider>,
    );

    const monto = screen.getByLabelText("Monto", { exact: true });
    await user.clear(monto);
    await user.type(monto, "15.000");
    await user.click(screen.getByRole("button", { name: "Guardar gasto" }));
    await waitFor(() => expect(api.ledgerEditarGasto).toHaveBeenCalledTimes(1));
    expect(api.ledgerEditarGasto.mock.calls[0][1]).toMatchObject({ monto: 15000 });
  });

  it("separa gastos, recurrencias y papelera por contraparte cuando hay varias relaciones", async () => {
    api.ledgerRelaciones.mockResolvedValue({
      relaciones: [
        { user_id: "u-dani", full_name: "Daniela", first_name: "Daniela", group_id: "g-dani" },
        { user_id: "u-bea", full_name: "Bea", first_name: "Bea", group_id: "g-bea" },
      ],
    });
    api.ledger.mockImplementation((persona) => Promise.resolve({
      persona: "u-martin", persona_nombre: "Martin",
      movimientos: persona === "u-dani" ? [{
        id: "mov-dani", serie_id: "rec-dani", periodo: "ago-26", fecha: "20/08/2026",
        descripcion: "Cena con Dani", monto: 12000, moneda: "ARS", pagado_por: "u-martin",
        participantes: ["u-martin", "u-dani"], es_pago: false,
      }] : [{
        id: "mov-bea", serie_id: "rec-bea", periodo: "ago-26", fecha: "19/08/2026",
        descripcion: "Entradas con Bea", monto: 18000, moneda: "ARS", pagado_por: "u-bea",
        participantes: ["u-martin", "u-bea"], es_pago: false,
      }],
      saldados: [], saldos: {}, transferencias: {}, periodos: [],
      papelera: persona === "u-dani" ? [{
        id: "trash-dani", descripcion: "Taxi Dani", monto: 4000, moneda: "ARS",
        pagado_por: "u-martin", participantes: ["u-martin", "u-dani"],
      }] : [{
        id: "trash-bea", descripcion: "Taxi Bea", monto: 5000, moneda: "ARS",
        pagado_por: "u-bea", participantes: ["u-martin", "u-bea"],
      }],
    }));
    api.ledgerRecurrencias.mockImplementation((persona) => Promise.resolve({
      recurrencias: [{
        id: persona === "u-dani" ? "rec-dani" : "rec-bea",
        descripcion_base: persona === "u-dani" ? "Expensas Dani" : "Streaming Bea",
        tipo: "mensual", estado: "activa", mes_inicio: "ago-26", monto: 1000,
        moneda: "ARS", pagado_por: "u-martin", participantes: ["u-martin", persona],
      }],
    }));
    const user = userEvent.setup();
    render(<ToastProvider><CompartidoCard /></ToastProvider>);

    await user.click(await screen.findByRole("button", { name: "Gastos" }));
    const gastosDani = await screen.findByLabelText("Gastos con Daniela en ago-26");
    const gastosBea = screen.getByLabelText("Gastos con Bea en ago-26");
    expect(within(gastosDani).getByText("Cena con Dani")).toBeInTheDocument();
    expect(within(gastosDani).queryByText("Entradas con Bea")).not.toBeInTheDocument();
    expect(within(gastosBea).getByText("Entradas con Bea")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Daniela" }));
    expect(screen.queryByLabelText("Gastos con Daniela en ago-26")).not.toBeInTheDocument();
    expect(screen.getByText("Cena con Dani")).toBeInTheDocument();
    expect(screen.queryByText("Entradas con Bea")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Recurrencias" }));
    const recDani = await screen.findByLabelText("Recurrencias con Daniela");
    const recBea = screen.getByLabelText("Recurrencias con Bea");
    expect(within(recDani).getByText("Expensas Dani")).toBeInTheDocument();
    expect(within(recDani).queryByText("Streaming Bea")).not.toBeInTheDocument();
    expect(within(recBea).getByText("Streaming Bea")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Papelera/ }));
    const papeleraDani = await screen.findByLabelText("Papelera con Daniela");
    const papeleraBea = screen.getByLabelText("Papelera con Bea");
    expect(within(papeleraDani).getByText(/Taxi Dani/)).toBeInTheDocument();
    expect(within(papeleraDani).queryByText(/Taxi Bea/)).not.toBeInTheDocument();
    expect(within(papeleraBea).getByText(/Taxi Bea/)).toBeInTheDocument();

    // Guarda general (7-sep-26): ningún user_id crudo debería quedar
    // visible en ninguna de las 3 vistas que se pasaron arriba -- así se
    // hubiera agarrado el bug real de "Con u-dani-..." en el encabezado
    // de grupo de Gastos, que ninguna aserción puntual cubría.
    expect(document.body.textContent).not.toMatch(/u-dani|u-bea/);
  });

  it("muestra cuanto corresponde a cada uno en cada gasto, no solo el total (1-sep-26, pedido de Martin)", async () => {
    // Ids tipo UUID a proposito (no "Martin"/"Daniela" literal) -- el bug
    // real (7-sep-26) era mostrar el user_id crudo en vez del nombre
    // resuelto; con el mock usando el nombre como id, este test pasaba
    // igual aunque nombreDe() no se llamara nunca.
    api.ledger.mockResolvedValue({
      persona: "u-martin", persona_nombre: "Martin",
      movimientos: [
        {
          id: "mov-pago-martin", periodo: "ago-26", fecha: "20/08/2026",
          descripcion: "Super", monto: 12000, moneda: "ARS", pagado_por: "u-martin",
          participantes: ["u-martin", "u-dani"], modo: "igual",
          partes: { "u-martin": 6000, "u-dani": 6000 }, es_pago: false,
        },
        {
          id: "mov-pago-daniela", periodo: "ago-26", fecha: "21/08/2026",
          descripcion: "Cine", monto: 8000, moneda: "ARS", pagado_por: "u-dani",
          participantes: ["u-martin", "u-dani"], modo: "igual",
          partes: { "u-martin": 4000, "u-dani": 4000 }, es_pago: false,
        },
      ],
      saldados: [], saldos: {}, transferencias: {}, periodos: [], sincronizados_ahora: [],
    });
    const user = userEvent.setup();
    render(<ToastProvider><CompartidoCard /></ToastProvider>);

    await user.click(await screen.findByRole("button", { name: "Gastos" }));

    // Martin pago -- Daniela le debe su parte de ESE gasto.
    expect(await screen.findByText(/Daniela te debe.*6\.000/)).toBeInTheDocument();
    // Daniela pago -- Martin le debe su propia parte de ESE gasto.
    expect(screen.getByText(/Le deb[eé]s.*4\.000/)).toBeInTheDocument();
    // El total sigue visible, como dato secundario.
    expect(screen.getByText(/de.*12\.000.*total/)).toBeInTheDocument();
    expect(screen.getByText(/de.*8\.000.*total/)).toBeInTheDocument();
  });

  it("resuelve el user_id a nombre en la transferencia sugerida (7-sep-26, bug real: Dani vio el UUID crudo)", async () => {
    api.ledger.mockResolvedValue({
      persona: "u-martin", persona_nombre: "Martin", movimientos: [], saldados: [], papelera: [],
      saldos: { ARS: { "u-dani": 5000 } },
      transferencias: { ARS: [{ de: "u-dani", a: "u-martin", monto: 5000 }] },
      periodos: [], sincronizados_ahora: [],
    });
    const user = userEvent.setup();
    render(<ToastProvider><CompartidoCard /></ToastProvider>);

    await user.click(await screen.findByRole("button", { name: /Daniela/ }));

    // "Daniela" y "Martin" viven en spans separados alrededor de "le paga
    // a" -- confirmar que la fila renderizo (texto intermedio) alcanza,
    // junto con que el UUID crudo no aparece en ningun lado del documento.
    expect(await screen.findByText("le paga a")).toBeInTheDocument();
    expect(screen.queryByText(/u-dani/)).not.toBeInTheDocument();
    expect(screen.queryByText(/u-martin/)).not.toBeInTheDocument();
  });

  it("si falla un pago parcial, el panel sigue abierto con el monto tipeado (auditoría UX 10-nov-26)", async () => {
    api.ledger.mockResolvedValue({
      persona: "u-martin", persona_nombre: "Martin", movimientos: [], saldados: [], papelera: [],
      saldos: { ARS: { "u-dani": 5000 } },
      transferencias: { ARS: [{ de: "u-dani", a: "u-martin", monto: 5000 }] },
      periodos: [{ periodo: "ago-26", persona: "u-dani", moneda: "ARS", saldo: 5000, cerrado: false }],
      sincronizados_ahora: [],
    });
    api.ledgerLiquidar.mockRejectedValue(new Error("falló"));
    const user = userEvent.setup();
    render(<ToastProvider><CompartidoCard /></ToastProvider>);

    await user.click(await screen.findByRole("button", { name: /Daniela/ }));
    await user.click(await screen.findByRole("button", { name: "Ingresar pago" }));
    const input = screen.getByRole("textbox", { name: "Monto del pago" });
    await user.clear(input);
    await user.type(input, "2000");
    await user.click(screen.getByRole("button", { name: /^Ingresar pago .*2\.000/ }));

    expect(await screen.findByText(/Error al registrar el pago/)).toBeInTheDocument();
    expect(api.ledgerLiquidar).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("textbox", { name: "Monto del pago" })).toHaveValue("2000");
  });

  it("el pago interpreta el punto de miles (15.000 no es 15, auditoría 8-dic-26)", async () => {
    api.ledger.mockResolvedValue({
      persona: "u-martin", persona_nombre: "Martin", movimientos: [], saldados: [], papelera: [],
      saldos: { ARS: { "u-dani": 20000 } },
      transferencias: { ARS: [{ de: "u-dani", a: "u-martin", monto: 20000 }] },
      periodos: [{ periodo: "ago-26", persona: "u-dani", moneda: "ARS", saldo: 20000, cerrado: false }],
      sincronizados_ahora: [],
    });
    api.ledgerLiquidar.mockResolvedValue({ id: "lg-1" });
    const user = userEvent.setup();
    render(<ToastProvider><CompartidoCard /></ToastProvider>);

    await user.click(await screen.findByRole("button", { name: /Daniela/ }));
    await user.click(await screen.findByRole("button", { name: "Ingresar pago" }));
    const input = screen.getByRole("textbox", { name: "Monto del pago" });
    await user.clear(input);
    await user.type(input, "15.000");
    await user.click(screen.getByRole("button", { name: /^Ingresar pago .*15\.000/ }));

    await waitFor(() => expect(api.ledgerLiquidar).toHaveBeenCalledTimes(1));
    expect(api.ledgerLiquidar.mock.calls[0][0]).toMatchObject({ monto: 15000 });
  });

  it("resuelve el user_id a nombre en 'Meses saldados' (7-sep-26, mismo bug: faltaba nombreDe acá)", async () => {
    api.ledger.mockResolvedValue({
      persona: "u-martin", persona_nombre: "Martin", movimientos: [], saldados: [], papelera: [],
      saldos: {}, transferencias: {},
      periodos: [{ periodo: "ago-26", persona: "u-dani", moneda: "ARS", saldo: 0, cerrado: true }],
      sincronizados_ahora: [],
    });
    render(<ToastProvider><CompartidoCard /></ToastProvider>);

    expect(await screen.findByText(/Meses saldados/)).toBeInTheDocument();
    expect(screen.getByText(/Daniela/)).toBeInTheDocument();
    expect(screen.queryByText(/u-dani/)).not.toBeInTheDocument();
  });

  it("sin partes (datos viejos) muestra solo el total, sin romper", async () => {
    api.ledger.mockResolvedValue({
      persona: "Martin",
      movimientos: [{
        id: "mov-sin-partes", periodo: "ago-26", fecha: "20/08/2026",
        descripcion: "Super", monto: 12000, moneda: "ARS", pagado_por: "Martin",
        participantes: ["Martin", "Daniela"], modo: "igual", es_pago: false,
      }],
      saldados: [], saldos: {}, transferencias: {}, periodos: [], sincronizados_ahora: [],
    });
    const user = userEvent.setup();
    render(<ToastProvider><CompartidoCard /></ToastProvider>);

    await user.click(await screen.findByRole("button", { name: "Gastos" }));

    const fila = (await screen.findByText("Super")).parentElement.parentElement;
    expect(within(fila).getByText(/\$\s?12\.000/)).toBeInTheDocument();
    expect(screen.queryByText(/te debe/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Le deb[eé]s/)).not.toBeInTheDocument();
  });

  it("un mes saldado a $0 no queda en 'Meses pendientes' aunque no se haya cerrado explícitamente (2-sep-26, bug real reportado por Martin)", async () => {
    // ago-26 ya se saldó (saldo 0) pero nunca se clickeó "Mover a
    // sep-26" (cerrado=false) -- sep-26 sigue con saldo real. Antes,
    // mesesPendientesDePersona solo filtraba por `cerrado`, no por
    // saldo, así que ago-26 seguía listado sin nada que hacer ahí.
    api.ledger.mockResolvedValue({
      persona: "Martin", movimientos: [], saldados: [], papelera: [],
      saldos: { ARS: { Daniela: 5000 } },
      periodos: [
        { periodo: "ago-26", moneda: "ARS", persona: "Daniela", saldo: 0, cerrado: false },
        { periodo: "sep-26", moneda: "ARS", persona: "Daniela", saldo: 5000, cerrado: false },
      ],
      transferencias: {}, sincronizados_ahora: [],
    });
    const user = userEvent.setup();
    render(<ToastProvider><CompartidoCard /></ToastProvider>);

    await user.click(await screen.findByRole("button", { name: /Daniela/ }));

    expect(await screen.findByText("sep-26 · ARS")).toBeInTheDocument();
    expect(screen.queryByText("ago-26 · ARS")).not.toBeInTheDocument();
  });

  it("Saldar mes queda deshabilitado mientras el pago está en curso, sin duplicar el pedido (code review, 4-sep-26)", async () => {
    // Bug real encontrado en review: el ConfirmDialog cerraba (setConfirmandoSaldarMes(null))
    // ANTES de esperar la respuesta, así que el botón "Saldar mes" volvía a
    // quedar clickeable mientras ledgerLiquidar seguía en vuelo.
    api.ledger.mockResolvedValue({
      persona: "Martin", movimientos: [], saldados: [], papelera: [],
      saldos: { ARS: { Daniela: 5000 } },
      periodos: [{ periodo: "ago-26", moneda: "ARS", persona: "Daniela", saldo: 5000, cerrado: false }],
      transferencias: {}, sincronizados_ahora: [],
    });
    let resolverLiquidar;
    api.ledgerLiquidar.mockReturnValue(new Promise((r) => { resolverLiquidar = r; }));
    const user = userEvent.setup();
    render(<ToastProvider><CompartidoCard /></ToastProvider>);

    await user.click(await screen.findByRole("button", { name: /Daniela/ }));
    await user.click(await screen.findByRole("button", { name: "Saldar mes" }));
    await user.click(screen.getByRole("button", { name: "Confirmar" }));

    expect(api.ledgerLiquidar).toHaveBeenCalledTimes(1);
    const boton = await screen.findByRole("button", { name: "Saldar mes" });
    expect(boton).toBeDisabled();

    await user.click(boton); // disabled -- no debe disparar un segundo pedido
    expect(api.ledgerLiquidar).toHaveBeenCalledTimes(1);

    resolverLiquidar({});
    await waitFor(() => expect(boton).not.toBeDisabled());
  });

  it("los grupos de 'Otros gastos' (meses ya saldados) se pueden plegar y no muestran los otros meses de una (2-sep-26, pedido de Martin)", async () => {
    api.ledger.mockResolvedValue({
      persona: "Martin",
      movimientos: [
        {
          id: "mov-nuevo", periodo: "sep-26", fecha: "02/09/2026",
          descripcion: "MERPAGOCOT", monto: 20000, moneda: "ARS", pagado_por: "Martin",
          participantes: ["Martin", "Daniela"], modo: "igual",
          partes: { Martin: 10000, Daniela: 10000 }, es_pago: false,
        },
        {
          id: "mov-viejo", periodo: "ago-26", fecha: "18/08/2026",
          descripcion: "MODOQRI*AXION CONG", monto: 40000, moneda: "ARS", pagado_por: "Martin",
          participantes: ["Martin", "Daniela"], modo: "igual",
          partes: { Martin: 20000, Daniela: 20000 }, es_pago: false,
        },
      ],
      saldados: [], papelera: [], saldos: { ARS: { Daniela: 30000 } },
      periodos: [], transferencias: {}, sincronizados_ahora: [],
    });
    const user = userEvent.setup();
    render(<ToastProvider><CompartidoCard /></ToastProvider>);

    await user.click(await screen.findByRole("button", { name: /Daniela/ }));
    await screen.findByText("Gastos con Daniela");

    // El mes más reciente (sep-26) arranca expandido -- mismo criterio
    // que "Meses pendientes" (el primero de la lista). Los demás, plegados.
    expect(await screen.findByText("MERPAGOCOT")).toBeInTheDocument();
    expect(screen.queryByText("MODOQRI*AXION CONG")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /ago-26/ }));

    expect(await screen.findByText("MODOQRI*AXION CONG")).toBeInTheDocument();
    // Abrir ago-26 pliega sep-26 -- un solo mes abierto a la vez.
    expect(screen.queryByText("MERPAGOCOT")).not.toBeInTheDocument();
  });

  it("abrir 'Editar' en un gasto hace scroll al formulario (2-sep-26, bug real: se abría arriba de todo, fuera de vista)", async () => {
    api.ledger.mockResolvedValue({
      persona: "Martin",
      movimientos: [{
        id: "mov-1", periodo: "ago-26", fecha: "18/08/2026",
        descripcion: "Super", monto: 12000, moneda: "ARS", pagado_por: "Martin",
        participantes: ["Martin", "Daniela"], modo: "igual", es_pago: false,
      }],
      saldados: [], saldos: {}, transferencias: {}, periodos: [], sincronizados_ahora: [],
    });
    const scrollSpy = vi.spyOn(Element.prototype, "scrollIntoView").mockImplementation(() => {});
    const user = userEvent.setup();
    render(<ToastProvider><CompartidoCard /></ToastProvider>);

    await user.click(await screen.findByRole("button", { name: "Gastos" }));
    await screen.findByText("Super");
    expect(scrollSpy).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Editar" }));

    expect(await screen.findByRole("button", { name: "Guardar gasto" })).toBeInTheDocument();
    expect(scrollSpy).toHaveBeenCalledWith(expect.objectContaining({ block: "start" }));
    scrollSpy.mockRestore();
  });
  it("'Editar todas las futuras' no deja 'Esta y las siguientes' pegado en el siguiente 'Editar' (7-oct-26)", async () => {
    api.ledger.mockResolvedValue({
      persona: "u-martin", persona_nombre: "Martin",
      movimientos: [
        { id: "mov-rec", serie_id: "rec-1", ocurrencia_n: 1, periodo: "ago-26", fecha: "18/08/2026",
          descripcion: "Expensas", monto: 1000, moneda: "ARS", pagado_por: "u-martin",
          participantes: ["u-martin", "u-dani"], modo: "igual", es_pago: false },
        { id: "mov-suelto", serie_id: "rec-2", ocurrencia_n: 2, periodo: "ago-26", fecha: "19/08/2026",
          descripcion: "Super", monto: 500, moneda: "ARS", pagado_por: "u-martin",
          participantes: ["u-martin", "u-dani"], modo: "igual", es_pago: false },
      ],
      saldados: [], saldos: {}, transferencias: {}, periodos: [], sincronizados_ahora: [], papelera: [],
    });
    api.ledgerRecurrencias.mockResolvedValue({ recurrencias: [{
      id: "rec-1", descripcion_base: "Expensas", tipo: "mensual", estado: "activa",
      mes_inicio: "ago-26", monto: 1000, moneda: "ARS", pagado_por: "u-martin",
    }] });
    const user = userEvent.setup();
    render(<ToastProvider><CompartidoCard /></ToastProvider>);
    // Hay otros botones "Esta y las siguientes" (eliminar); el del toggle es el único con aria-pressed.
    const toggleFuturas = async () => (await screen.findAllByRole("button", { name: "Esta y las siguientes" }))
      .find((b) => b.hasAttribute("aria-pressed"));

    await user.click(await screen.findByRole("button", { name: "Recurrencias" }));
    await user.click(await screen.findByRole("button", { name: "Editar" }));
    expect(await toggleFuturas()).toHaveAttribute("aria-pressed", "true");

    // Sin guardar ni cancelar, se abre el "Editar" de otro gasto suelto.
    const filaSuelto = (await screen.findByText("Super")).closest("div[class*='py-']") || document.body;
    await user.click(within(filaSuelto).getAllByRole("button", { name: "Editar" })[0]);

    expect(await toggleFuturas()).toHaveAttribute("aria-pressed", "false");
  });

  it("si falla la carga de recurrencias avisa y ofrece reintentar, no dice 'Sin compromisos activos' (8-oct-26)", async () => {
    api.ledgerRecurrencias.mockRejectedValueOnce(new Error("boom"));
    const user = userEvent.setup();
    render(<ToastProvider><CompartidoCard /></ToastProvider>);

    await user.click(await screen.findByRole("button", { name: "Recurrencias" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("No se pudieron cargar los compromisos");
    expect(screen.queryByText("Sin compromisos activos")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Reintentar" }));
    expect(await screen.findByText("Sin compromisos activos")).toBeInTheDocument();
  });

  it("si el reintento de recurrencias falla por completo anuncia el error y conserva el foco", async () => {
    api.ledgerRecurrencias.mockRejectedValueOnce(new Error("boom"));
    const user = userEvent.setup();
    render(<ToastProvider><CompartidoCard /></ToastProvider>);

    await user.click(await screen.findByRole("button", { name: "Recurrencias" }));
    const reintentar = await screen.findByRole("button", { name: "Reintentar" });
    api.ledgerCompartido.mockRejectedValueOnce(new Error("sin red"));
    await user.click(reintentar);

    const alerta = await screen.findByRole("alert");
    expect(alerta).toHaveTextContent("sin red");
    await waitFor(() => expect(alerta).toHaveFocus());

    // Hallazgo real (11-oct-26): este error global ocultaba TODO el
    // contenido de la card -- incluido el botón "Reintentar" que lo había
    // disparado -- sin dejar ninguna forma de recuperarse sin salir de la
    // pantalla. Ahora el bloque del error trae su propio botón estable.
    await user.click(await screen.findByRole("button", { name: "Reintentar" }));
    expect(await screen.findByText("Sin compromisos activos")).toBeInTheDocument();
  });
});
