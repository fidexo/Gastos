import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { ToastProvider } from "@/components/Toast";
import { HistorialMovimientosCard, LedgerPendientesBanner, MovimientoPendienteRow, SubirResumenCards } from "./Registros";

// "Hoy confiable" (ago-26): estados de MovimientoPendienteRow -- éxito
// normal (confirmación inline + salida), error (reintentable), advertencia
// (bloqueo defensivo en sesión), doble envío (guard síncrono con useRef).
vi.mock("@/lib/api", () => ({
  api: {
    aceptarMovimiento: vi.fn(),
    movimientosHistorial: vi.fn().mockResolvedValue([]),
    reabrirMovimiento: vi.fn(),
    deshacerCargaMovimiento: vi.fn(),
    movimientosPendientesLedger: vi.fn().mockResolvedValue([]),
    reintentarLedgerMovimiento: vi.fn(),
    rechazarMovimiento: vi.fn(),
    vincularMovimiento: vi.fn(),
    cargarManual: vi.fn(),
    // Integrantes de Gastos Compartidos (25-ago-26, migracion del ledger a
    // Postgres) -- reemplaza a PERSONAS_LEDGER (lista hardcodeada) para el
    // selector de "compartido con". "Daniela" fija para que los tests de
    // modalidad/cuotas (que sí comparten) tengan una opción real que elegir.
    ledgerRelaciones: vi.fn().mockResolvedValue({
      relaciones: [{ user_id: "rel-daniela", full_name: "Daniela", first_name: "Daniela", group_id: "g-1" }],
    }),
    importarPdfResumen: vi.fn(),
    reanudarPdfResumen: vi.fn().mockResolvedValue(null),
    confirmarPdfResumenVisto: vi.fn(),
    tarjetasClasificar: vi.fn(),
    tarjetasPendientes: vi.fn().mockResolvedValue({ pendientes: [] }),
  },
}));

import { api } from "@/lib/api";
import { mesActual, sumarMes } from "@/common/dates";

// categoria_sugerida presente en el fixture por defecto -- así los tests
// de abajo (que no son sobre la selección de categoría en sí) no dependen
// de interactuar con el Select. El caso "sin sugerencia" (24-ago-26: debe
// arrancar vacío y exigir elegir, ya no defaultear a categorias[0]) tiene
// su propio test dedicado más abajo.
const MOV = { fuente: "MP", id: "1", tipo: "gasto", detalle: "Kiosco", monto: "5000", categoria_sugerida: "Supermercado" };

describe("LedgerPendientesBanner", () => {
  it("muestra el pendiente y reintenta solo el ledger", async () => {
    api.movimientosPendientesLedger.mockResolvedValueOnce([
      { id: "mov-1", detalle: "Cena", monto: "10000" },
    ]);
    api.reintentarLedgerMovimiento.mockResolvedValueOnce({ ok: true, ledger_id: "exp-1" });
    const onResuelto = vi.fn();
    const user = userEvent.setup();
    render(<ToastProvider><LedgerPendientesBanner onResuelto={onResuelto} /></ToastProvider>);

    expect(await screen.findByText("Hay gastos que no se pudieron compartir")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Reintentar/ }));

    await waitFor(() => expect(api.reintentarLedgerMovimiento).toHaveBeenCalledWith("mov-1"));
    await waitFor(() => expect(screen.queryByText("Cena")).not.toBeInTheDocument());
    expect(onResuelto).toHaveBeenCalledTimes(1);
  });

  it("si falla mantiene visible el pendiente y el error", async () => {
    api.movimientosPendientesLedger.mockResolvedValueOnce([
      { id: "mov-1", detalle: "Cena", monto: "10000" },
    ]);
    api.reintentarLedgerMovimiento.mockRejectedValueOnce(new Error("Postgres caído"));
    const user = userEvent.setup();
    render(<ToastProvider><LedgerPendientesBanner /></ToastProvider>);

    await user.click(await screen.findByRole("button", { name: /Reintentar/ }));
    expect(await screen.findByText("Postgres caído")).toBeInTheDocument();
    expect(screen.getByText("Cena")).toBeInTheDocument();
  });
});

describe("HistorialMovimientosCard", () => {
  it("actualiza Para hoy después de reabrir un movimiento ignorado", async () => {
    api.movimientosHistorial
      .mockResolvedValueOnce([{ id: "mov-1", estado: "IGNORADO", detalle: "Cena", fuente: "MP", monto: 10000 }])
      .mockResolvedValueOnce([]);
    api.reabrirMovimiento.mockResolvedValueOnce({ ok: true });
    const onResuelto = vi.fn();
    const user = userEvent.setup();

    render(<ToastProvider><HistorialMovimientosCard onResuelto={onResuelto} /></ToastProvider>);
    await user.click(await screen.findByRole("button", { name: "Volver a pendiente" }));

    await waitFor(() => expect(api.reabrirMovimiento).toHaveBeenCalledWith("mov-1"));
    expect(onResuelto).toHaveBeenCalledTimes(1);
  });

  it("tras un fallo, el reintento exitoso muestra la lista (no queda en error)", async () => {
    api.movimientosHistorial
      .mockRejectedValueOnce(new Error("boom"))
      .mockResolvedValueOnce([{ id: "mov-1", estado: "CARGADO", detalle: "Cena", fuente: "MP", monto: 10 }]);
    const user = userEvent.setup();

    render(<ToastProvider><HistorialMovimientosCard /></ToastProvider>);
    await user.click(await screen.findByRole("button", { name: /Reintentar/ }));

    expect(await screen.findByText("Cena")).toBeInTheDocument();
    expect(screen.queryByText(/Error: boom/)).not.toBeInTheDocument();
  });
});

function renderFila(props = {}) {
  return render(
    <ToastProvider>
      <MovimientoPendienteRow mov={MOV} categorias={["Supermercado"]} mes="jul-26" {...props} />
    </ToastProvider>
  );
}

// Rediseño 11-dic-26: la fila carga de un toque solo cuando no queda nada por
// decidir; el resto (cuotas sugeridas, transferencias, Mis Pagos, sin
// categoría) se resuelve en el panel que abre "Revisar" o el nombre.
async function abrirPanel(user, detalle = "Kiosco") {
  const revisar = screen.queryByRole("button", { name: `Revisar ${detalle}` });
  await user.click(revisar || screen.getByRole("button", { name: detalle }));
  return screen.getByRole("dialog");
}
const botonCargarPanel = (panel) => within(panel).getByRole("button", { name: /^Cargar \$|^Elegí|^Escribí|^Contá|^Indicá|^Los / });

