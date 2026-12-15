import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ToastProvider } from "@/components/Toast";
import { SubirResumenCards, TarjetasIdentificadasCard } from "./Registros";

vi.mock("@/lib/api", () => ({
  api: {
    importarPdfResumen: vi.fn(),
    tarjetasPendientes: vi.fn().mockResolvedValue({ pendientes: [] }),
    tarjetasSignatures: vi.fn().mockResolvedValue({ signatures: [] }),
    tarjetasClasificar: vi.fn(),
    ledgerRelaciones: vi.fn().mockResolvedValue({ relaciones: [{ id: "rel-bea", nombre: "Bea", group_id: "g-1" }] }),
  },
}));
import { api } from "@/lib/api";

beforeEach(() => {
  vi.clearAllMocks();
});

// 24-ago-26: el import de PDF ahora hace bastante más por request
// (CATEGORÍAS/CUOTAS/RESUMEN/VENCIMIENTOS/cruce contra mails, todo antes
// de responder) -- sin un aviso explícito, la demora se confundía con un
// fallo (pedido real de Martin). El botón solo cambiaba a un spinner
// chico, fácil de no notar.
describe("SubirResumenCards: aviso mientras procesa el PDF", () => {
  const elegirArchivo = async (user) => {
    const archivo = new File(["contenido"], "resumen.pdf", { type: "application/pdf" });
    const input = document.querySelector('input[type="file"]');
    await user.upload(input, archivo);
  };

  it("muestra un mensaje explícito mientras dura la carga, no solo el spinner del botón", async () => {
    let resolver;
    api.importarPdfResumen.mockImplementation((_archivo, _consentimiento, onEstado) => {
      onEstado("queued");
      return new Promise((r) => { resolver = r; });
    });
    const user = userEvent.setup();
    render(<ToastProvider><SubirResumenCards onSubido={() => {}} /></ToastProvider>);

    expect(screen.queryByText(/Procesando el resumen/)).not.toBeInTheDocument();
    await elegirArchivo(user);
    // Etapa 3 del checklist de completitud (26-ago-26): modal bloqueante,
    // título y aviso en elementos separados -- no un solo texto corrido.
    expect(screen.getByText(/Resumen en cola/)).toBeInTheDocument();
    expect(screen.getByText(/Podés cerrar/)).toBeInTheDocument();

    resolver({ titular_coincide: true, consumos: 1, tipo: "VISA", reconciliado: true });
    await screen.findByText(/quedaron pendientes/); // el toast de éxito confirma que ya resolvió
    expect(screen.queryByText(/Procesando el resumen/)).not.toBeInTheDocument();
  });

  it("el mensaje desaparece también si la carga falla", async () => {
    api.importarPdfResumen.mockRejectedValueOnce(new Error("Sheets caído"));
    const user = userEvent.setup();
    render(<ToastProvider><SubirResumenCards onSubido={() => {}} /></ToastProvider>);

    await elegirArchivo(user);
    await screen.findByText(/No pude leer el PDF: Sheets caído/);
    expect(screen.queryByText(/Procesando el resumen/)).not.toBeInTheDocument();
  });

  it("si el polling termina pero el job sigue vivo deja un aviso persistente y no informa un fallo", async () => {
    const error = new Error("El resumen sigue procesándose.");
    error.pdfJobId = "job-vivo";
    error.pdfJobPending = true;
    api.importarPdfResumen.mockRejectedValueOnce(error);
    const user = userEvent.setup();
    render(<ToastProvider><SubirResumenCards onSubido={() => {}} /></ToastProvider>);

    await elegirArchivo(user);

    const aviso = (await screen.findByText(/Seguimos procesando tu resumen/)).closest('[role="status"]');
    expect(aviso).toHaveTextContent(/Seguimos procesando tu resumen/);
    expect(aviso).toHaveTextContent(/No hace falta volver a subirlo/);
    expect(screen.queryByText(/No pude leer el PDF/)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Reintentar" })).not.toBeInTheDocument();
  });

  it("deja visible el resultado contable y avisa si Hoy no se actualizó", async () => {
    api.importarPdfResumen.mockResolvedValueOnce({
      titular_coincide: true, tipo: "MASTERCARD", mes: "sep-26",
      fecha_cierre: "2026-08-27", fecha_vencimiento: "2026-09-07",
      total_declarado: 1269518, saldo_actual: 1338512.47, consumos: 0, reconciliado: true,
      vencimiento_actualizado: false, todo_reconocido: false,
      campos_completos: { fecha_vencimiento: true, fecha_cierre: true, saldo_actual: false },
      resueltos_por_mail: [{ id: "mail-1" }], resueltos_por_cuota: [],
    });
    const user = userEvent.setup();
    render(<ToastProvider><SubirResumenCards onSubido={() => {}} /></ToastProvider>);

    await elegirArchivo(user);

    expect(await screen.findByText("Resumen procesado con observaciones")).toBeInTheDocument();
    expect(screen.getByText("07/09/2026")).toBeInTheDocument();
    expect(screen.getByText(/1\.338\.512/)).toBeInTheDocument();
    expect(screen.getByText("No se actualizó el vencimiento en Hoy.")).toBeInTheDocument();
    expect(screen.getByText(/Campos no reconocidos: saldo actual/)).toBeInTheDocument();
  });
});

describe("SubirResumenCards: reintentar sin volver a elegir el archivo (24-ago-26)", () => {
  const elegirArchivo = async (user, nombre = "resumen.pdf") => {
    const archivo = new File(["contenido"], nombre, { type: "application/pdf" });
    const input = document.querySelector('input[type="file"]');
    await user.upload(input, archivo);
  };

  it("un fallo de red deja un botón Reintentar que reenvía el mismo archivo sin volver a elegirlo", async () => {
    api.importarPdfResumen.mockRejectedValueOnce(new Error("La subida tardó demasiado (¿señal débil?). Podés reintentar con el mismo archivo."));
    const user = userEvent.setup();
    render(<ToastProvider><SubirResumenCards onSubido={() => {}} /></ToastProvider>);

    expect(screen.queryByRole("button", { name: "Reintentar" })).not.toBeInTheDocument();
    await elegirArchivo(user, "resumen-real.pdf");
    await screen.findByText(/señal débil/);

    const boton = await screen.findByRole("button", { name: "Reintentar" });
    expect(screen.getByText(/"resumen-real\.pdf" quedó listo/)).toBeInTheDocument();

    api.importarPdfResumen.mockResolvedValueOnce(
      { titular_coincide: true, consumos: 2, tipo: "MASTERCARD", reconciliado: true });
    await user.click(boton);

    // El toast de error anterior sigue en pantalla y ahora se encola en vez
    // de pisarse (13-oct-26, hallazgo de auditoría) -- el de éxito tarda su
    // propio ciclo en aparecer, más que el timeout default de findByText.
    await screen.findByText(/quedaron pendientes/, {}, { timeout: 4000 });
    // El segundo llamado reenvía el MISMO File, no uno nuevo del selector.
    expect(api.importarPdfResumen).toHaveBeenCalledTimes(2);
    expect(api.importarPdfResumen.mock.calls[1][0].name).toBe("resumen-real.pdf");
    expect(screen.queryByRole("button", { name: "Reintentar" })).not.toBeInTheDocument();
  });

  it("elegir un archivo nuevo saca el botón Reintentar del anterior", async () => {
    api.importarPdfResumen.mockRejectedValueOnce(new Error("Sheets caído"));
    const user = userEvent.setup();
    render(<ToastProvider><SubirResumenCards onSubido={() => {}} /></ToastProvider>);

    await elegirArchivo(user, "primero.pdf");
    await screen.findByRole("button", { name: "Reintentar" });

    api.importarPdfResumen.mockReturnValue(new Promise(() => {})); // se queda "procesando"
    await elegirArchivo(user, "segundo.pdf");

    expect(screen.queryByRole("button", { name: "Reintentar" })).not.toBeInTheDocument();
  });
});

// Bug real (26-ago-26): "si hoy me confundo no hay vuelta atrás" -- una vez
// tageada, una tarjeta no tenía forma de reasignarse. "Tarjetas
// identificadas" lista lo ya tageado (carga al montar) y "Cambiar" reabre
// el mismo selector que usa una tarjeta nueva. Reorg ago-26 (auditoría de
// Gemini): este bloque se mudó de SubirResumenCards (Hoy) a su propio
// componente exportado, montado ahora en Ajustes.
describe("TarjetasIdentificadasCard: cambiar una tarjeta ya identificada", () => {
  it("carga la lista, cambia la asignación y refresca desde el servidor", async () => {
    api.tarjetasSignatures.mockResolvedValue({
      signatures: [{ banco: "VISA", identificador: "7102", persona_user_id: "uid-bea", persona_nombre: "Bea" }],
    });
    api.tarjetasClasificar.mockResolvedValue({ ok: true, persona_user_id: "rel-bea" });
    const user = userEvent.setup();
    render(<ToastProvider><TarjetasIdentificadasCard /></ToastProvider>);

    expect(await screen.findByText(/Tarjeta 7102 \(VISA\)/)).toBeInTheDocument();
    expect(screen.getByText("Bea")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Cambiar" }));
    await user.click(screen.getByRole("combobox"));
    await user.click(await screen.findByRole("option", { name: "Bea" }));
    await user.click(screen.getByRole("button", { name: "Confirmar" }));

    await waitFor(() => expect(api.tarjetasClasificar).toHaveBeenCalledWith({
      banco: "VISA", identificador: "7102", persona_user_id: "rel-bea",
    }));
    // Reasignar refresca la lista del servidor -- no arma el estado a mano.
    expect(api.tarjetasSignatures).toHaveBeenCalledTimes(2);
  });
});
