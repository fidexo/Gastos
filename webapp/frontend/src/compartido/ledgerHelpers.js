import { fmtPesos } from "@/common/format";
import { mesActual, mesANumero, MESES } from "@/common/dates";

// COMPARTIDO (jul-30, V1): lista de gastos individuales de Splitwise con
// una persona -- a diferencia de la KPI "Splitwise"/"Mi Splitwise" (solo el
// saldo agregado), acá se ve el detalle (fecha/descripción/monto/quién
// pagó), como la propia app de Splitwise se lo muestra a los dos lados de
// una amistad. Con familia (Martín): elige la persona (Bea/Daniela/Tomas).
// Sin familia (Dani): siempre "con Martín", sin selector.

export const MONEDAS_LEDGER = ["ARS", "USD"];
export const fmtMonto = (n, moneda) => (moneda === "USD" ? `US$ ${Number(n).toLocaleString("en-US")}` : fmtPesos(n));

// "Qué significa ESTE gasto para personaActual" (1-sep-26, pedido de
// Martin con Splitwise de referencia: "que no diga solo el total de cada
// gasto, sino cuánto corresponde a cada uno" -- priorizado sobre el
// total). `g.partes` viene del backend (services/shared_ledger_db.py::
// _fila_a_movimiento -> finance/split_ledger.py::compute_shares, el MISMO
// motor que calcula los saldos reales) -- nunca se recalcula acá, para
// que el número mostrado nunca pueda desviarse del que de verdad mueve
// el saldo. Devuelve null para pagos (es_pago, no es un gasto compartido)
// o si el gasto no tiene la parte de la contraparte (ej. datos viejos sin
// "partes" -- defensivo, no debería pasar con el backend ya corregido).
export function parteDeGasto(g, personaActual) {
  if (g.es_pago || !g.partes) return null;
  const contraparte = (g.participantes || []).find((p) => p !== personaActual);
  if (!contraparte) return null;
  const parteContraparte = Number(g.partes[contraparte] ?? 0);
  const parteActual = Number(g.partes[personaActual] ?? 0);
  const pagoPersonaActual = g.pagado_por === personaActual;
  const monto = pagoPersonaActual ? parteContraparte : parteActual;
  if (!(monto > 0.005)) return null;
  return { contraparte, monto, teDebe: pagoPersonaActual };
}

// Agrupa el detalle (ya ordenado desc por fecha) en bloques por mes, con
// subtotal de GASTOS por mes (las liquidaciones 🔄 no suman -- son pagos
// entre personas, no consumo). "fecha" viene como "dd/mm/yyyy" del backend.
export function agruparPorMes(detalle) {
  const grupos = [];
  const porClave = {};
  for (const g of detalle) {
    const [, mm, yyyy] = (g.fecha || "").split("/");
    const periodo = g.periodo || "";
    const clave = periodo || (mm && yyyy ? `${yyyy}-${mm}` : "sin-fecha");
    if (!porClave[clave]) {
      const titulo = periodo || (mm && yyyy ? `${MESES[parseInt(mm, 10) - 1]}-${yyyy.slice(2)}` : "Sin fecha");
      porClave[clave] = { clave, titulo, totales: {}, items: [] };
      grupos.push(porClave[clave]);
    }
    porClave[clave].items.push(g);
    if (!g.es_pago && g.origen !== "saldo_inicial") {
      const moneda = g.moneda || "ARS";
      porClave[clave].totales[moneda] = (porClave[clave].totales[moneda] || 0) + (g.monto || 0);
    }
  }
  // Orden natural de un ledger: lo actual arriba, no las cuotas futuras de
  // una recurrencia (ago-4, caso real: "Aire" en 20 cuotas hacía que feb-28
  // apareciera primero y el mes en curso quedara sepultado abajo de todo,
  // "no te enterás qué hay arriba"). Pasado+actual desciende (más reciente
  // primero); lo que todavía no pasó queda debajo, ascendente (lo más
  // próximo primero).
  const actualNum = mesANumero(mesActual());
  const numDe = (g) => { const n = mesANumero(g.titulo); return Number.isNaN(n) ? null : n; };
  const pasadoActual = [], futuro = [], sinFecha = [];
  for (const g of grupos) {
    const n = numDe(g);
    if (n === null) sinFecha.push(g);
    else if (n <= actualNum) pasadoActual.push(g);
    else futuro.push(g);
  }
  pasadoActual.sort((a, b) => numDe(b) - numDe(a));
  futuro.sort((a, b) => numDe(a) - numDe(b));
  return [...pasadoActual, ...futuro, ...sinFecha];
}

