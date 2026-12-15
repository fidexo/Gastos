export const MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"];

export function mesActual() {
  const d = new Date();
  return `${MESES[d.getMonth()]}-${String(d.getFullYear()).slice(2)}`;
}

// Fecha civil de hoy en Argentina, "aaaa-mm-dd" (auditoría Codex 12-dic-26:
// con la zona del dispositivo, un vencimiento o un pago podían correrse un día).
export function hoyAR() {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "America/Argentina/Buenos_Aires" }).format(new Date());
}

export function mesANumero(mesStr) {
  const [abr, aa] = mesStr.split("-");
  return parseInt(aa, 10) * 12 + MESES.indexOf(abr);
}

export function sumarMes(mesStr, delta) {
  const [abbr, yy] = mesStr.split("-");
  let idx = MESES.indexOf(abbr.toLowerCase().trim()) + delta;
  let year = 2000 + parseInt(yy, 10);
  while (idx < 0) { idx += 12; year -= 1; }
  while (idx > 11) { idx -= 12; year += 1; }
  return `${MESES[idx]}-${String(year).slice(2)}`;
}

// Rango de meses para los desplegables de "Mes" (en vez de un campo de texto
// libre, incómodo de tipear a mano) -- de más reciente/futuro a más viejo,
// centrado en el mes actual. `adelante` cubre casos como cargar algo para
// el mes que viene antes de que empiece.
export function mesesCercanos(atras = 8, adelante = 3) {
  const actual = mesActual();
  const out = [];
  for (let d = adelante; d >= -atras; d--) out.push(sumarMes(actual, d));
  return out;
}
