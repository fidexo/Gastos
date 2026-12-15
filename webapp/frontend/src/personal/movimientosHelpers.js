import { createElement } from "react";
import {
  Bike, Car, Dumbbell, Gift, GraduationCap, Home, PawPrint, Pill, Plane, Shirt,
  ShoppingCart, Tag, Ticket, Tv, UtensilsCrossed, Zap,
} from "lucide-react";
import { api } from "@/lib/api";
import { MESES } from "@/common/dates";

export function restaurar(fila) {
  if (fila.hoja === "GASTOS BOT") return api.restaurarGasto(fila.fila);
  if (fila.hoja === "GASTOS TC") return api.restaurarGastoTC(fila.fila);
  return api.restaurarMail(fila.banco, fila.fila);
}

export const esTarjeta = (fila) => fila.hoja === "GASTOS TC";
export const esManual = (fila) => fila.hoja === "GASTOS BOT";

// Endpoints de edición según de dónde viene la fila (Manual, Tarjeta, Mail).
// El compartido de Tarjeta va por el mismo endpoint que Manual (bug real
// 23-nov-26: el backend ya lo contemplaba, la UI no lo ofrecía).
export function accionesDe(fila) {
  if (esTarjeta(fila)) {
    return { modificar: api.modificarGastoTC, eliminar: api.eliminarGastoTC, compartir: api.modificarCompartidoGasto };
  }
  if (fila.banco) {
    return {
      modificar: (id, campo, valor) => api.modificarMail(fila.banco, id, campo, valor),
      eliminar: (id) => api.eliminarMail(fila.banco, id),
      compartir: (id, cambio) => api.modificarCompartidoMail(fila.banco, id, cambio),
    };
  }
  return { modificar: api.modificarGasto, eliminar: api.eliminarGasto, compartir: api.modificarCompartidoGasto };
}

export const estaCompartido = (fila) => Boolean(fila.compartido_tipo && fila.compartido_tipo !== "No");

// Cuánto de la fila es de la otra persona, en pesos. compartido_valor
// guarda SIEMPRE pesos, aunque el tipo sea "%" (servicios.compartido_final
// convierte el porcentaje a pesos antes de guardar; verificado en
// producción 8-dic-26: todas las filas "%" tienen valor > 100).
export const parteCompartida = (fila) => (estaCompartido(fila) ? Number(fila.compartido_valor || 0) : 0);

// Estado de compartido para volver atrás: en pesos exactos, sin recalcular.
export const compartidoGuardado = (fila) => (estaCompartido(fila) && fila.compartido_con
  ? { compartido: true, compartido_con: fila.compartido_con, compartido_tipo: "$", compartido_valor: Number(fila.compartido_valor) }
  : { compartido: false });

const DIAS = ["Domingo", "Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado"];

export function etiquetaDia(iso) {
  const [a, m, d] = iso.split("-").map(Number);
  return `${DIAS[new Date(a, m - 1, d).getDay()]} ${d} ${MESES[m - 1]}`;
}

// Corre todos los reversores aunque alguno falle; devuelve los mensajes de
// los que fallaron (hallazgo Codex 9-dic-26: antes el primero que fallaba
// cortaba el resto en silencio).
export async function deshacerTodo(reversores) {
  const fallas = [];
  for (const deshacer of reversores) {
    try { await deshacer(); } catch (e) { fallas.push(e.message); }
  }
  return fallas;
}

export const diaCorto = (iso) => `${iso.slice(8)}/${iso.slice(5, 7)}`;

// Ícono por palabra clave de la categoría (las categorías son de cada
// usuario, no hay un catálogo fijo); el resto cae en una etiqueta genérica.
const ICONOS = [
  [/super|almac|verdul|carnic/i, ShoppingCart],
  [/hogar|casa|expensa|alquiler|depto/i, Home],
  [/salida|restaur|comida|bar\b|cafe/i, UtensilsCrossed],
  [/transp|uber|nafta|auto|peaje|estacion/i, Car],
  [/mascot|veterin/i, PawPrint],
  [/delivery|rappi|pedidos/i, Bike],
  [/salud|farmac|medic|prepaga/i, Pill],
  [/servicio|digital|stream|suscrip/i, Tv],
  [/luz|gas\b|agua|internet|telef/i, Zap],
  [/ropa|indument/i, Shirt],
  [/educ|curso|colegio|libro/i, GraduationCap],
  [/viaje|vacacion|hotel|vuelo/i, Plane],
  [/regalo/i, Gift],
  [/entreten|espect|cine|teatro/i, Ticket],
  [/gimnas|deport/i, Dumbbell],
];

export const iconoCategoria = (categoria, props) =>
  createElement(ICONOS.find(([re]) => re.test(categoria || ""))?.[1] ?? Tag, { "aria-hidden": true, ...props });

// "Fijos" (10-dic-26, pedido de Martin): los pagos de gastos fijos de Mis
// Pagos (expensas, ABL...) no son gastos de Movs -- un aviso vinculado a
// expensas no crea gasto, para no contarlo dos veces --, así que no
// aparecían en ningún lado de esta pantalla. Se muestran de solo lectura;
// el pago de las tarjetas no, porque sus consumos ya están en Tarjeta.
export function pagosFijosComoFilas(estado) {
  return Object.values(estado?.conceptos || {})
    .filter((c) => !c.tarjeta)
    .flatMap((c) => (c.pagos || []).map((p) => ({
      fila: `fijo-${p.id}`, hoja: "MIS PAGOS", fijo: true,
      descripcion: c.label, categoria: "Gasto fijo", monto: Number(p.monto) || 0,
      fecha: p.fecha || "", nota: p.nota || "",
    })));
}
