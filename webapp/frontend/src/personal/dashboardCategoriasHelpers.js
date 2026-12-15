const MAX_DONA_VISIBLE = 5;

// Agrupa lo que sobra de maxVisible en una sola porción "Otras" -- separada
// del componente para poder probar el aggregation sin montar recharts.
// Archivo aparte, no un .jsx de componentes (ver react-refresh/only-export-components
// en dashboardRouting.js): mezclar una función con componentes en el mismo
// archivo rompe el Fast Refresh de Vite en desarrollo.
export function distribucionPorCategoria(ranking, maxVisible = MAX_DONA_VISIBLE) {
  const resto = ranking.slice(maxVisible).reduce((s, r) => s + r.v, 0);
  return resto > 0 ? [...ranking.slice(0, maxVisible), { cat: "Otras", v: resto }] : ranking.slice(0, maxVisible);
}
