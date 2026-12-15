// "??" (no "||"): en producción el Dockerfile define VITE_API_URL="" a
// propósito (string vacío = URLs relativas al mismo origen, correcto
// cuando el backend sirve el frontend compilado -- ver main.py). Con "||"
// un string vacío es falsy y pisaría eso con el fallback de localhost,
// que fue exactamente el bug real: el build de producción intentaba
// pegarle a localhost:8000 desde el navegador de Martin en vez de al
// mismo origen de Cloud Run.
const BASE_URL = import.meta.env.VITE_API_URL ?? "http://localhost:8000";
const CACHE_LECTURA_MS = 60_000;
const CACHE_STALE_MS = 10 * 60_000;
const cacheLecturas = new Map();
const lecturasEnCurso = new Map();
const clavesLiquidacion = new Map();
const clavesGasto = new Map();
const clavesMiPago = new Map();
const PDF_JOB_KEY = "fincheck-pdf-import-job";
const PDF_JOBS_VISTOS_KEY = "fincheck-pdf-import-jobs-vistos";
// "Seguir usando la app" atado al job (auditoría UX 3-dic-26): en memoria se
// perdía al salir de Hoy y volver, y el cartel bloqueante reaparecía.
const PDF_SEGUNDO_PLANO_KEY = "fincheck-pdf-import-segundo-plano";
export const PDF_TERMINADO_EVENT = "fincheck-pdf-terminado";
const pollersPdf = new Map();
const listenersPdf = new Map();

function jobsPdfVistos() {
  try {
    const vistos = JSON.parse(localStorage.getItem(PDF_JOBS_VISTOS_KEY) || "[]");
    return new Set(Array.isArray(vistos) ? vistos.filter((id) => typeof id === "string") : []);
  } catch {
    return new Set();
  }
}

function confirmarPdfResumenVisto(jobId = null) {
  let actual = jobId;
  try {
    actual = actual || localStorage.getItem(PDF_JOB_KEY);
    if (!actual) return;
    const vistos = jobsPdfVistos();
    vistos.add(actual);
    localStorage.setItem(PDF_JOBS_VISTOS_KEY, JSON.stringify([...vistos].slice(-50)));
    if (localStorage.getItem(PDF_JOB_KEY) === actual) localStorage.removeItem(PDF_JOB_KEY);
  } catch { /* privado/bloqueado */ }
  // Fuente de verdad real: el servidor, no localStorage -- Safari en modo
  // standalone/PWA (iPhone) no lo persiste de forma confiable entre
  // aperturas completas de la app (bug real, 31-ago-26: el mismo resumen
  // exitoso reaparecía en cada apertura). Best-effort: si falla, en el
  // peor caso vuelve a aparecer una vez más, no bloquea nada acá.
  if (actual) {
    request(`/api/pdf/resumen/jobs/${encodeURIComponent(actual)}/visto`, { method: "POST" }).catch(() => {});
  }
}

export function limpiarCacheApi() {
  cacheLecturas.clear();
}

// True si `data` es la respuesta cacheada que `request()` sirvió porque el
// refresh falló (429/502/503/504) -- ver el catch() de ejecutar() arriba.
export function esRespuestaStale(data) {
  return Boolean(data && typeof data === "object" && data._stale);
}

// "Ver como" (admin, solo lectura): un admin puede pedir el ledger de otro
// usuario por email sin tener su sesión -- ver webapp/backend/
// shared_ledger_pg.py::require_user_id_lectura. Sólo afecta a las llamadas
// de LECTURA del ledger (ver qsLedger abajo); crear/editar/borrar gastos
// siguen actuando como el propio admin, nunca como el usuario "visto".
let _verComo = null;
try { _verComo = localStorage.getItem("fincheck-ver-como") || null; } catch { /* privado/bloqueado */ }

export function getVerComo() {
  return _verComo;
}

export function setVerComo(email) {
  _verComo = email || null;
  try {
    if (_verComo) localStorage.setItem("fincheck-ver-como", _verComo);
    else localStorage.removeItem("fincheck-ver-como");
  } catch { /* privado/bloqueado */ }
  limpiarCacheApi();
}

