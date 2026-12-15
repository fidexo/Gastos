// Paleta fija (hasheada por nombre de categoría) para que las categorías se
// puedan distinguir de un vistazo en listas largas (Movimientos, Diccionario)
// sin tener que mapear a mano las ~25 categorías de CATEGORIAS_TC.
const CAT_PALETTE = [
  "bg-orange-500/15 text-orange-600 dark:text-orange-400",
  "bg-violet-500/15 text-violet-600 dark:text-violet-400",
  "bg-cyan-500/15 text-cyan-600 dark:text-cyan-400",
  "bg-pink-500/15 text-pink-600 dark:text-pink-400",
  "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400",
  "bg-blue-500/15 text-blue-600 dark:text-blue-400",
  "bg-amber-500/15 text-amber-600 dark:text-amber-400",
  "bg-rose-500/15 text-rose-600 dark:text-rose-400",
  "bg-teal-500/15 text-teal-600 dark:text-teal-400",
  "bg-indigo-500/15 text-indigo-600 dark:text-indigo-400",
];

// Hex paralelo a CAT_PALETTE (mismo orden, shade 500) para donde se necesita
// un color real de relleno (ej. recharts) en vez de clases Tailwind -- el
// hash es el mismo que categoryColor así una categoría cae siempre en el
// mismo índice en los dos.
const CAT_HEX = ["#f97316", "#8b5cf6", "#06b6d4", "#ec4899", "#10b981", "#3b82f6", "#f59e0b", "#f43f5e", "#14b8a6", "#6366f1"];

function catIndex(cat) {
  if (!cat) return 0;
  let hash = 0;
  for (let i = 0; i < cat.length; i++) hash = (hash * 31 + cat.charCodeAt(i)) >>> 0;
  return hash % CAT_PALETTE.length;
}

export function categoryColor(cat) {
  return CAT_PALETTE[catIndex(cat)];
}

export function categoryHex(cat) {
  return CAT_HEX[catIndex(cat)];
}

export function fmtPesos(n) {
  return new Intl.NumberFormat("es-AR", {
    style: "currency",
    currency: "ARS",
    maximumFractionDigits: 0,
  }).format(Number(n || 0));
}

// Mismo criterio de desambiguación que finance/utils.py::limpiar_numero
// (versión mínima, sin "$"/paréntesis/sufijos "mil"/"k" -- eso es para texto
// pegado de resúmenes bancarios, no para un campo de "monto fijo" tipeado a
// mano). Tres ramas, igual que el original: con "." y "," juntos, el ÚLTIMO
// que aparece es el decimal y el otro es de miles ("1.234,56" -> 1234.56);
// con un solo tipo de separador, un grupo final de 1-2 dígitos es decimal,
// cualquier otro caso es de miles. Antes "Monto fijo" en gastos compartidos
// usaba Number() nativo, que interpreta "15.000" como 15 -- hallazgo real,
// auditoría UX 20-sep-26. La primera versión de este parser no replicaba la
// rama mixta y daba "1.234,56" -> 123456 en vez de 1234.56 (revisión de un
// auditor Sonnet independiente, 21-sep-26).
export function parseMontoArg(texto) {
  let limpio = String(texto ?? "").trim().replace(/\s/g, "");
  if (!limpio) return NaN;
  const tieneComa = limpio.includes(",");
  const tienePunto = limpio.includes(".");
  if (tieneComa && tienePunto) {
    limpio = limpio.lastIndexOf(",") > limpio.lastIndexOf(".")
      ? limpio.replace(/\./g, "").replace(",", ".")
      : limpio.replace(/,/g, "");
  } else if (tieneComa || tienePunto) {
    const sep = tieneComa ? "," : ".";
    const partes = limpio.split(sep);
    const esDecimal = partes.length === 2 && partes[1].length >= 1 && partes[1].length <= 2;
    limpio = esDecimal ? limpio.replace(sep, ".") : limpio.split(sep).join("");
  }
  return Number(limpio);
}