describe("MovimientoPendienteRow", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.useFakeTimers({ shouldAdvanceTime: true });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("éxito normal desde la fila: confirmación inline, retiro tras la animación y contador vía onResuelto", async () => {
    api.aceptarMovimiento.mockResolvedValue({ fila: 42, descripcion: "Kiosco", categoria: "Supermercado", monto: 5000 });
    const onResuelto = vi.fn();
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderFila({ onResuelto });

    await user.click(screen.getByRole("button", { name: "Cargar Kiosco" }));
    await waitFor(() => expect(api.aceptarMovimiento).toHaveBeenCalled());
    expect(api.aceptarMovimiento.mock.calls[0][1]).toMatchObject({ categoria: "Supermercado", es_compra_cuotas: false });

    // Confirmación en la MISMA fila, no solo un toast.
    expect(await screen.findByText(/Cargado · \$\s?5\.000 · Supermercado/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Deshacer/ })).toBeInTheDocument();
    await vi.advanceTimersByTimeAsync(1400 + 180);
    expect(onResuelto).not.toHaveBeenCalled();

    await vi.advanceTimersByTimeAsync(5000);
    expect(onResuelto).toHaveBeenCalledWith("1");
    expect(onResuelto).toHaveBeenCalledTimes(1);
  });

  it("Deshacer después de cargar deshace la carga completa y la fila vuelve con lo elegido", async () => {
    api.aceptarMovimiento.mockResolvedValue({ fila: 42, descripcion: "Kiosco", categoria: "Supermercado", monto: 5000 });
    api.deshacerCargaMovimiento.mockResolvedValue({ ok: true, ajustes: [], gastos_borrados: 1 });
    const onResuelto = vi.fn();
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderFila({ onResuelto });
    await waitFor(() => expect(screen.getByRole("button", { name: "Compartir Kiosco" })).not.toBeDisabled());
    await user.click(screen.getByRole("button", { name: "Compartir Kiosco" }));
    await user.click(await screen.findByRole("button", { name: /Con Daniela/ }));

    await user.click(screen.getByRole("button", { name: "Cargar Kiosco" }));
    await user.click(await screen.findByRole("button", { name: /Deshacer/ }));

    await waitFor(() => expect(api.deshacerCargaMovimiento).toHaveBeenCalledWith("1"));
    // Vuelve editable y conserva el compartido elegido.
    expect(await screen.findByRole("button", { name: /Compartido con Daniela/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Cargar Kiosco" })).not.toBeDisabled();
    await vi.advanceTimersByTimeAsync(8000);
    expect(onResuelto).not.toHaveBeenCalled();
  });

  it("si deshacer la carga falla, avisa y la fila se retira igual", async () => {
    api.aceptarMovimiento.mockResolvedValue({ fila: 42, descripcion: "Kiosco", categoria: "Supermercado", monto: 5000 });
    const err = new Error("Este consumo ya lo confirmó el resumen: editalo desde Movimientos.");
    err.status = 409;
    api.deshacerCargaMovimiento.mockRejectedValue(err);
    const onResuelto = vi.fn();
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderFila({ onResuelto });

    await user.click(screen.getByRole("button", { name: "Cargar Kiosco" }));
    await user.click(await screen.findByRole("button", { name: /Deshacer/ }));
    await waitFor(() => expect(api.deshacerCargaMovimiento).toHaveBeenCalledWith("1"));
    await vi.advanceTimersByTimeAsync(1400 + 180);
    expect(onResuelto).toHaveBeenCalledWith("1");
  });

  it("si deshacer la carga falla por Compartido ocupado, la fila se queda para reintentar (14-dic-26)", async () => {
    api.aceptarMovimiento.mockResolvedValue({ fila: 42, descripcion: "Kiosco", categoria: "Supermercado", monto: 5000 });
    const err = new Error("Compartido está ocupado con otro cambio; probá de nuevo en unos segundos.");
    err.status = 409;
    err.detail = { codigo: "ocupado", mensaje: err.message };
    api.deshacerCargaMovimiento.mockRejectedValueOnce(err).mockResolvedValueOnce({ ok: true, ajustes: [] });
    const onResuelto = vi.fn();
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderFila({ onResuelto });

    await user.click(screen.getByRole("button", { name: "Cargar Kiosco" }));
    await user.click(await screen.findByRole("button", { name: /Deshacer/ }));
    await waitFor(() => expect(api.deshacerCargaMovimiento).toHaveBeenCalledTimes(1));
    await vi.advanceTimersByTimeAsync(1400 + 180);
    expect(onResuelto).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: /Deshacer/ }));
    await waitFor(() => expect(api.deshacerCargaMovimiento).toHaveBeenCalledTimes(2));
    expect(await screen.findByRole("button", { name: "Cargar Kiosco" })).toBeInTheDocument();
    await vi.advanceTimersByTimeAsync(8000);
    expect(onResuelto).not.toHaveBeenCalled();
  });

  it("sin categoria_sugerida: la fila pide Revisar y el panel no deja cargar hasta elegir (10-sep-26)", async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderFila({ mov: { ...MOV, categoria_sugerida: undefined } });

    expect(screen.queryByRole("button", { name: "Cargar Kiosco" })).not.toBeInTheDocument();
    expect(screen.getByText("Elegí una categoría")).toBeInTheDocument();
    const panel = await abrirPanel(user);
    expect(botonCargarPanel(panel)).toBeDisabled();

    await user.click(within(panel).getByRole("button", { name: "Supermercado" }));
    expect(botonCargarPanel(panel)).toHaveTextContent(/Cargar \$\s?5\.000/);
    await user.click(botonCargarPanel(panel));
    await waitFor(() => expect(api.aceptarMovimiento).toHaveBeenCalled());
    expect(api.aceptarMovimiento.mock.calls[0][1]).toMatchObject({ categoria: "Supermercado" });
  });

  it("'Otra' categoría pide el nombre y lo manda", async () => {
    api.aceptarMovimiento.mockResolvedValue({ fila: 42, descripcion: "Kiosco", monto: 5000 });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderFila();
    const panel = await abrirPanel(user);

    await user.click(within(panel).getByRole("button", { name: /Otra/ }));
    expect(botonCargarPanel(panel)).toBeDisabled();
    await user.type(within(panel).getByLabelText("Nombre de la categoría nueva"), "Mascotas");
    await user.click(botonCargarPanel(panel));
    await waitFor(() => expect(api.aceptarMovimiento).toHaveBeenCalled());
    expect(api.aceptarMovimiento.mock.calls[0][1]).toMatchObject({ categoria: "Mascotas" });
  });

  it("muestra la fecha real del gasto cuando el backend la manda", () => {
    renderFila({ mov: { ...MOV, fecha_real: "21/06/2026" } });
    expect(screen.getByText(/21\/06\/2026/)).toBeInTheDocument();
  });

  it("no rompe si no hay fecha_real (movimientos viejos sin el campo)", () => {
    renderFila();
    expect(screen.getByText("Kiosco")).toBeInTheDocument();
  });

  it("marca como transferencia recibida cuando el tipo viene sin el prefijo (mp_watcher/gmail_watcher_webapp)", async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderFila({ mov: { ...MOV, tipo: "recibida", detalle: "MERCADOLIBRE S.R.L." } });
    expect(screen.getByText("Transferencia recibida")).toBeInTheDocument();
    const panel = await abrirPanel(user, "MERCADOLIBRE S.R.L.");
    expect(within(panel).getByLabelText("¿Qué fue?")).toBeInTheDocument();
  });

  it("marca como transferencia enviada cuando el tipo viene sin el prefijo", () => {
    renderFila({ mov: { ...MOV, tipo: "enviada" } });
    expect(screen.getByText("Transferencia enviada")).toBeInTheDocument();
  });

  it("no muestra el aviso de transferencia para un gasto normal", () => {
    renderFila();
    expect(screen.queryByText(/Transferencia/)).not.toBeInTheDocument();
  });

  it("una transferencia se revisa en el panel: permite corregir la descripción, sin toggle de cuotas", async () => {
    api.aceptarMovimiento.mockResolvedValue({ descripcion: "Alquiler agosto", monto: -5000 });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderFila({ mov: { ...MOV, tipo: "transferencia_recibida", detalle: "Transferencia de Ana" } });

    expect(screen.queryByRole("button", { name: "Cargar Transferencia de Ana" })).not.toBeInTheDocument();
    const panel = await abrirPanel(user, "Transferencia de Ana");
    expect(within(panel).queryByText("¿Compra en cuotas?")).not.toBeInTheDocument();
    const campo = within(panel).getByLabelText("¿Qué fue?");
    expect(campo).toHaveValue("Transferencia de Ana");
    await user.clear(campo);
    expect(botonCargarPanel(panel)).toHaveTextContent("Contá qué fue");
    await user.type(campo, "Alquiler agosto");
    await user.click(botonCargarPanel(panel));

    await waitFor(() => expect(api.aceptarMovimiento).toHaveBeenCalled());
    expect(api.aceptarMovimiento.mock.calls[0][1]).toMatchObject({ descripcion: "Alquiler agosto", es_compra_cuotas: false });
  });

  it("desmontar durante la confirmación cancela la salida pendiente", async () => {
    api.aceptarMovimiento.mockResolvedValue({ fila: 42, descripcion: "Kiosco", categoria: "Supermercado", monto: 5000 });
    const onResuelto = vi.fn();
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    const vista = renderFila({ onResuelto });

    await user.click(screen.getByRole("button", { name: "Cargar Kiosco" }));
    expect(await screen.findByText(/Cargado ·/)).toBeInTheDocument();

    vista.unmount();
    await vi.advanceTimersByTimeAsync(1400 + 180);

    expect(onResuelto).not.toHaveBeenCalled();
  });

  it("error desde la fila: queda el aviso con Reintentar en la fila", async () => {
    api.aceptarMovimiento.mockRejectedValueOnce(new Error("Sheets caído"));
    const onResuelto = vi.fn();
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderFila({ onResuelto });

    await user.click(screen.getByRole("button", { name: "Cargar Kiosco" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Sheets caído");
    expect(screen.getByRole("button", { name: "Cargar Kiosco" })).not.toBeDisabled();
    expect(onResuelto).not.toHaveBeenCalled();

    api.aceptarMovimiento.mockResolvedValueOnce({ fila: 42, descripcion: "Kiosco", categoria: "Supermercado", monto: 5000 });
    await user.click(screen.getByRole("button", { name: /Reintentar/ }));
    await waitFor(() => expect(api.aceptarMovimiento).toHaveBeenCalledTimes(2));
  });

  it("error desde el panel: el panel queda abierto con el error", async () => {
    api.aceptarMovimiento.mockRejectedValueOnce(new Error("Sheets caído"));
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderFila();
    const panel = await abrirPanel(user);

    await user.click(botonCargarPanel(panel));
    expect(await within(panel).findByRole("alert")).toHaveTextContent("Sheets caído");
    expect(botonCargarPanel(panel)).not.toBeDisabled();
  });

  // 409 (auditoría UX 21-oct-26, hallazgo real): otro dispositivo/pestaña ya
  // resolvió el movimiento mientras esta fila seguía abierta -- se trata como
  // un desenlace resuelto: se muestra el motivo real y la fila se retira sola.
  it("409 al cargar: se muestra el motivo real y la fila se retira sola (no queda trabada)", async () => {
    const conflicto = new Error("Este movimiento ya está 'CARGADO'.");
    conflicto.status = 409;
    api.aceptarMovimiento.mockRejectedValueOnce(conflicto);
    const onResuelto = vi.fn();
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderFila({ onResuelto });

    await user.click(screen.getByRole("button", { name: "Cargar Kiosco" }));

    expect(await screen.findByText("Este movimiento ya está 'CARGADO'.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Cargar Kiosco" })).not.toBeInTheDocument();
    expect(onResuelto).not.toHaveBeenCalled();

    await vi.advanceTimersByTimeAsync(1400 + 180);
    expect(onResuelto).toHaveBeenCalledWith("1");
    expect(onResuelto).toHaveBeenCalledTimes(1);
  });

  it("409 al ignorar: mismo tratamiento -- se retira sola en vez de quedar trabada", async () => {
    const conflicto = new Error("Este movimiento ya está 'IGNORADO'.");
    conflicto.status = 409;
    api.rechazarMovimiento.mockRejectedValueOnce(conflicto);
    const onResuelto = vi.fn();
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderFila({ onResuelto });

    await user.click(screen.getByRole("button", { name: "Ignorar Kiosco" }));

    expect(await screen.findByText("Este movimiento ya está 'IGNORADO'.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Deshacer/ })).not.toBeInTheDocument();
    expect(onResuelto).not.toHaveBeenCalled();

    await vi.advanceTimersByTimeAsync(1400 + 180);
    expect(onResuelto).toHaveBeenCalledWith("1");
    expect(onResuelto).toHaveBeenCalledTimes(1);
  });

  it("advertencia: fila bloqueada, onAdvertencia se llama y onResuelto nunca se dispara", async () => {
    api.aceptarMovimiento.mockResolvedValue({
      fila: 42, descripcion: "Kiosco", categoria: "Supermercado", monto: 5000,
      advertencia: "El gasto se cargó, pero no pude marcar el movimiento como resuelto en la planilla.",
    });
    const onResuelto = vi.fn();
    const onAdvertencia = vi.fn();
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderFila({ onResuelto, onAdvertencia });

    await user.click(screen.getByRole("button", { name: "Cargar Kiosco" }));

    expect(await screen.findByText("Kiosco · $ 5.000")).toBeInTheDocument();
    expect(screen.getAllByText(/no pude marcar el movimiento/).length).toBeGreaterThan(0);
    expect(onAdvertencia).toHaveBeenCalledWith("1");
    expect(screen.queryByRole("button", { name: /^Cargar / })).not.toBeInTheDocument();

    await vi.advanceTimersByTimeAsync(5000);
    expect(onResuelto).not.toHaveBeenCalled(); // nunca se programa salida
  });

  // Auditoría UX 4-dic-26: el 500 "El gasto se cargó, pero no pude
  // actualizar el diccionario..." dejaba "Cargar" habilitado mientras el
  // texto pedía no volver a cargarlo.
  it("500 con el gasto ya cargado: se trata como advertencia, sin botón Cargar", async () => {
    const yaCargado = new Error("El gasto se cargó, pero no pude actualizar el diccionario de categorías. (Código: abc)");
    yaCargado.status = 500;
    api.aceptarMovimiento.mockRejectedValueOnce(yaCargado);
    const onResuelto = vi.fn();
    const onAdvertencia = vi.fn();
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderFila({ onResuelto, onAdvertencia });

    await user.click(screen.getByRole("button", { name: "Cargar Kiosco" }));

    await waitFor(() => expect(onAdvertencia).toHaveBeenCalledWith("1"));
    expect(screen.getAllByText(/no pude actualizar el diccionario/).length).toBeGreaterThan(0);
    expect(screen.queryByRole("button", { name: /^Cargar / })).not.toBeInTheDocument();
    await vi.advanceTimersByTimeAsync(5000);
    expect(onResuelto).not.toHaveBeenCalled();
  });

  it("advertido=true bloquea desde el montaje, sin depender de resultado local", async () => {
    renderFila({ advertido: true });

    expect(screen.getByText(/Carga registrada, actualización pendiente/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Cargar / })).not.toBeInTheDocument();
    expect(api.aceptarMovimiento).not.toHaveBeenCalled();
  });

  it("doble click en Cargar dispara un solo POST", async () => {
    let resolver;
    api.aceptarMovimiento.mockReturnValue(new Promise((r) => { resolver = r; }));
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderFila();

    const boton = screen.getByRole("button", { name: "Cargar Kiosco" });
    // Dos clicks antes de que la promesa resuelva -- el guard síncrono
    // (useRef, no solo el `disabled` que reacciona un render después) debe
    // frenar el segundo antes de que dispare un segundo request.
    await user.click(boton);
    await user.click(boton);

    expect(api.aceptarMovimiento).toHaveBeenCalledTimes(1);
    resolver({ fila: 42, descripcion: "Kiosco", categoria: "Supermercado", monto: 5000 });
    await waitFor(() => expect(screen.getByText(/Cargado ·/)).toBeInTheDocument());
  });

  it("compartir desde la fila: elige la persona, muestra tu parte y manda mitad y mitad", async () => {
    api.aceptarMovimiento.mockResolvedValue({ fila: 42, descripcion: "Kiosco", monto: 5000 });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderFila();
    await waitFor(() => expect(screen.getByRole("button", { name: "Compartir Kiosco" })).not.toBeDisabled());

    await user.click(screen.getByRole("button", { name: "Compartir Kiosco" }));
    await user.click(await screen.findByRole("button", { name: /Con Daniela/ }));
    const pill = screen.getByRole("button", { name: /Compartido con Daniela/ });
    expect(pill).toHaveTextContent(/tu parte \$\s?2\.500/);

    await user.click(screen.getByRole("button", { name: "Cargar Kiosco" }));
    await waitFor(() => expect(api.aceptarMovimiento).toHaveBeenCalled());
    expect(api.aceptarMovimiento.mock.calls[0][1]).toMatchObject({
      compartido_con: "rel-daniela", compartido_tipo: "%", compartido_valor: 50, recurrencia_tipo: "unico",
    });
  });

  it("panel: reparto por porcentaje actualiza tu parte y exige que sume 100", async () => {
    api.aceptarMovimiento.mockResolvedValue({ fila: 42, descripcion: "Kiosco", monto: 5000 });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderFila();
    await waitFor(() => expect(api.ledgerRelaciones).toHaveBeenCalled());
    const panel = await abrirPanel(user);

    expect(within(panel).queryByRole("group", { name: /^Modalidad/ })).not.toBeInTheDocument();
    await user.click(await within(panel).findByRole("button", { name: "Con Daniela" }));
    await user.click(within(panel).getByRole("button", { name: "Porcentaje" }));
    await user.type(within(panel).getByLabelText("Porcentaje para Vos"), "30");
    expect(botonCargarPanel(panel)).toHaveTextContent("Los % tienen que sumar 100");
    await user.type(within(panel).getByLabelText("Porcentaje para Daniela"), "70");
    expect(screen.getByRole("button", { name: /Compartido con Daniela/ })).toHaveTextContent(/tu parte \$\s?1\.500/);
    await user.click(botonCargarPanel(panel));
    await waitFor(() => expect(api.aceptarMovimiento).toHaveBeenCalled());
    expect(api.aceptarMovimiento.mock.calls[0][1]).toMatchObject({ compartido_tipo: "%", compartido_valor: 70 });
  });

  it("Varios meses manda cantidad y Cada mes manda una serie abierta", async () => {
    api.aceptarMovimiento.mockResolvedValue({ fila: 42, descripcion: "Kiosco", monto: 5000 });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    const primera = renderFila();
    await waitFor(() => expect(api.ledgerRelaciones).toHaveBeenCalled());
    let panel = await abrirPanel(user);

    await user.click(await within(panel).findByRole("button", { name: "Con Daniela" }));
    expect(within(panel).getByRole("button", { name: "Solo esta vez" })).toHaveAttribute("aria-pressed", "true");
    await user.click(within(panel).getByRole("button", { name: "Varios meses" }));
    const cantidad = within(panel).getByLabelText("¿Cuántos meses?");
    await user.clear(cantidad);
    await user.type(cantidad, "4");
    await user.click(botonCargarPanel(panel));
    await waitFor(() => expect(api.aceptarMovimiento).toHaveBeenCalled());
    expect(api.aceptarMovimiento.mock.calls[0][1]).toMatchObject({
      recurrencia_tipo: "fija", recurrencia_cantidad: 4,
    });

    primera.unmount();
    vi.clearAllMocks();
    api.aceptarMovimiento.mockResolvedValue({ fila: 42, descripcion: "Kiosco", monto: 5000 });
    api.ledgerRelaciones.mockResolvedValue({
      relaciones: [{ id: "rel-daniela", nombre: "Daniela", group_id: "g-1" }],
    });
    renderFila();
    await waitFor(() => expect(api.ledgerRelaciones).toHaveBeenCalled());
    panel = await abrirPanel(user);
    await user.click(await within(panel).findByRole("button", { name: "Con Daniela" }));
    await user.click(within(panel).getByRole("button", { name: "Cada mes" }));
    expect(within(panel).queryByLabelText("¿Cuántos meses?")).not.toBeInTheDocument();
    await user.click(botonCargarPanel(panel));
    await waitFor(() => expect(api.aceptarMovimiento).toHaveBeenCalled());
    expect(api.aceptarMovimiento.mock.calls[0][1]).toMatchObject({ recurrencia_tipo: "mensual" });
    expect(api.aceptarMovimiento.mock.calls[0][1].recurrencia_cantidad).toBeUndefined();
  });

  it("es_compra_cuotas: con cuotas sugeridas la fila pide Revisar y en el panel 'No' viene marcado (10-sep-26)", async () => {
    // Martin pidió un default real de "No" (decisión informada, no una
    // regresión). Desde el 11-dic-26 la fila no ofrece cargar de un toque
    // cuando el resumen sugiere cuotas: la sugerencia es información, no
    // decisión (falso positivo real: CINE FAN BLACK).
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderFila({ mov: { ...MOV, cuotas: 18, cuota_actual: 10 } });
    expect(screen.queryByRole("button", { name: "Cargar Kiosco" })).not.toBeInTheDocument();
    expect(screen.getByText("Sugiere 18 cuotas")).toBeInTheDocument();

    const panel = await abrirPanel(user);
    expect(botonCargarPanel(panel)).not.toBeDisabled();
    expect(within(panel).getByRole("button", { name: "Sí" })).toHaveAttribute("aria-pressed", "false");
    expect(within(panel).getByRole("button", { name: "No" })).toHaveAttribute("aria-pressed", "true");
    expect(within(panel).getByText(/El resumen sugiere 10\/18 cuotas/)).toBeInTheDocument();
  });

  it("es_compra_cuotas=true: solo manda el booleano, sin pedir números (10-sep-26)", async () => {
    api.aceptarMovimiento.mockResolvedValue({ fila: 42, descripcion: "Cine Fan Black", categoria: "Supermercado", monto: 12000 });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderFila({ mov: { ...MOV, cuotas: 18, cuota_actual: 10 } });
    const panel = await abrirPanel(user);

    expect(within(panel).queryByLabelText("Cuota actual")).not.toBeInTheDocument();
    await user.click(within(panel).getByRole("button", { name: "Sí" }));
    await user.click(botonCargarPanel(panel));

    await waitFor(() => expect(api.aceptarMovimiento).toHaveBeenCalled());
    const body = api.aceptarMovimiento.mock.calls[0][1];
    expect(body.es_compra_cuotas).toBe(true);
    expect(body.cuota_actual).toBeUndefined();
    expect(body.cuotas_total).toBeUndefined();
  });

  it("el mes sugerido por el cierre viene elegido y se puede cambiar", async () => {
    api.aceptarMovimiento.mockResolvedValue({ fila: 42, descripcion: "Kiosco", monto: 5000 });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    const sugerido = mesActual();
    const otro = sumarMes(sugerido, 1);
    renderFila({ mov: { ...MOV, mes_sugerido: sugerido } });
    const panel = await abrirPanel(user);

    const grupo = within(panel).getByRole("group", { name: "Mes de carga" });
    expect(within(grupo).getByRole("button", { name: new RegExp(sugerido.replace("-", " ")) })).toHaveAttribute("aria-pressed", "true");
    await user.click(within(grupo).getByRole("button", { name: new RegExp(otro.replace("-", " ")) }));
    await user.click(botonCargarPanel(panel));
    await waitFor(() => expect(api.aceptarMovimiento).toHaveBeenCalled());
    expect(api.aceptarMovimiento.mock.calls[0][1]).toMatchObject({ mes: otro });
  });

  it("ignorar: guard en vuelo, fila con Deshacer y retiro recién después", async () => {
    let resolver;
    api.rechazarMovimiento.mockReturnValue(new Promise((r) => { resolver = r; }));
    const onResuelto = vi.fn();
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderFila({ onResuelto });

    await user.click(screen.getByRole("button", { name: "Ignorar Kiosco" }));
    expect(api.rechazarMovimiento).toHaveBeenCalledWith("1");
    expect(screen.getByRole("button", { name: "Cargar Kiosco" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Ignorar Kiosco" })).toBeDisabled();

    resolver({ ok: true });
    expect(await screen.findByRole("button", { name: /Deshacer/ })).toBeInTheDocument();
    await vi.advanceTimersByTimeAsync(1400 + 180);
    expect(onResuelto).not.toHaveBeenCalled();

    await vi.advanceTimersByTimeAsync(5000);
    expect(onResuelto).toHaveBeenCalledWith("1");
    expect(api.rechazarMovimiento).toHaveBeenCalledTimes(1);
  });

  it("Deshacer un ignorado lo reabre y la fila vuelve, sin retirarse", async () => {
    api.rechazarMovimiento.mockResolvedValue({ ok: true });
    api.reabrirMovimiento.mockResolvedValue({ ok: true });
    const onResuelto = vi.fn();
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderFila({ onResuelto });

    await user.click(screen.getByRole("button", { name: "Ignorar Kiosco" }));
    await user.click(await screen.findByRole("button", { name: /Deshacer/ }));

    await waitFor(() => expect(api.reabrirMovimiento).toHaveBeenCalledWith("1"));
    expect(await screen.findByRole("button", { name: "Cargar Kiosco" })).not.toBeDisabled();
    await vi.advanceTimersByTimeAsync(8000);
    expect(onResuelto).not.toHaveBeenCalled();
  });
});

describe("MovimientoPendienteRow - revisión de Codex (11-dic-26)", () => {
  beforeEach(() => vi.clearAllMocks());

  it("doble toque en Deshacer manda un solo /reabrir y la fila queda", async () => {
    api.rechazarMovimiento.mockResolvedValue({ ok: true });
    let resolver;
    api.reabrirMovimiento.mockReturnValue(new Promise((r) => { resolver = r; }));
    const onResuelto = vi.fn();
    const user = userEvent.setup();
    renderFila({ onResuelto });

    await user.click(screen.getByRole("button", { name: "Ignorar Kiosco" }));
    const deshacer = await screen.findByRole("button", { name: /Deshacer/ });
    fireEvent.click(deshacer);
    fireEvent.click(deshacer);
    expect(api.reabrirMovimiento).toHaveBeenCalledTimes(1);
    resolver({ ok: true });
    expect(await screen.findByRole("button", { name: "Cargar Kiosco" })).toBeInTheDocument();
    expect(onResuelto).not.toHaveBeenCalled();
  });

  it("transferencia recibida (monto negativo): el reparto por montos valida contra el valor absoluto", async () => {
    api.aceptarMovimiento.mockResolvedValue({ descripcion: "Asado", monto: -5000 });
    const user = userEvent.setup();
    renderFila({ mov: { ...MOV, tipo: "recibida", detalle: "Asado", monto: "-5000" } });
    await waitFor(() => expect(api.ledgerRelaciones).toHaveBeenCalled());
    const panel = await abrirPanel(user, "Asado");

    await user.click(await within(panel).findByRole("button", { name: "Con Daniela" }));
    await user.click(within(panel).getByRole("button", { name: "Montos" }));
    await user.type(within(panel).getByLabelText("Monto para Vos"), "2000");
    await user.type(within(panel).getByLabelText("Monto para Daniela"), "3000");
    expect(botonCargarPanel(panel)).not.toBeDisabled();
    await user.click(botonCargarPanel(panel));
    await waitFor(() => expect(api.aceptarMovimiento).toHaveBeenCalled());
    expect(api.aceptarMovimiento.mock.calls[0][1]).toMatchObject({ compartido_tipo: "$", compartido_valor: 3000 });
  });

  it("una parte negativa no deja cargar aunque la suma dé el total", async () => {
    const user = userEvent.setup();
    renderFila();
    await waitFor(() => expect(api.ledgerRelaciones).toHaveBeenCalled());
    const panel = await abrirPanel(user);

    await user.click(await within(panel).findByRole("button", { name: "Con Daniela" }));
    await user.click(within(panel).getByRole("button", { name: "Porcentaje" }));
    await user.type(within(panel).getByLabelText("Porcentaje para Vos"), "110");
    await user.type(within(panel).getByLabelText("Porcentaje para Daniela"), "-10");
    expect(botonCargarPanel(panel)).toBeDisabled();
  });
});

describe("MovimientoPendienteRow - vínculo con gasto fijo de Mis Pagos", () => {
  const VINCULO = { concepto: "expensas", label: "Expensas", mes: "oct-26", monto_cargado: 322406, exacto: true };
  const MOV_EXP = { ...MOV, tipo: "enviada", detalle: "CONS DE PROP FICCION 1000", monto: "322406" };
  const DET = MOV_EXP.detalle;

  beforeEach(() => {
    vi.clearAllMocks();
    api.vincularMovimiento.mockResolvedValue({ ok: true, pago_registrado: true, label: "Expensas", mes: "oct-26" });
  });

  it("la fila avisa el posible pago y no ofrece cargar ni compartir de un toque", () => {
    renderFila({ mov: { ...MOV_EXP, vinculo_fijo: VINCULO } });
    expect(screen.getByText("¿Pago de Expensas?")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: `Cargar ${DET}` })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: `Compartir ${DET}` })).not.toBeInTheDocument();
  });

  it("monto exacto: Vincular usa el endpoint de vínculo (pago + VINCULADO) y no lo rechaza", async () => {
    const onVinculado = vi.fn();
    const user = userEvent.setup();
    renderFila({ mov: { ...MOV_EXP, vinculo_fijo: VINCULO }, onVinculado });
    const panel = await abrirPanel(user, DET);
    await user.click(within(panel).getByRole("button", { name: /Vincular con Expensas/ }));
    await waitFor(() => expect(api.vincularMovimiento).toHaveBeenCalledWith("1", { concepto: "expensas", mes: "oct-26" }));
    expect(api.rechazarMovimiento).not.toHaveBeenCalled();
    expect(api.cargarManual).not.toHaveBeenCalled();
    expect((await screen.findAllByText(/marcado pagado/)).length).toBeGreaterThan(0);
    // Hoy vuelve a pedir sus datos para mostrar el pago sin recargar.
    await waitFor(() => expect(onVinculado).toHaveBeenCalled(), { timeout: 4000 });
  });

  it("si falla el vínculo, el movimiento queda y se ve el error", async () => {
    api.vincularMovimiento.mockRejectedValue(new Error("Error de red transitorio."));
    const user = userEvent.setup();
    renderFila({ mov: { ...MOV_EXP, vinculo_fijo: VINCULO } });
    const panel = await abrirPanel(user, DET);
    await user.click(within(panel).getByRole("button", { name: /Vincular con Expensas/ }));
    expect(await within(panel).findByRole("alert")).toHaveTextContent(/Error de red/);
  });

  it("monto distinto: Usar el nuevo valor lo reemplaza en Mis Pagos y luego vincula", async () => {
    api.cargarManual.mockResolvedValue({ ok: true });
    const user = userEvent.setup();
    renderFila({ mov: { ...MOV_EXP, monto: "330000", vinculo_fijo: { ...VINCULO, exacto: false } } });
    const panel = await abrirPanel(user, DET);
    await user.click(within(panel).getByRole("button", { name: /Usar lo que salió/ }));
    await waitFor(() => expect(api.vincularMovimiento).toHaveBeenCalledWith("1", { concepto: "expensas", mes: "oct-26" }));
    expect(api.cargarManual).toHaveBeenCalledWith(
      { concepto: "expensas", mes: "oct-26", monto: "330000", accion: "reemplazar" });
  });

  it("monto distinto: Dejar el valor anterior solo vincula", async () => {
    const user = userEvent.setup();
    renderFila({ mov: { ...MOV_EXP, monto: "330000", vinculo_fijo: { ...VINCULO, exacto: false } } });
    const panel = await abrirPanel(user, DET);
    await user.click(within(panel).getByRole("button", { name: /Dejar lo que cargaste/ }));
    await waitFor(() => expect(api.vincularMovimiento).toHaveBeenCalled());
    expect(api.cargarManual).not.toHaveBeenCalled();
  });

  it("Es otro gasto muestra el formulario normal de carga", async () => {
    const user = userEvent.setup();
    renderFila({ mov: { ...MOV_EXP, vinculo_fijo: VINCULO } });
    const panel = await abrirPanel(user, DET);
    await user.click(within(panel).getByRole("button", { name: "No, es otro gasto" }));
    expect(within(panel).getByLabelText("¿Qué fue?")).toBeInTheDocument();
    expect(botonCargarPanel(panel)).toBeInTheDocument();
  });

  it("monto distinto: si 'Usar' actualiza Mis Pagos pero el vínculo falla, oculta 'Es otro gasto' (bug real 25-oct-26: evitaba doble conteo)", async () => {
    api.cargarManual.mockResolvedValue({ ok: true });
    api.vincularMovimiento.mockRejectedValue(new Error("Error de red transitorio."));
    const user = userEvent.setup();
    renderFila({ mov: { ...MOV_EXP, monto: "330000", vinculo_fijo: { ...VINCULO, exacto: false } } });
    const panel = await abrirPanel(user, DET);

    await user.click(within(panel).getByRole("button", { name: /Usar lo que salió/ }));

    await waitFor(() => expect(api.cargarManual).toHaveBeenCalled());
    expect(await within(panel).findByRole("alert")).toHaveTextContent(/Ya actualicé Mis Pagos/);
    expect(within(panel).queryByRole("button", { name: "No, es otro gasto" })).not.toBeInTheDocument();
    // Auditoría UX 28-oct-26: el texto ya no pregunta "¿Cuál queda?".
    expect(within(panel).getByRole("status")).toHaveTextContent(/Falta terminar de vincular/);
    expect(within(panel).getByRole("status")).not.toHaveTextContent(/Cuál queda/);
  });
});