// StrictMode (dev) monta cada componente dos veces -- a veces la primera
// petición GET de un useEffect queda "huérfana" y el navegador la reporta
// como network error (TypeError: Failed to fetch) aunque la segunda ya haya
// funcionado. Reintentar UNA vez, solo en GET (nunca en POST/PATCH/DELETE --
// esas las dispara un click, no un efecto, y reintentarlas podría duplicar
// la acción), resuelve el síntoma sin ocultar un error de red real (si el
// reintento también falla, se propaga igual).
async function fetchConReintento(url, options) {
  try {
    return await fetch(url, options);
  } catch (e) {
    const metodo = (options.method || "GET").toUpperCase();
    if (metodo !== "GET") throw e;
    await new Promise((r) => setTimeout(r, 300));
    return await fetch(url, options);
  }
}

async function errorDesdeRespuesta(res) {
  let payload = {};
  try { payload = await res.json(); } catch { payload = {}; }
  const detail = payload.detail ?? res.statusText;
  const errorId = payload.error_id ?? res.headers?.get?.("X-Request-ID") ?? null;
  // {codigo, mensaje} (deshacer-carga, 11-dic-26): el texto es `mensaje`;
  // el código queda en error.detail para que la pantalla decida qué ofrecer.
  const textoBase = typeof detail === "string" ? detail
    : typeof detail?.mensaje === "string" ? detail.mensaje : JSON.stringify(detail);
  const mostrarCodigo = errorId && (payload.error_id || res.status === 429 || res.status >= 500);
  const texto = mostrarCodigo ? `${textoBase} (Código: ${errorId})` : textoBase;
  const error = new Error(texto);
  error.status = res.status;
  error.detail = detail;
  error.errorId = errorId;
  return error;
}

async function request(path, options = {}) {
  const metodo = (options.method || "GET").toUpperCase();
  const cacheable = metodo === "GET" && options.cache !== false;
  const anterior = cacheLecturas.get(path);
  if (cacheable && anterior && Date.now() - anterior.timestamp < CACHE_LECTURA_MS) {
    return anterior.data;
  }
  if (cacheable && lecturasEnCurso.has(path)) return lecturasEnCurso.get(path);

  const { cache: _cache, ...fetchOptions } = options;
  const ejecutar = async () => {
    const res = await fetchConReintento(`${BASE_URL}${path}`, {
      headers: { "Content-Type": "application/json" },
      credentials: "include",
      ...fetchOptions,
    });
    if (!res.ok) throw await errorDesdeRespuesta(res);
    const data = res.status === 204 ? null : await res.json();
    if (cacheable) cacheLecturas.set(path, { data, timestamp: Date.now() });
    else if (metodo !== "GET") limpiarCacheApi();
    return data;
  };

  const promesa = ejecutar().catch((error) => {
    if (cacheable && anterior && Date.now() - anterior.timestamp < CACHE_STALE_MS
        && [429, 502, 503, 504].includes(error.status)) {
      // Devuelve el dato cacheado, pero marcado como stale (propiedad no
      // enumerable: no cambia el shape que ya esperan los callers que
      // desestructuran/serializan la respuesta) -- antes se devolvía
      // indistinguible de un fetch exitoso, así que un caller con su propio
      // manejo de staleError (Dashboard.jsx) lo limpiaba como si la
      // actualización hubiera funcionado (hallazgo real, auditoría 19-sep).
      if (anterior.data && typeof anterior.data === "object" && !("_stale" in anterior.data)) {
        Object.defineProperty(anterior.data, "_stale", { value: true, enumerable: false });
      }
      return anterior.data;
    }
    throw error;
  }).finally(() => {
    if (cacheable) lecturasEnCurso.delete(path);
  });
  if (cacheable) lecturasEnCurso.set(path, promesa);
  return promesa;
}

