import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api, esRespuestaStale, limpiarCacheApi } from "./api";

function respuesta(data, status = 200) {
  return Promise.resolve({
    ok: status >= 200 && status < 300,
    status,
    statusText: String(status),
    json: vi.fn().mockResolvedValue(data),
  });
}

describe("cache privada de API", () => {
  beforeEach(() => {
    limpiarCacheApi();
    localStorage.clear();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("deduplica solicitudes GET simultaneas", async () => {
    globalThis.fetch = vi.fn(() => respuesta({ meses: ["ago-26"] }));
    const [a, b] = await Promise.all([api.resumen(), api.resumen()]);
    expect(a).toEqual(b);
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it("reutiliza la respuesta al volver a una pantalla", async () => {
    globalThis.fetch = vi.fn(() => respuesta({ cuotas: [] }));
    await api.cuotas();
    await api.cuotas();
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it("una escritura invalida las lecturas anteriores", async () => {
    globalThis.fetch = vi.fn()
      .mockImplementationOnce(() => respuesta({ movimientos: [] }))
      .mockImplementationOnce(() => respuesta({ ok: true }))
      .mockImplementationOnce(() => respuesta({ movimientos: [{ id: "nuevo" }] }));
    await api.ledgerCompartido();
    await api.ledgerAgregarIntegrante("Ana");
    const actualizado = await api.ledgerCompartido();
    expect(actualizado.movimientos[0].id).toBe("nuevo");
    expect(fetch).toHaveBeenCalledTimes(3);
  });

  it("no cachea URLs de OAuth", async () => {
    globalThis.fetch = vi.fn()
      .mockImplementationOnce(() => respuesta({ url: "uno" }))
      .mockImplementationOnce(() => respuesta({ url: "dos" }));
    expect((await api.mpConectar()).url).toBe("uno");
    expect((await api.mpConectar()).url).toBe("dos");
    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it("ante 429 conserva la ultima respuesta en memoria", async () => {
    const reloj = vi.spyOn(Date, "now").mockReturnValue(1_000_000);
    globalThis.fetch = vi.fn()
      .mockImplementationOnce(() => respuesta({ meses: ["ago-26"] }))
      .mockImplementationOnce(() => respuesta({ detail: "quota" }, 429));
    await api.resumen();
    reloj.mockReturnValue(1_061_000);
    expect(await api.resumen()).toEqual({ meses: ["ago-26"] });
    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it("marca la respuesta servida desde cache ante un fallo como stale", async () => {
    // Bug real (auditoría 19-sep): antes esta respuesta era indistinguible
    // de un fetch exitoso -- Dashboard.jsx limpiaba el aviso de error como
    // si la actualizacion hubiera funcionado, mostrando datos viejos como
    // si fueran actuales.
    const reloj = vi.spyOn(Date, "now").mockReturnValue(1_000_000);
    globalThis.fetch = vi.fn()
      .mockImplementationOnce(() => respuesta({ meses: ["ago-26"] }))
      .mockImplementationOnce(() => respuesta({ detail: "quota" }, 429));
    const primera = await api.resumen();
    expect(esRespuestaStale(primera)).toBe(false);
    reloj.mockReturnValue(1_061_000);
    const segunda = await api.resumen();
    expect(esRespuestaStale(segunda)).toBe(true);
  });

  it("muestra y conserva el codigo correlacionable del backend", async () => {
    globalThis.fetch = vi.fn(() => respuesta({
      detail: "Ocurrió un error inesperado.", error_id: "abc123def4567890",
    }, 500));

    await expect(api.categorias()).rejects.toMatchObject({
      message: "Ocurrió un error inesperado. (Código: abc123def4567890)",
      status: 500,
      errorId: "abc123def4567890",
    });
  });

  it("muestra el request id del header en errores operativos", async () => {
    globalThis.fetch = vi.fn(() => Promise.resolve({
      ok: false,
      status: 503,
      statusText: "503",
      headers: { get: vi.fn().mockReturnValue("fedcba0987654321") },
      json: vi.fn().mockResolvedValue({ detail: "Servicio temporalmente no disponible." }),
    }));

    await expect(api.conexionesEstado()).rejects.toMatchObject({
      message: "Servicio temporalmente no disponible. (Código: fedcba0987654321)",
      errorId: "fedcba0987654321",
    });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("corta una subida que no llegó a encolarse después de un minuto", async () => {
    vi.useFakeTimers();
    globalThis.fetch = vi.fn((_url, options) => new Promise((_resolve, reject) => {
      options.signal.addEventListener("abort", () => {
        reject(new DOMException("Abortado", "AbortError"));
      });
    }));

    const importacion = api.importarPdfResumen(new File(["pdf"], "master.pdf"));
    const rechazo = expect(importacion).rejects.toThrow(
      "La subida del PDF superó un minuto",
    );

    await vi.advanceTimersByTimeAsync(59_000);
    expect(fetch.mock.calls[0][1].signal.aborted).toBe(false);

    await vi.advanceTimersByTimeAsync(1_000);
    await rechazo;
    expect(fetch.mock.calls[0][1].signal.aborted).toBe(true);
  });

  it("recibe job_id, consulta progreso y devuelve el resultado durable", async () => {
    vi.useFakeTimers();
    globalThis.fetch = vi.fn()
      .mockImplementationOnce(() => respuesta({ job_id: "abc123", status: "queued" }, 202))
      .mockImplementationOnce(() => respuesta({ job_id: "abc123", status: "processing" }))
      .mockImplementationOnce(() => respuesta({
        job_id: "abc123", status: "succeeded", result: { tipo: "MASTERCARD", consumos: 4 },
      }));

    const importacion = api.importarPdfResumen(new File(["pdf"], "master.pdf"));
    await vi.advanceTimersByTimeAsync(2_000);

    await expect(importacion).resolves.toEqual({ tipo: "MASTERCARD", consumos: 4 });
    expect(fetch.mock.calls.map(([url]) => new URL(url, "http://test").pathname)).toEqual([
      "/api/pdf/resumen",
      "/api/pdf/resumen/jobs/abc123",
      "/api/pdf/resumen/jobs/abc123",
    ]);
  });

  it("tolera un error transitorio de polling sin pedir volver a subir el PDF", async () => {
    vi.useFakeTimers();
    globalThis.fetch = vi.fn()
      .mockImplementationOnce(() => respuesta({ job_id: "abc123", status: "queued" }, 202))
      .mockImplementationOnce(() => respuesta({ detail: "temporal" }, 503))
      .mockImplementationOnce(() => respuesta({
        job_id: "abc123", status: "succeeded", result: { tipo: "VISA" },
      }));

    const importacion = api.importarPdfResumen(new File(["pdf"], "visa.pdf"));
    await vi.advanceTimersByTimeAsync(2_000);
    await expect(importacion).resolves.toEqual({ tipo: "VISA" });
    expect(fetch).toHaveBeenCalledTimes(3);
  });

  it("marca que el job sigue vivo al abandonar el polling tras cinco errores transitorios", async () => {
    vi.useFakeTimers();
    globalThis.fetch = vi.fn()
      .mockImplementationOnce(() => respuesta({ job_id: "abc123", status: "queued" }, 202))
      .mockImplementation(() => respuesta({ detail: "temporal" }, 503));

    const importacion = api.importarPdfResumen(new File(["pdf"], "visa.pdf"));
    // toMatchObject con una clave en `undefined` no matchea cuando la clave
    // ni siquiera existe en el objeto real (bug real dejado por Codex,
    // auditoría mutua 19-sep-26) -- se verifica la ausencia aparte.
    const rechazo = expect(importacion).rejects.toMatchObject({
      pdfJobId: "abc123",
      pdfJobPending: true,
    });
    await vi.advanceTimersByTimeAsync(8_000);

    await rechazo;
    await expect(importacion).rejects.not.toHaveProperty("pdfJobFailed");
    expect(fetch).toHaveBeenCalledTimes(6);
  });

  it("conserva el job fallido y permite reintentarlo sin volver a subir el PDF", async () => {
    vi.useFakeTimers();
    localStorage.clear();
    globalThis.fetch = vi.fn()
      .mockImplementationOnce(() => respuesta({ job_id: "abc123", status: "queued" }, 202))
      .mockImplementationOnce(() => respuesta({ job_id: "abc123", status: "failed", error: "parser" }))
      .mockImplementationOnce(() => respuesta({ job_id: "abc123", status: "queued" }))
      .mockImplementationOnce(() => respuesta({ job_id: "abc123", status: "succeeded", result: { tipo: "VISA" } }));

    const fallo = api.importarPdfResumen(new File(["pdf"], "visa.pdf"));
    await expect(fallo).rejects.toMatchObject({ pdfJobId: "abc123", pdfJobFailed: true });
    expect(localStorage.getItem("fincheck-pdf-import-job")).toBe("abc123");

    await expect(api.reintentarPdfResumen("abc123")).resolves.toEqual({ tipo: "VISA" });
    expect(localStorage.getItem("fincheck-pdf-import-job")).toBe("abc123");
    api.confirmarPdfResumenVisto("abc123");
    expect(localStorage.getItem("fincheck-pdf-import-job")).toBeNull();
  });

  it("recupera desde servidor aunque el navegador no conserve el job id", async () => {
    localStorage.clear();
    globalThis.fetch = vi.fn()
      .mockImplementationOnce(() => respuesta({ jobs: [{
        job_id: "server123", status: "processing", retryable: false,
      }] }))
      .mockImplementationOnce(() => respuesta({
        job_id: "server123", status: "succeeded", result: { tipo: "VISA" },
      }));

    await expect(api.reanudarPdfResumen()).resolves.toEqual({ tipo: "VISA" });
    expect(fetch.mock.calls.map(([url]) => new URL(url, "http://test").pathname)).toEqual([
      "/api/pdf/resumen/jobs", "/api/pdf/resumen/jobs/server123",
    ]);
  });

  it("recupera un job exitoso no visto y no lo repite después de confirmarlo", async () => {
    globalThis.fetch = vi.fn()
      .mockImplementationOnce(() => respuesta({ jobs: [{
        job_id: "exito123", status: "succeeded", retryable: false, ack: false,
      }] }))
      .mockImplementationOnce(() => respuesta({
        job_id: "exito123", status: "succeeded", result: { tipo: "VISA" },
      }))
      .mockImplementationOnce(() => respuesta({ job_id: "exito123", ack: true }))
      .mockImplementationOnce(() => respuesta({ jobs: [{
        job_id: "exito123", status: "succeeded", retryable: false, ack: true,
      }] }));

    await expect(api.reanudarPdfResumen()).resolves.toEqual({ tipo: "VISA" });
    api.confirmarPdfResumenVisto("exito123");
    await expect(api.reanudarPdfResumen()).resolves.toBeNull();
    expect(fetch).toHaveBeenCalledTimes(4);
    expect(fetch.mock.calls[2][0]).toMatch(/\/api\/pdf\/resumen\/jobs\/exito123\/visto$/);
  });

  it("confía en el ack del servidor, no en localStorage (Safari PWA no lo persiste)", async () => {
    globalThis.fetch = vi.fn()
      .mockImplementationOnce(() => respuesta({ jobs: [{
        job_id: "iphone123", status: "succeeded", retryable: false, ack: true,
      }] }));

    await expect(api.reanudarPdfResumen()).resolves.toBeNull();
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it("no repite el cartel de exito si el job_id cacheado en localStorage quedo pegado (bug real, PC, 2-sep-26)", async () => {
    // confirmarPdfResumenVisto podía no llegar a limpiar
    // "fincheck-pdf-import-job" (ej. la pestaña se cerró antes de que
    // terminara el POST /visto) -- ese job_id quedaba pegado para siempre y
    // la rama vieja lo re-presentaba en CADA visita sin chequear "ack".
    localStorage.setItem("fincheck-pdf-import-job", "pegado123");
    globalThis.fetch = vi.fn(() => respuesta({ jobs: [{
      job_id: "pegado123", status: "succeeded", retryable: false, ack: true,
    }] }));

    await expect(api.reanudarPdfResumen()).resolves.toBeNull();
    expect(localStorage.getItem("fincheck-pdf-import-job")).toBeNull();
  });

  it("comparte un solo poller entre dos consumidores del mismo job", async () => {
    // reanudarPdfResumen valida SIEMPRE contra la lista del servidor (2-sep-26,
    // ya no confía a ciegas en el job_id cacheado en localStorage) -- cada
    // llamada concurrente pide esa lista por su cuenta, pero ambas terminan
    // resolviendo el MISMO job_id y comparten un solo poller (una sola
    // solicitud al endpoint singular), que es la garantía real que importa acá.
    localStorage.setItem("fincheck-pdf-import-job", "compartido123");
    globalThis.fetch = vi.fn((url) => {
      const path = new URL(url, "http://test").pathname;
      if (path === "/api/pdf/resumen/jobs") {
        return respuesta({ jobs: [{ job_id: "compartido123", status: "processing", retryable: false }] });
      }
      return respuesta({ job_id: "compartido123", status: "succeeded", result: { tipo: "VISA" } });
    });

    const [a, b] = await Promise.all([
      api.reanudarPdfResumen(), api.reanudarPdfResumen(),
    ]);

    expect(a).toEqual({ tipo: "VISA" });
    expect(b).toEqual(a);
    const llamadasAlSingular = fetch.mock.calls.filter(([url]) =>
      new URL(url, "http://test").pathname === "/api/pdf/resumen/jobs/compartido123");
    expect(llamadasAlSingular).toHaveLength(1);
  });

  it("usa el UUID Postgres como identificador opaco al editar y restaurar", async () => {
    globalThis.fetch = vi.fn(() => respuesta({ ok: true }));
    const id = "106cc0cb-4d37-5d9b-aa78-a65f49805b8a";

    await api.modificarGasto(id, "monto", "15000");
    await api.eliminarGastoTC(id);
    await api.restaurarMail("BNA", id);

    expect(fetch.mock.calls.map(([url]) => new URL(url, "http://test").pathname)).toEqual([
      `/api/gastos/${id}`,
      `/api/gastos-tc/${id}`,
      `/api/mails/BNA/${id}/restaurar`,
    ]);
    expect(fetch.mock.calls.map(([, options]) => options.method)).toEqual([
      "PATCH", "DELETE", "POST",
    ]);
  });

  it("reutiliza la clave de liquidacion tras un fallo y la renueva despues del exito", async () => {
    const randomUUID = vi.fn()
      .mockReturnValueOnce("pago-clave-1")
      .mockReturnValueOnce("pago-clave-2");
    vi.stubGlobal("crypto", { randomUUID });
    globalThis.fetch = vi.fn()
      .mockImplementationOnce(() => respuesta({ detail: "temporal" }, 503))
      .mockImplementationOnce(() => respuesta({ ok: true }))
      .mockImplementationOnce(() => respuesta({ ok: true }));
    const pago = {
      de: "Daniela", a: "Martin", monto: 100, moneda: "ARS",
      fecha: "2026-08-20", confirmar_excedente: false,
    };

    await expect(api.ledgerLiquidar(pago)).rejects.toThrow("temporal");
    await api.ledgerLiquidar({ ...pago, confirmar_excedente: true });
    await api.ledgerLiquidar(pago);

    const cuerpos = fetch.mock.calls.map(([, options]) => JSON.parse(options.body));
    expect(cuerpos[0].idempotency_key).toBe("pago-clave-1");
    expect(cuerpos[1].idempotency_key).toBe("pago-clave-1");
    expect(cuerpos[2].idempotency_key).toBe("pago-clave-2");
  });

  it("reutiliza la clave de un gasto tras un fallo y la renueva despues del exito", async () => {
    const randomUUID = vi.fn()
      .mockReturnValueOnce("gasto-clave-1")
      .mockReturnValueOnce("gasto-clave-2");
    vi.stubGlobal("crypto", { randomUUID });
    globalThis.fetch = vi.fn()
      .mockImplementationOnce(() => respuesta({ detail: "temporal" }, 503))
      .mockImplementationOnce(() => respuesta({ ok: true }))
      .mockImplementationOnce(() => respuesta({ ok: true }));
    const gasto = {
      mes: "ago-26", medio_pago: "Efectivo", descripcion: "Kiosco",
      monto: "5000", categoria: "Supermercado",
    };

    await expect(api.crearGasto(gasto)).rejects.toThrow("temporal");
    await api.crearGasto(gasto);
    await api.crearGasto(gasto);

    const cuerpos = fetch.mock.calls.map(([, options]) => JSON.parse(options.body));
    expect(cuerpos[0].idempotency_key).toBe("gasto-clave-1");
    expect(cuerpos[1].idempotency_key).toBe("gasto-clave-1");
    expect(cuerpos[2].idempotency_key).toBe("gasto-clave-2");
  });

  it("reutiliza la clave de un pago propio tras un fallo y la renueva despues del exito (14-sep-26, auditoría cruzada)", async () => {
    const randomUUID = vi.fn()
      .mockReturnValueOnce("mipago-clave-1")
      .mockReturnValueOnce("mipago-clave-2");
    vi.stubGlobal("crypto", { randomUUID });
    globalThis.fetch = vi.fn()
      .mockImplementationOnce(() => respuesta({ detail: "temporal" }, 503))
      .mockImplementationOnce(() => respuesta({ ok: true }))
      .mockImplementationOnce(() => respuesta({ ok: true }));
    const pago = { mes: "ago-26", concepto: "Visa", monto: "120000", fecha_pago: "2026-08-08" };

    await expect(api.registrarMiPago(pago)).rejects.toThrow("temporal");
    await api.registrarMiPago(pago);
    await api.registrarMiPago(pago);

    const cuerpos = fetch.mock.calls.map(([, options]) => JSON.parse(options.body));
    expect(cuerpos[0].idempotency_key).toBe("mipago-clave-1");
    expect(cuerpos[1].idempotency_key).toBe("mipago-clave-1");
    expect(cuerpos[2].idempotency_key).toBe("mipago-clave-2");
  });
});