// Bug real (26-ago-26): las tarjetas por clasificar sólo vivían en memoria
// del frontend (la respuesta de ESE upload) -- salir de Registros y volver
// las hacía desaparecer sin forma de retomarlas. Ahora se recargan del
// servidor (fincheck.card_pending) al montar, sin depender de haber subido
// un PDF en esta misma sesión de la pestaña.
describe("SubirResumenCards", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.importarPdfResumen.mockReset();
    api.reanudarPdfResumen.mockReset().mockResolvedValue(null);
    api.tarjetasPendientes.mockReset().mockResolvedValue({ pendientes: [] });
  });

  it("al montar, trae las tarjetas pendientes persistidas del servidor (no solo las del último upload)", async () => {
    api.tarjetasPendientes.mockResolvedValue({
      pendientes: [{ banco: "VISA", identificador: "7102", nombre_pdf: "FERREYRA BEA", monto_texto: "28.111,00" }],
    });
    render(<ToastProvider><SubirResumenCards onSubido={() => {}} /></ToastProvider>);

    expect(await screen.findByText(/"FERREYRA BEA"/)).toBeInTheDocument();
    expect(api.tarjetasPendientes).toHaveBeenCalledTimes(1);
  });

  it("avisa por toast si falla la carga, en vez de dejar la lista vacía en silencio (auditoría UX 21-sep-26, hallazgo real)", async () => {
    api.tarjetasPendientes.mockRejectedValue(new Error("Sheets caído"));

    render(<ToastProvider><SubirResumenCards onSubido={() => {}} /></ToastProvider>);

    expect(await screen.findByText(/No pude cargar las tarjetas pendientes de clasificar: Sheets caído/))
      .toBeInTheDocument();
  });

  it("un upload que resuelve después del desmontaje no duplica resultado ni refresh", async () => {
    let resolverUpload;
    const resultado = {
      tipo: "VISA", consumos: 1, titular_coincide: true, reconciliado: true,
      resueltos_por_mail: [], resueltos_por_cuota: [],
    };
    api.importarPdfResumen.mockReturnValue(new Promise((resolve) => { resolverUpload = resolve; }));
    const onSubidoViejo = vi.fn();
    const vistaVieja = render(
      <ToastProvider><SubirResumenCards onSubido={onSubidoViejo} /></ToastProvider>,
    );
    fireEvent.change(vistaVieja.container.querySelector('input[type="file"]'), {
      target: { files: [new File(["pdf"], "visa.pdf", { type: "application/pdf" })] },
    });
    await waitFor(() => expect(api.importarPdfResumen).toHaveBeenCalledTimes(1));
    vistaVieja.unmount();

    api.reanudarPdfResumen.mockResolvedValueOnce(resultado);
    const onSubidoNuevo = vi.fn();
    render(<ToastProvider><SubirResumenCards onSubido={onSubidoNuevo} /></ToastProvider>);
    resolverUpload(resultado);

    await waitFor(() => expect(onSubidoNuevo).toHaveBeenCalledTimes(1));
    expect(onSubidoViejo).not.toHaveBeenCalled();
    expect(api.confirmarPdfResumenVisto).toHaveBeenCalledTimes(1);
  });

  it("en cola/procesando ofrece 'Seguir usando la app'; mientras sube, no (28-nov-26)", async () => {
    let fase;
    let resolverUpload;
    api.importarPdfResumen.mockImplementation((_archivo, _consent, onEstado) => {
      fase = onEstado;
      onEstado("uploading");
      return new Promise((resolve) => { resolverUpload = resolve; });
    });
    const onSubido = vi.fn();
    const user = userEvent.setup();
    const vista = render(<ToastProvider><SubirResumenCards onSubido={onSubido} /></ToastProvider>);
    await act(async () => {}); // que termine la recuperación de job del montaje

    fireEvent.change(vista.container.querySelector('input[type="file"]'), {
      target: { files: [new File(["pdf"], "visa.pdf", { type: "application/pdf" })] },
    });
    expect(await screen.findByText("Subiendo el resumen...")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Seguir usando la app" })).not.toBeInTheDocument();

    act(() => fase("queued"));
    const seguir = await screen.findByRole("button", { name: "Seguir usando la app" });
    seguir.focus();
    // Pasar de "en cola" a "procesando" no le saca el foco al botón.
    act(() => fase("processing"));
    expect(seguir).toHaveFocus();
    await user.click(seguir);

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.getByText(/Procesando el resumen en segundo plano/)).toBeInTheDocument();
    // El foco no cae al <body> al cerrar el cartel (auditorías UI 29-nov/2-dic-26).
    expect(screen.getByText(/Procesando el resumen en segundo plano/).closest('[role="status"]')).toHaveFocus();

    resolverUpload({
      tipo: "VISA", consumos: 1, titular_coincide: true, reconciliado: true,
      resueltos_por_mail: [], resueltos_por_cuota: [],
    });
    await waitFor(() => expect(onSubido).toHaveBeenCalledTimes(1));
    expect(screen.queryByText(/Procesando el resumen en segundo plano/)).not.toBeInTheDocument();
  });

  it("al volver con el resumen en segundo plano no reaparece el cartel bloqueante (3-dic-26)", async () => {
    let fase;
    let terminar;
    api.pdfEnSegundoPlano = vi.fn().mockReturnValue(true);
    api.reanudarPdfResumen.mockImplementationOnce((onEstado) => {
      fase = onEstado;
      onEstado("queued");
      return new Promise((resolve) => { terminar = resolve; });
    });
    render(<ToastProvider><SubirResumenCards onSubido={vi.fn()} /></ToastProvider>);

    expect(await screen.findByText(/Procesando el resumen en segundo plano/)).toBeInTheDocument();
    act(() => fase("processing"));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    await act(async () => terminar(null));
    delete api.pdfEnSegundoPlano;
  });

  it("reintentar un job fallido que sigue procesándose muestra 'en proceso' en vez de error", async () => {
    const fallo = Object.assign(new Error("falló"), { pdfJobFailed: true, pdfJobId: "job-1" });
    const pendiente = Object.assign(new Error("pendiente"), { pdfJobPending: true, pdfJobId: "job-1" });
    api.importarPdfResumen.mockRejectedValueOnce(fallo);
    api.reintentarPdfResumen = vi.fn().mockRejectedValueOnce(pendiente);
    const user = userEvent.setup();
    const vista = render(<ToastProvider><SubirResumenCards onSubido={() => {}} /></ToastProvider>);

    fireEvent.change(vista.container.querySelector('input[type="file"]'), {
      target: { files: [new File(["pdf"], "visa.pdf", { type: "application/pdf" })] },
    });
    await user.click(await screen.findByRole("button", { name: "Reintentar" }));

    expect(await screen.findByText(/Seguimos procesando tu resumen/)).toBeInTheDocument();
    expect(screen.queryByText(/No pude reintentar el resumen/)).not.toBeInTheDocument();
  });

  it("conserva el archivo para reintentar si falla después de autorizar un banco desconocido", async () => {
    const archivo = new File(["pdf"], "otro-banco.pdf", { type: "application/pdf" });
    api.importarPdfResumen
      .mockResolvedValueOnce({ requiere_consentimiento: true })
      .mockRejectedValueOnce(new Error("timeout"));
    const user = userEvent.setup();
    const vista = render(<ToastProvider><SubirResumenCards onSubido={() => {}} /></ToastProvider>);

    fireEvent.change(vista.container.querySelector('input[type="file"]'), {
      target: { files: [archivo] },
    });
    await user.click(await screen.findByRole("button", { name: "Autorizar" }));

    expect(await screen.findByRole("button", { name: "Reintentar" })).toBeInTheDocument();
    expect(screen.getByText(/otro-banco\.pdf.*quedó listo/)).toBeInTheDocument();
    expect(api.importarPdfResumen).toHaveBeenLastCalledWith(archivo, true, expect.any(Function));
  });

  it("marca visto el job al enviar un banco desconocido a revisión (23-sep-26, gap real: era el único de los 4 caminos que no lo hacía)", async () => {
    const archivo = new File(["pdf"], "otro-banco.pdf", { type: "application/pdf" });
    api.importarPdfResumen
      .mockResolvedValueOnce({ requiere_consentimiento: true })
      .mockResolvedValueOnce({ enviado_para_revision: true });
    const user = userEvent.setup();
    const vista = render(<ToastProvider><SubirResumenCards onSubido={() => {}} /></ToastProvider>);

    fireEvent.change(vista.container.querySelector('input[type="file"]'), {
      target: { files: [archivo] },
    });
    await screen.findByRole("button", { name: "Autorizar" });
    // El primer intento (requiere_consentimiento) ya se marca visto por el
    // camino existente de procesarArchivo -- es un job propio, con su
    // propio job_id (el backend lo hashea distinto según `consentimiento`,
    // ver webapp/backend/pdf_import.py). Lo que faltaba era el ack del
    // SEGUNDO job, el de la confirmación real.
    expect(api.confirmarPdfResumenVisto).toHaveBeenCalledTimes(1);

    await user.click(screen.getByRole("button", { name: "Autorizar" }));

    expect(await screen.findByText(/Gracias, lo vamos a revisar/)).toBeInTheDocument();
    expect(api.confirmarPdfResumenVisto).toHaveBeenCalledTimes(2);
  });
});