function notificarEstadoPdf(jobId, estado) {
  for (const listener of listenersPdf.get(jobId) || []) listener?.(estado);
}

async function ejecutarPollingPdf(jobId) {
  const limite = Date.now() + 15 * 60_000;
  let erroresConsecutivos = 0;
  while (Date.now() < limite) {
    let estado;
    try {
      estado = await request(`/api/pdf/resumen/jobs/${encodeURIComponent(jobId)}`, {
        cache: false,
      });
      erroresConsecutivos = 0;
    } catch (error) {
      // El job ya quedó persistido: un corte de señal o un 502/503 durante
      // el polling no implica que el procesamiento haya fallado. Antes se
      // cerraba el overlay y se ofrecía volver a subir el PDF aunque Cloud
      // Tasks siguiera trabajando. Conservamos el job y toleramos hasta
      // cinco rondas consecutivas; un fallo terminal real llega en el JSON
      // de estado y se maneja debajo.
      erroresConsecutivos += 1;
      if (erroresConsecutivos >= 5) {
        error.pdfJobId = jobId;
        error.pdfJobPending = true;
        throw error;
      }
      if (error.status && ![404, 429, 502, 503, 504].includes(error.status)) {
        error.pdfJobId = jobId;
        throw error;
      }
      await new Promise((resolve) => setTimeout(resolve, 2_000));
      continue;
    }
    notificarEstadoPdf(jobId, estado.status);
    if (estado.status === "succeeded") {
      limpiarCacheApi();
      // App.jsx refresca el badge "Hoy · N" aunque el usuario esté en otra
      // pantalla (auditorías UX 1/2-dic-26: quedaba viejo hasta volver a Hoy).
      window.dispatchEvent(new Event(PDF_TERMINADO_EVENT));
      return estado.result;
    }
    if (estado.status === "failed") {
      const error = new Error(estado.error || "No pude procesar el resumen.");
      error.pdfJobId = jobId;
      error.pdfJobFailed = true;
      throw error;
    }
    await new Promise((resolve) => setTimeout(resolve, 2_000));
  }
  const error = new Error("El resumen sigue procesándose. Podés cerrar esta pantalla y volver a revisar en unos minutos.");
  error.pdfJobId = jobId;
  error.pdfJobPending = true;
  throw error;
}

function esperarImportacionPdf(jobId, onEstado) {
  if (!listenersPdf.has(jobId)) listenersPdf.set(jobId, new Set());
  if (onEstado) listenersPdf.get(jobId).add(onEstado);
  if (!pollersPdf.has(jobId)) {
    const polling = ejecutarPollingPdf(jobId).finally(() => {
      pollersPdf.delete(jobId);
      listenersPdf.delete(jobId);
    });
    pollersPdf.set(jobId, polling);
  }
  return pollersPdf.get(jobId);
}

function firmaLiquidacion(pago) {
  const { confirmar_excedente: _confirmar, idempotency_key: _clave, ...datos } = pago;
  return JSON.stringify(datos);
}

async function crearGasto(gasto) {
  const { idempotency_key: _clave, ...datos } = gasto;
  const firma = JSON.stringify(datos);
  const clave = gasto.idempotency_key || clavesGasto.get(firma)
    || globalThis.crypto?.randomUUID?.()
    || "gasto-" + Date.now() + "-" + Math.random().toString(16).slice(2);
  clavesGasto.set(firma, clave);
  const resultado = await request("/api/gastos", {
    method: "POST",
    body: JSON.stringify({ ...gasto, idempotency_key: clave }),
  });
  clavesGasto.delete(firma);
  return resultado;
}

// 14-sep-26, auditoría cruzada: mismo patrón que crearGasto/ledgerLiquidar
// -- sin esto, un pago que se guarda bien pero después falla en un paso
// posterior (ver PagosPropio/crear_pago_propio) no se podía reintentar sin
// arriesgar un pago duplicado.
async function registrarMiPago(pago) {
  const { idempotency_key: _clave, ...datos } = pago;
  const firma = JSON.stringify(datos);
  const clave = pago.idempotency_key || clavesMiPago.get(firma)
    || globalThis.crypto?.randomUUID?.()
    || "mipago-" + Date.now() + "-" + Math.random().toString(16).slice(2);
  clavesMiPago.set(firma, clave);
  const resultado = await request("/api/mis-pagos", {
    method: "POST",
    body: JSON.stringify({ ...pago, idempotency_key: clave }),
  });
  clavesMiPago.delete(firma);
  return resultado;
}

