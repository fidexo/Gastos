// Serie cronológica de saldo para el gráfico de "Historial mensual" --
// data.meses ya viene ascendente (el `meses` prop del componente está
// invertido a propósito para el selector/la tabla, "más reciente primero").
// Archivo aparte, no un .jsx de componentes (ver react-refresh/only-export-components
// en dashboardRouting.js): mezclar una función con componentes en el mismo
// archivo rompe el Fast Refresh de Vite en desarrollo.
export function historialSaldoPorMes(data) {
  return data.meses.map((mes) => ({ mes, saldo: Number(data.kpis[mes]?.saldo || 0) }));
}