// Perfil por persona (ago-20, Tanda C): cada relación bilateral (Martin con
// Daniela/Bea/Tomas/Pedro/...) vive en su propio grupo de Postgres --
// GET /api/ledger?persona=X sólo devuelve ESA relación. La UI sigue
// tratando "Compartido" como un ledger único (mismo `data` de siempre),
// así que se pide una llamada por relación (`relaciones`, de
// GET /api/ledger/relaciones) y se mergean acá -- claves de moneda/persona
// nunca chocan entre relaciones porque cada una tiene una contraparte
// distinta.
export function mergeLedgerPorPersona(payloads) {
  const merged = {
    persona: payloads[0]?.persona || "",
    persona_nombre: payloads[0]?.persona_nombre || "",
    movimientos: [], saldados: [], papelera: [], saldos: {}, transferencias: {}, periodos: [],
  };
  for (const p of payloads) {
    merged.movimientos.push(...(p.movimientos || []));
    merged.saldados.push(...(p.saldados || []));
    merged.papelera.push(...(p.papelera || []));
    merged.periodos.push(...(p.periodos || []));
    for (const [moneda, porPersona] of Object.entries(p.saldos || {})) {
      merged.saldos[moneda] = { ...(merged.saldos[moneda] || {}), ...porPersona };
    }
    for (const [moneda, lista] of Object.entries(p.transferencias || {})) {
      merged.transferencias[moneda] = [...(merged.transferencias[moneda] || []), ...lista];
    }
  }
  // ago-20, pedido de Martin: el orden real (más nuevo primero) importa
  // adentro de cada mes/lista -- el backend no ordena (sólo agrupa),
  // así que se ordena acá una sola vez para todos los consumidores
  // (Gastos, Papelera, gastos saldados). `fecha` es ISO ("YYYY-MM-DD"),
  // compara bien como string sin parsear.
  const porFechaDesc = (a, b) => (b.fecha || "").localeCompare(a.fecha || "");
  merged.movimientos.sort(porFechaDesc);
  merged.saldados.sort(porFechaDesc);
  merged.papelera.sort(porFechaDesc);
  return merged;
}

// A quién pertenece un movimiento, desde el punto de vista de "con quién es
// la relación" -- en un grupo bilateral, el único participante que no es
// el actor. Se usa para saber qué `?persona=` mandarle al backend al
// editar/borrar/restaurar un movimiento que puede venir de CUALQUIER
// relación (la lista de "Gastos" ahora mezcla todas).
export function contraparteDeMov(mov, actor) {
  const actorNorm = (actor || "").toLocaleLowerCase("es");
  return [mov.pagado_por, ...(mov.participantes || [])].find((p) => p && p.toLocaleLowerCase("es") !== actorNorm) || null;
}

// Separa una lista por la relacion bilateral a la que pertenece cada item.
// `movimientoDe` permite reutilizar el mismo criterio con recurrencias: la UI
// le pasa la primera ocurrencia de la serie (y, si no existe, la propia serie,
// que tambien trae pagado_por/participantes). Se preserva el orden original
// dentro de cada grupo para no alterar el orden cronologico del ledger.
// `nombreDe` resuelve el user_id a nombre visible para ordenar los grupos --
// sin esto se ordena por UUID crudo (bug real, 7-sep-26: de cuando `persona`
// era el nombre-string y ordenar por `persona` ordenaba alfabetico gratis).
export function agruparPorContraparte(items, actor, movimientoDe = (item) => item, nombreDe = (persona) => persona) {
  const porPersona = new Map();
  for (const item of items) {
    const movimiento = movimientoDe(item) || item;
    const persona = contraparteDeMov(movimiento, actor) || "Sin identificar";
    if (!porPersona.has(persona)) porPersona.set(persona, []);
    porPersona.get(persona).push(item);
  }
  return [...porPersona.entries()]
    .map(([persona, itemsPersona]) => ({ persona, items: itemsPersona }))
    .sort((a, b) => {
      if (a.persona === "Sin identificar") return 1;
      if (b.persona === "Sin identificar") return -1;
      return nombreDe(a.persona).localeCompare(nombreDe(b.persona), "es");
    });
}

// Regla de negocio "los splits deben sumar el total/100%", antes
// reimplementada a mano en dos componentes (CompartidoCard.jsx y
// Registros.jsx) con la misma tolerancia escrita dos veces -- riesgo real
// de desincronización si algún día cambia (mismo patrón que ya pasó una
// vez con recalcularAccionables, ver dashboardResumenHelpers.js). "igual"
// (sin splits que validar) y cualquier otro modo devuelven false.
export function splitsInvalidos(modo, totalSplits, montoEsperado) {
  if (modo === "exacto") return Math.abs(totalSplits - montoEsperado) > 1;
  if (modo === "porcentaje") return Math.abs(totalSplits - 100) > 0.1;
  return false;
}

// Liquidar por período (ago-5, opción C del mockup): espejo en JS de
// repartir_por_periodo (finance/split_ledger.py) -- sólo para armar la
// vista previa "esto va a saldar" en vivo mientras se escribe el monto, sin
// ir y volver al backend en cada tecla. El backend vuelve a calcular esto
// mismo al confirmar (fuente de la verdad); acá sólo se muestra el
// desglose, nunca se decide plata real. `periodosOrdenados` = filas de
// `data.periodos` para una contraparte/moneda, ya sin cerrar y con
// saldo > 0, ordenadas del más viejo al más nuevo.
export function repartirPorPeriodo(periodosOrdenados, monto) {
  let restante = Number(monto) || 0;
  const partes = [];
  for (const p of periodosOrdenados) {
    if (restante <= 0.004) break;
    const total = Math.abs(p.saldo);
    if (total <= 0.004) continue;
    const cubre = Math.min(restante, total);
    partes.push({ periodo: p.periodo, cubre, total, completo: cubre >= total - 0.004 });
    restante -= cubre;
  }
  return { partes, excedente: Math.max(0, restante) };
}