async function ledgerLiquidar(pago, contraparteUserId) {
  const firma = firmaLiquidacion(pago);
  const clave = pago.idempotency_key || clavesLiquidacion.get(firma)
    || globalThis.crypto?.randomUUID?.()
    || "pago-" + Date.now() + "-" + Math.random().toString(16).slice(2);
  clavesLiquidacion.set(firma, clave);
  const resultado = await request(`/api/ledger/liquidar${qsPersona(contraparteUserId)}`, {
    method: "POST",
    body: JSON.stringify({ ...pago, idempotency_key: clave }),
  });
  clavesLiquidacion.delete(firma);
  return resultado;
}

// Relación activa (ago-20, Tanda C): con grupos bilaterales separados por
// contraparte, cada llamada al ledger necesita su user_id. El parámetro HTTP
// conserva el nombre `persona`, pero su valor es el UUID de la contraparte.
// Sin él, el backend cae al grupo bilateral más antiguo del usuario (compat con
// todo lo que ya llamaba a estos endpoints sin el parámetro).
// "ver_como" viaja pegado a "persona" en cada llamada de lectura del
// ledger -- ver comentario de setVerComo() más arriba.
const _qsPares = (persona) => {
  const pares = [];
  if (persona) pares.push(`persona=${encodeURIComponent(persona)}`);
  if (_verComo) pares.push(`ver_como=${encodeURIComponent(_verComo)}`);
  return pares;
};
const qsPersona = (persona) => {
  const pares = _qsPares(persona);
  return pares.length ? `?${pares.join("&")}` : "";
};
const qsPersonaExtra = (persona) => {
  const pares = _qsPares(persona);
  return pares.length ? `&${pares.join("&")}` : "";
};

