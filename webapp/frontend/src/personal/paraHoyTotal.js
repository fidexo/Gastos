// recalcularTotal ("Hoy confiable", ago-26): réplica EXACTA de la fórmula
// del backend (webapp/backend/main.py::para_hoy, "total = len(vencimientos)
// + len(mis_pagos_vencidos) + len(movimientos) +
// len(cargas_manuales_pendientes) + len(conexiones_rotas) +
// len(solicitudes_conexion) + len(recurrencias_bloqueadas)") -- no una
// fórmula inventada del lado del cliente.
//
// Corregido (1-sep-26, pedido de Martin): "conexiones_rotas" volvió a
// contar acá -- revierte la reorganización de ago-26 de abajo, que había
// sacado TODA conexión (rota o nunca conectada) de Hoy. Una conexión que
// dejó de funcionar significa que dejamos de leer gastos reales sin que el
// usuario se entere -- eso sí es urgente y sí compite con lo demás de Hoy.
// "Nunca conectaste" sigue sin contar (no aparece en conexiones_rotas).
// "mis_pagos_vencidos" (ago-26, ver services/mis_pagos.py): mis propios
// gastos fijos con vencimiento ya pasado y sin marcar pagados -- distinto
// de la vieja "pagos familiares pendientes" (esa no vuelve, ver Pagos.jsx).
// Usada para recalcular el contador tras un retiro local (sin refetch). Si
// esa fórmula del backend cambia, esta función queda
// desactualizada -- ver test en DashboardParaHoy.test.jsx.
//
// Archivo aparte de DashboardParaHoy.jsx (no un componente): exportar una
// función no-componente desde un archivo de componentes rompe Fast Refresh
// (react-refresh/only-export-components).
// Nombre para mostrar de un concepto de "Mis Pagos" -- la clave interna
// "UVA" (así vive en services/mis_pagos.py, matchea el crédito
// hipotecario UVA) se muestra como "Depto" en toda la UI, más claro para
// Martin que "UVA" a secas. Los demás conceptos se muestran tal cual.
export function nombreConcepto(concepto) {
  return concepto === "UVA" ? "Depto" : concepto;
}

export function recalcularTotal(data) {
  return (data?.vencimientos?.length || 0)
    + (data?.mis_pagos_vencidos?.length || 0)
    + (data?.movimientos?.length || 0)
    + (data?.cargas_manuales_pendientes?.length || 0)
    + (data?.conexiones_rotas?.length || 0)
    + (data?.solicitudes_conexion?.length || 0)
    + (data?.recurrencias_bloqueadas?.length || 0);
}

// Agrupación de Hoy (ago-26, "Hoy confiable"): la accionabilidad manda
// sobre la fecha -- un cierre de tarjeta nunca tiene botón ni monto propio
// (ver _leer_vencimientos_para_hoy en main.py, tipo "cierre" nunca trae
// "monto"), así que va a Información sin importar cuán reciente sea.
// Clasifica por CAMPOS estructurados (tipo/dias), nunca por el texto que
// se muestra ("cierra"/"vence"). Exportadas acá (no en DashboardParaHoy.jsx)
// para que recalcularAccionables use la MISMA regla que la pantalla en vez
// de reimplementarla -- las dos coexistían por separado hasta que un code
// review encontró que podían desincronizarse (ago-12).
export function esVencimientoUrgente(v) {
  return v.tipo === "vencimiento" && v.dias <= 1;
}
export function esVencimientoProximo(v) {
  return v.tipo === "vencimiento" && v.dias > 1;
}
export function esVencimientoInformativo(v) {
  return v.tipo === "cierre";
}

// El badge de Hoy representa trabajo accionable, no todo lo informativo.
// Vencimientos a más de un día y cierres se siguen mostrando en la Agenda,
// pero no compiten con lo que requiere una decisión ahora.
//
// Corregido (1-sep-26, pedido de Martin, revierte la reorganización ago-26
// de abajo): una conexión ROTA vuelve a contar acá y para TODOS los
// usuarios, no solo Martin -- antes solo él se enteraba (por Telegram) de
// que un token murió; el resto de la gente seguía creyendo que sus gastos
// se estaban leyendo bien. Ver conexiones_rotas en el backend: solo lista
// lo que dejó de funcionar, "nunca conectado" sigue sin ser urgente.
export function recalcularAccionables(data) {
  const vencimientosUrgentes = (data?.vencimientos || []).filter(esVencimientoUrgente).length;
  return vencimientosUrgentes
    + (data?.mis_pagos_vencidos?.length || 0)
    + (data?.movimientos?.length || 0)
    + (data?.cargas_manuales_pendientes?.length || 0)
    + (data?.conexiones_rotas?.length || 0)
    + (data?.solicitudes_conexion?.length || 0)
    + (data?.recurrencias_bloqueadas?.length || 0);
}