describe("HistorialMovimientosCard - deshacer carga (11-dic-26)", () => {
  beforeEach(() => vi.clearAllMocks());

  it("un cargado ofrece Deshacer carga, pide confirmar y avisa el ajuste", async () => {
    api.movimientosHistorial.mockResolvedValue([
      { id: "m-1", detalle: "Cena", monto: "10000", estado: "CARGADO", fuente: "MP" },
    ]);
    api.deshacerCargaMovimiento.mockResolvedValue({
      ok: true, gastos_borrados: 0,
      ajustes: [{ periodo_original: "nov-26", periodo_ajuste: "dic-26", monto: 5000 }],
    });
    const onResuelto = vi.fn();
    const user = userEvent.setup();
    render(<ToastProvider><HistorialMovimientosCard onResuelto={onResuelto} /></ToastProvider>);

    await user.click(await screen.findByRole("button", { name: "Deshacer la carga de Cena" }));
    expect(api.deshacerCargaMovimiento).not.toHaveBeenCalled();
    const titulo = await screen.findByText("¿Deshacer esta carga?");
    await user.click(within(titulo.parentElement).getByRole("button", { name: "Deshacer carga" }));

    await waitFor(() => expect(api.deshacerCargaMovimiento).toHaveBeenCalledWith("m-1"));
    expect(await screen.findByText(/quedó un ajuste en dic-26/)).toBeInTheDocument();
    expect(onResuelto).toHaveBeenCalled();
  });

  it("un ignorado no ofrece Deshacer carga", async () => {
    api.movimientosHistorial.mockResolvedValue([
      { id: "m-2", detalle: "Kiosco", monto: "500", estado: "IGNORADO", fuente: "MP" },
    ]);
    render(<ToastProvider><HistorialMovimientosCard /></ToastProvider>);
    expect(await screen.findByRole("button", { name: /Volver a pendiente/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Deshacer la carga/ })).not.toBeInTheDocument();
  });
});