export const api = {
  authStatus: () => request("/api/auth/status"),
  loginUrl: () => `${BASE_URL}/api/auth/login`,
  me: () => request("/api/auth/me"),
  activateAccess: (keyword) => request("/api/auth/activate", {
    method: "POST", body: JSON.stringify({ keyword }),
  }),
  logout: () => request("/api/auth/logout", { method: "POST" }),
  resumen: () => request("/api/resumen"),
  resumenSemanal: () => request("/api/resumen-semanal"),
  paraHoy: () => request("/api/para-hoy"),
  cuotas: () => request("/api/cuotas"),
  dashboardCategorias: () => request("/api/dashboard/categorias"),
  categorias: () => request("/api/categorias"),
  resumenAnual: () => request("/api/resumen-anual"),
  mesSugerido: (tarjeta) => request(`/api/mes-sugerido?tarjeta=${encodeURIComponent(tarjeta)}`),
  listarGastos: (mes) => request(`/api/gastos?mes=${encodeURIComponent(mes)}`),
  listarGastosTC: (mes) => request(`/api/gastos-tc?mes=${encodeURIComponent(mes)}`),
  listarMails: (mes) => request(`/api/mails?mes=${encodeURIComponent(mes)}`),
  buscarMovimientos: ({ texto = "", mes, fuente = "todas", categoria = "" }) => {
    const params = new URLSearchParams({ texto, fuente });
    if (mes) params.set("mes", mes);
    if (categoria) params.set("categoria", categoria);
    return request(`/api/movimientos/buscar?${params.toString()}`, { cache: false });
  },
  crearGasto,
  // `fila` en los payloads históricos ahora contiene el UUID estable de
  // fincheck.transactions. Se trata como identificador opaco: nunca se
  // convierte a Number ni se usa como posición física de una hoja.
  modificarGasto: (transactionId, campo, valor) =>
    request(`/api/gastos/${encodeURIComponent(transactionId)}`, { method: "PATCH", body: JSON.stringify({ campo, valor }) }),
  eliminarGasto: (transactionId) => request(`/api/gastos/${encodeURIComponent(transactionId)}`, { method: "DELETE" }),
  restaurarGasto: (transactionId) => request(`/api/gastos/${encodeURIComponent(transactionId)}/restaurar`, { method: "POST" }),
  modificarCompartidoGasto: (transactionId, cambio) =>
    request(`/api/gastos/${encodeURIComponent(transactionId)}/compartido`, { method: "PATCH", body: JSON.stringify(cambio) }),
  modificarGastoTC: (transactionId, campo, valor) =>
    request(`/api/gastos-tc/${encodeURIComponent(transactionId)}`, { method: "PATCH", body: JSON.stringify({ campo, valor }) }),
  modificarMail: (banco, transactionId, campo, valor) =>
    request(`/api/mails/${banco}/${encodeURIComponent(transactionId)}`, { method: "PATCH", body: JSON.stringify({ campo, valor }) }),
  modificarCompartidoMail: (banco, transactionId, cambio) =>
    request(`/api/mails/${banco}/${encodeURIComponent(transactionId)}/compartido`, { method: "PATCH", body: JSON.stringify(cambio) }),
  eliminarMail: (banco, transactionId) => request(`/api/mails/${banco}/${encodeURIComponent(transactionId)}`, { method: "DELETE" }),
  restaurarMail: (banco, transactionId) => request(`/api/mails/${banco}/${encodeURIComponent(transactionId)}/restaurar`, { method: "POST" }),
  eliminarGastoTC: (transactionId) => request(`/api/gastos-tc/${encodeURIComponent(transactionId)}`, { method: "DELETE" }),
  restaurarGastoTC: (transactionId) => request(`/api/gastos-tc/${encodeURIComponent(transactionId)}/restaurar`, { method: "POST" }),
  listarPapelera: () => request("/api/papelera"),
  mesActivo: () => request("/api/mes-activo"),
  mesesDisponibles: () => request("/api/meses-disponibles"),
  adicionales: (mes) => request(`/api/adicionales${mes ? `?mes=${encodeURIComponent(mes)}` : ""}`),
  misPagos: (mes) => request(`/api/mis-pagos${mes ? `?mes=${encodeURIComponent(mes)}` : ""}`),
  registrarMiPago,
  // Una sola llamada con relaciones + ledger + recurrencias de todas las personas (antes 1 + 2N pedidos).
  ledgerCompartido: () => request(`/api/ledger/compartido${qsPersona()}`),
  ledgerRelaciones: () => request(`/api/ledger/relaciones${qsPersona()}`),
  ledgerIntegrantes: (persona) => request(`/api/ledger/integrantes${qsPersona(persona)}`),
  ledgerCrearGasto: (gasto, persona) => request(`/api/ledger/gastos${qsPersona(persona)}`, { method: "POST", body: JSON.stringify(gasto) }),
  ledgerCrearRecurrencia: (recurrencia, persona) => request(`/api/ledger/recurrencias${qsPersona(persona)}`, { method: "POST", body: JSON.stringify(recurrencia) }),
  ledgerCerrarMes: (cierre, persona) => request(`/api/ledger/cierres${qsPersona(persona)}`, { method: "POST", body: JSON.stringify(cierre) }),
  ledgerCerrarMesRevertir: (cierre, persona) => request(`/api/ledger/cierres/revertir${qsPersona(persona)}`, { method: "POST", body: JSON.stringify(cierre) }),
  ledgerActividad: (persona) => request(`/api/ledger/actividad${qsPersona(persona)}`),
  ledgerEditarGasto: (id, gasto, persona) => request(`/api/ledger/gastos/${encodeURIComponent(id)}${qsPersona(persona)}`, { method: "PUT", body: JSON.stringify(gasto) }),
  ledgerLiquidar,
  ledgerEliminar: (id, alcance = "solo", persona) => request(`/api/ledger/gastos/${encodeURIComponent(id)}?alcance=${encodeURIComponent(alcance)}${qsPersonaExtra(persona)}`, { method: "DELETE" }),
  ledgerRestaurar: (id, persona, alcance = "solo") => request(`/api/ledger/gastos/${encodeURIComponent(id)}/restaurar?alcance=${encodeURIComponent(alcance)}${qsPersonaExtra(persona)}`, { method: "POST" }),
  ledgerAgregarIntegrante: (nombre, expected_email) => request("/api/ledger/integrantes", { method: "POST", body: JSON.stringify({ nombre, expected_email: expected_email || null }) }),
  ledgerArchivarIntegrante: (userId, persona) => request(`/api/ledger/integrantes/${encodeURIComponent(userId)}/archivar${qsPersona(persona)}`, { method: "POST" }),
  ledgerReactivarIntegrante: (userId, persona) => request(`/api/ledger/integrantes/${encodeURIComponent(userId)}/reactivar${qsPersona(persona)}`, { method: "POST" }),
  ledgerAsignarEmailIntegrante: (userId, expected_email, persona, confirmar_conexion = false) => request(`/api/ledger/integrantes/${encodeURIComponent(userId)}/email${qsPersona(persona)}`, { method: "PATCH", body: JSON.stringify({ expected_email: expected_email || null, confirmar_conexion }) }),
  ledgerConexiones: () => request("/api/ledger/conexiones"),
  ledgerAceptarConexion: (id) => request(`/api/ledger/conexiones/${encodeURIComponent(id)}/aceptar`, { method: "POST" }),
  ledgerRechazarConexion: (id) => request(`/api/ledger/conexiones/${encodeURIComponent(id)}/rechazar`, { method: "POST" }),
  mpConectar: () => request("/api/mp/conectar", { cache: false }),
  conexionesEstado: () => request("/api/conexiones/estado"),
  estadoOperativo: () => request("/api/estado-operativo", { cache: false }),
  gmailConectar: () => request("/api/gmail/conectar", { cache: false }),
  movimientosPendientesLedger: () => request("/api/movimientos-pendientes-ledger", { cache: false }),
  // No pasa por request(): un upload multipart no lleva Content-Type a
  // mano (el browser arma el boundary solo) y JSON.stringify rompería el
  // archivo -- fetch directo, mismo criterio de credentials/errores.
  // Único endpoint para cualquier resumen (ago-14: antes eran dos, uno
  // para Santander y otro para BNA/MP -- el backend ya auto-detecta el
  // banco por contenido, no hace falta que el usuario elija).
  importarPdfResumen: async (archivo, consentimiento, onEstado) => {
    onEstado?.("uploading");
    const form = new FormData();
    form.append("archivo", archivo);
    if (consentimiento) form.append("consentimiento", "true");
    // Sólo la SUBIDA tiene timeout. El procesamiento corre después en Cloud
    // Tasks y se consulta por job_id; abortar este fetch ya no puede dejar
    // al servidor trabajando a espaldas de la interfaz.
    const controller = new AbortController();
    const timeoutId = setTimeout(() => controller.abort(), 60_000);
    let res;
    try {
      res = await fetch(`${BASE_URL}/api/pdf/resumen`, {
        method: "POST", credentials: "include", body: form, signal: controller.signal,
      });
    } catch (e) {
      if (e.name === "AbortError") {
        throw new Error("La subida del PDF superó un minuto. No llegó a encolarse; podés reintentar con el mismo archivo.");
      }
      throw e;
    } finally {
      clearTimeout(timeoutId);
    }
    if (!res.ok) throw await errorDesdeRespuesta(res);
    const inicio = await res.json();
    // Fallback local/test: si la cola no está configurada, el backend aún
    // devuelve el resultado síncrono de siempre.
    if (!inicio.job_id) {
      limpiarCacheApi();
      return inicio;
    }
    try { localStorage.setItem(PDF_JOB_KEY, inicio.job_id); } catch { /* privado/bloqueado */ }
    onEstado?.("queued");
    return esperarImportacionPdf(inicio.job_id, onEstado);
  },
  reanudarPdfResumen: async (onEstado) => {
    // Siempre se valida contra la lista del servidor, incluso si ya hay un
    // job_id en localStorage (bug real, 2-sep-26: si confirmarPdfResumenVisto
    // no llegaba a correr -- ej. se cerró la pestaña antes de que el POST
    // /visto terminara -- ese job_id quedaba pegado en localStorage para
    // siempre, y esta función lo re-presentaba como "recién procesado" en
    // CADA visita futura sin chequear "ack" nunca, a diferencia de la rama
    // sin job_id cacheado que sí lo chequea).
    let jobIdCacheado = null;
    try { jobIdCacheado = localStorage.getItem(PDF_JOB_KEY); } catch { /* privado/bloqueado */ }
    const listado = await request("/api/pdf/resumen/jobs", { cache: false });
    const trabajos = listado.jobs || [];
    // "ack" viene del servidor (fuente de verdad real, ver
    // confirmarPdfResumenVisto) -- jobsPdfVistos() queda solo como
    // respaldo para jobs viejos que el backend todavía no marcó (deploys
    // previos a que este campo existiera).
    const vistos = jobsPdfVistos();
    const esRecuperable = (j) =>
      ["queued", "processing"].includes(j.status)
      || (j.status === "failed" && j.retryable)
      || (j.status === "succeeded" && !j.ack && !vistos.has(j.job_id));
    let recuperable = jobIdCacheado ? trabajos.find((j) => j.job_id === jobIdCacheado && esRecuperable(j)) : null;
    if (!recuperable) recuperable = trabajos.find(esRecuperable);
    if (!recuperable) {
      try { if (jobIdCacheado) localStorage.removeItem(PDF_JOB_KEY); } catch { /* privado/bloqueado */ }
      return null;
    }
    const jobId = recuperable.job_id;
    try { localStorage.setItem(PDF_JOB_KEY, jobId); } catch { /* privado/bloqueado */ }
    onEstado?.("queued");
    return esperarImportacionPdf(jobId, onEstado);
  },
  confirmarPdfResumenVisto,
  marcarPdfEnSegundoPlano: () => {
    try { localStorage.setItem(PDF_SEGUNDO_PLANO_KEY, localStorage.getItem(PDF_JOB_KEY) || ""); } catch { /* privado/bloqueado */ }
  },
  pdfEnSegundoPlano: () => {
    try {
      const jobId = localStorage.getItem(PDF_JOB_KEY);
      return Boolean(jobId) && localStorage.getItem(PDF_SEGUNDO_PLANO_KEY) === jobId;
    } catch { return false; }
  },
  reintentarPdfResumen: async (jobId, onEstado) => {
    const inicio = await request(`/api/pdf/resumen/jobs/${encodeURIComponent(jobId)}/reintentar`, {
      method: "POST",
    });
    onEstado?.(inicio.status || "queued");
    return esperarImportacionPdf(jobId, onEstado);
  },
  aceptarMovimiento: (id, body) =>
    request(`/api/movimientos-pendientes/${encodeURIComponent(id)}/aceptar`, { method: "POST", body: JSON.stringify(body) }),
  reintentarLedgerMovimiento: (id) =>
    request(`/api/movimientos-pendientes/${encodeURIComponent(id)}/reintentar-ledger`, { method: "POST" }),
  // ago-26: resuelve un identificador de tarjeta de pendientes_clasificar
  // (ver importarPdfResumen) -- "es mía" no manda persona_user_id ni
  // persona_nombre_nueva, el backend la linkea al propio usuario.
  tarjetasClasificar: (body) => request("/api/tarjetas/clasificar", { method: "POST", body: JSON.stringify(body) }),
  // 26-ago-26: persistido en fincheck.card_pending -- repuebla la pantalla
  // aunque se haya salido de Registros desde que se subió el PDF.
  tarjetasPendientes: () => request("/api/tarjetas/pendientes"),
  // 26-ago-26: tarjetas YA clasificadas -- para poder corregirlas (pedido
  // de Martin: "si hoy me confundo no hay vuelta atrás").
  tarjetasSignatures: () => request("/api/tarjetas/signatures"),
  // 2-sep-26: tarjetas propias con la etiqueta ya resuelta (nickname o
  // issuer+network) -- para distinguir "mi Visa" de la de otro usuario
  // del mismo grupo en Cuotas/Vencimientos/Registros.
  tarjetasPropias: () => request("/api/tarjetas"),
  tarjetasRenombrar: (cardId, nickname) =>
    request(`/api/tarjetas/${encodeURIComponent(cardId)}`, {
      method: "PATCH", body: JSON.stringify({ nickname }),
    }),
  estadoCargaManual: (concepto, mes) => request(`/api/cargas/manual?concepto=${encodeURIComponent(concepto)}${mes ? `&mes=${encodeURIComponent(mes)}` : ""}`),
  cargarManual: (body) => request("/api/cargas/manual", { method: "POST", body: JSON.stringify(body) }),
  conceptosCarga: () => request("/api/cargas/conceptos"),
  crearConceptoCarga: (body) => request("/api/cargas/conceptos", { method: "POST", body: JSON.stringify(body) }),
  editarConceptoCarga: (concepto, body) =>
    request(`/api/cargas/conceptos/${encodeURIComponent(concepto)}`, { method: "PATCH", body: JSON.stringify(body) }),
  archivarConceptoCarga: (concepto) =>
    request(`/api/cargas/conceptos/${encodeURIComponent(concepto)}`, { method: "DELETE" }),
  crearCategoria: (categoria) =>
    request("/api/categorias", { method: "POST", body: JSON.stringify({ categoria }) }),
  renombrarCategoria: (categoria, categoriaNueva) =>
    request(`/api/categorias/${encodeURIComponent(categoria)}`, {
      method: "PATCH", body: JSON.stringify({ categoria: categoriaNueva }),
    }),
  archivarCategoria: (categoria) =>
    request(`/api/categorias/${encodeURIComponent(categoria)}`, { method: "DELETE" }),
  rechazarMovimiento: (id) =>
    request(`/api/movimientos-pendientes/${encodeURIComponent(id)}/rechazar`, { method: "POST" }),
  vincularMovimiento: (id, vinculo) =>
    request(`/api/movimientos-pendientes/${encodeURIComponent(id)}/vincular`, {
      method: "POST", body: JSON.stringify(vinculo),
    }),
  movimientosHistorial: () => request("/api/movimientos-historial"),
  deshacerCargaMovimiento: (id) =>
    request(`/api/movimientos-pendientes/${encodeURIComponent(id)}/deshacer-carga`, { method: "POST" }),
  reabrirMovimiento: (id) =>
    request(`/api/movimientos-pendientes/${encodeURIComponent(id)}/reabrir`, { method: "POST" }),
  listarCambios: () => request("/api/deshacer"),
  deshacer: (n = 1) => request(`/api/deshacer?n=${n}`, { method: "POST" }),
  listarDiccionario: () => request("/api/diccionario"),
  agregarPalabra: (palabra, categoria) =>
    request("/api/diccionario", { method: "POST", body: JSON.stringify({ palabra, categoria }) }),
  modificarPalabra: (palabra, categoria) =>
    request(`/api/diccionario/${encodeURIComponent(palabra)}`, { method: "PATCH", body: JSON.stringify({ categoria }) }),
  eliminarPalabra: (palabra) =>
    request(`/api/diccionario/${encodeURIComponent(palabra)}`, { method: "DELETE" }),
  restaurarPalabra: (palabra) =>
    request(`/api/diccionario/${encodeURIComponent(palabra)}/restaurar`, { method: "POST" }),
  proyeccion: () => request("/api/proyeccion"),
  proyectado: () => request("/api/proyectado"),
};