describe("HistorialMovimientosCard - avisos vinculados (10-dic-26)", () => {
  beforeEach(() => { vi.clearAllMocks(); });

  it("un vinculado dice a qué gasto fijo fue y se puede reabrir", async () => {
    api.movimientosHistorial.mockResolvedValue([
      { id: "v1", fuente: "BNA", detalle: "CONS DE PROP FICCION 1000", monto: "308514", estado: "VINCULADO",
        vinculo: { concepto: "expensas", mes: "dic-26", label: "Expensas" } },
      { id: "c1", fuente: "MP", detalle: "Kiosco", monto: "5000", estado: "CARGADO" },
    ]);
    api.reabrirMovimiento.mockResolvedValue({ ok: true, pago_quitado: true });
    render(<ToastProvider><HistorialMovimientosCard /></ToastProvider>);

    expect(await screen.findByText("Vinculado a Expensas (dic-26) en Mis Pagos")).toBeInTheDocument();
    expect(screen.getByText("Cargado en Movs")).toBeInTheDocument();
    expect(screen.queryByText("Rechazado")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Volver a pendiente" }));
    await waitFor(() => expect(api.reabrirMovimiento).toHaveBeenCalledWith("v1"));
    expect(await screen.findByText(/quité su pago de Mis Pagos/)).toBeInTheDocument();
  });

  it("reabrir un vinculado sin pago propio no dice que lo quitó (11-dic-26)", async () => {
    api.movimientosHistorial.mockResolvedValue([
      { id: "v1", fuente: "BNA", detalle: "Expensas", monto: "308514", estado: "VINCULADO",
        vinculo: { concepto: "expensas", mes: "dic-26", label: "Expensas" } },
    ]);
    api.reabrirMovimiento.mockResolvedValue({ ok: true, pago_quitado: false });
    render(<ToastProvider><HistorialMovimientosCard /></ToastProvider>);

    await userEvent.click(await screen.findByRole("button", { name: "Volver a pendiente" }));
    expect(await screen.findByText(/Mis Pagos no cambia/)).toBeInTheDocument();
    expect(screen.queryByText(/quité su pago/)).not.toBeInTheDocument();
  });
});
