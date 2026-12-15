import { ArrowDown, ArrowUp, CircleAlert, Equal, ListFilter, PieChart, Scale } from "lucide-react";
import { Cell, Pie, PieChart as RePieChart } from "recharts";
import { useNavigate } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { Card, CardAction, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { ChartContainer, ChartTooltip, ChartTooltipContent } from "@/components/ui/chart";
import { categoryColor, categoryHex, fmtPesos } from "@/common/format";
import { EmptyState } from "@/components/EmptyState";
import { CollapsibleCard, MesSelector } from "./DashboardShared";
import { distribucionPorCategoria } from "./dashboardCategoriasHelpers";

const OTRAS_HEX = "#94a3b8";

// Ranking/comparativo → Movimientos filtrado (hallazgo real, ago-26): antes
// ninguna fila era clickeable -- toda la razón de ser de esta pantalla es
// "dónde se fue la plata" y la respuesta se cortaba en el total de
// categoría, obligando a recordar el nombre e ir a filtrar Movimientos a
// mano. Reusa el mismo mecanismo de localStorage que ya usa Movimientos.jsx
// para restaurar mes/fuente/búsqueda al montar -- la búsqueda de texto ya
// matchea contra categoría, no hace falta un filtro nuevo.
function irAMovimientos(navigate, categoria) {
  // Bug real (ago-26, reportado por Martin): setear solo mes/fuente/busqueda
  // dejaba el texto precargado pero filtrando nomás el mes actual -- "Buscar
  // en todo el historial y todas las fuentes" es un botón aparte que hay que
  // tocar a mano. Este flag hace que Movimientos.jsx dispare esa búsqueda
  // completa solo, ya que quien clickea acá quiere VER TODO de esa categoría,
  // no un mes puntual.
  localStorage.setItem("fincheck-movimientos-busqueda", categoria);
  // categoria-auto (no busqueda-auto): bug real (26-oct-26) -- el buscador
  // de Movimientos matchea por substring en descripción O categoría, así
  // que clickear "Hogar" acá también traía "Hogar y Jardín" o cualquier
  // gasto con "hogar" en la descripción. Esto le pide a Movimientos.jsx un
  // filtro EXACTO de categoría en vez de reusar la búsqueda de texto libre.
  localStorage.setItem("fincheck-movimientos-categoria-auto", "1");
  navigate("/movimientos");
}

const MAX_ALERTAS_VISIBLES = 3;
const MAX_RANKING_VISIBLE = 6;
const MAX_COMPARATIVO_VISIBLE = 5;

function Variacion({ diferencia }) {
  const Icono = diferencia > 0 ? ArrowUp : diferencia < 0 ? ArrowDown : Equal;
  const color = diferencia > 0 ? "text-destructive" : diferencia < 0 ? "text-success" : "text-muted-foreground";
  return (
    <span className={`inline-flex items-center gap-1 font-medium ${color}`}>
      <Icono className="h-3.5 w-3.5" />
      {diferencia > 0 ? "+" : ""}{fmtPesos(Math.abs(diferencia))}
    </span>
  );
}

// Ranking del mes elegido: misma regla de "fuera de rango" de siempre (40%
// sobre el promedio, o sin promedio) -- ver skill diccionario-clasificacion
// para el origen de `promedios`. Solo cambia que ahora vive en una función
// aparte para no recalcularlo mezclado con el resto del JSX.
function construirRanking(data, iMes) {
  return Object.entries(data.series)
    .map(([cat, serie]) => {
      const v = serie[iMes] || 0;
      const p = data.promedios[cat] || 0;
      const pctSobrePromedio = v > 0 && p > 0 ? Math.round(((v - p) / p) * 100) : null;
      return { cat, v, p, fueraDeRango: v > 0 && ((p > 0 && pctSobrePromedio >= 40) || p <= 0), pctSobrePromedio };
    })
    .filter((r) => r.v > 0)
    .sort((a, b) => b.v - a.v);
}

// Resumen del mes elegido contra el mes INMEDIATAMENTE anterior en
// data.meses -- todo derivado de data.series, sin request nuevo. Sin mes
// anterior (primer mes disponible, iMes===0) no hay nada contra qué
// comparar, así que hayMesAnterior queda en false y el resto de la
// pantalla no debe mostrar esa comparación.
function calcularResumenMes(data, iMes) {
  const categorias = Object.keys(data.series);
  const totalMes = categorias.reduce((s, cat) => s + (data.series[cat][iMes] || 0), 0);
  const hayMesAnterior = iMes > 0;
  const totalAnterior = hayMesAnterior
    ? categorias.reduce((s, cat) => s + (data.series[cat][iMes - 1] || 0), 0)
    : null;
  return {
    totalMes, hayMesAnterior, totalAnterior,
    diferenciaTotal: hayMesAnterior ? totalMes - totalAnterior : null,
  };
}

// Copy de la variación del total contra el mes anterior -- siempre en
// pesos, nunca porcentaje (una base anterior baja o en cero da porcentajes
// engañosos, ej. 300% de un mes que gastó $100).
function textoVariacionMes(diferenciaTotal, mesAnterior) {
  if (diferenciaTotal > 0) return `${fmtPesos(diferenciaTotal)} más que ${mesAnterior}`;
  if (diferenciaTotal < 0) return `${fmtPesos(Math.abs(diferenciaTotal))} menos que ${mesAnterior}`;
  return `Sin cambios frente a ${mesAnterior}`;
}

// Comparativo entre dos meses cualquiera (Desde/Hasta, no necesariamente
// consecutivos ni en orden cronológico) -- SIEMPRE v2 - v1 ("Hasta" menos
// "Desde"), sin importar cuál de los dos eligió el usuario como más nuevo.
// esNueva/dejoDeGastar marcan los casos 0→algo y algo→0 para el copy.
function construirComparativo(data, iComp1, iComp2) {
  return Object.entries(data.series)
    .map(([cat, serie]) => {
      const v1 = serie[iComp1] || 0;
      const v2 = serie[iComp2] || 0;
      return {
        cat, v1, v2, diferencia: v2 - v1,
        esNueva: v1 === 0 && v2 > 0, dejoDeGastar: v1 > 0 && v2 === 0,
      };
    })
    .filter((r) => r.v1 > 0 || r.v2 > 0)
    .sort((a, b) => Math.abs(b.diferencia) - Math.abs(a.diferencia));
}

function FilaComparativo({ r, onClick }) {
  return (
    <button
      type="button" onClick={onClick}
      className="grid w-full grid-cols-[minmax(0,1fr)_auto] items-center gap-3 py-3 text-left first:pt-0 last:pb-0 hover:bg-muted/40 -mx-1 px-1 rounded-lg"
    >
      <div className="min-w-0">
        <div className="whitespace-normal break-words text-sm font-medium">{r.cat}</div>
        <div className="text-xs text-muted-foreground">
          {fmtPesos(r.v1)} → {fmtPesos(r.v2)}
          {r.esNueva && " · categoría nueva"}
          {r.dejoDeGastar && " · dejó de tener gasto"}
        </div>
      </div>
      <Variacion diferencia={r.diferencia} />
    </button>
  );
}

export function CategoriasSegment({
  data, mesElegido, meses, setMesSel, catModo, setCatModo,
  mesComp1Sel, setMesComp1Sel, mesComp2Sel, setMesComp2Sel, colapsadas, toggleColapsada,
}) {
  const navigate = useNavigate();
  const iMes = data.meses.indexOf(mesElegido);
  const ultimoMes = data.meses[data.meses.length - 1];
  const ranking = construirRanking(data, iMes);
  const resumenMes = calcularResumenMes(data, iMes);
  const totalMes = resumenMes.totalMes;
  const mesAnterior = resumenMes.hayMesAnterior ? data.meses[iMes - 1] : null;
  const maxMes = ranking[0]?.v || 1;
  const fueraDeRango = ranking.filter((r) => r.fueraDeRango);
  const distribucion = distribucionPorCategoria(ranking);

  const mesComp2 = mesComp2Sel && data.meses.includes(mesComp2Sel) ? mesComp2Sel : ultimoMes;
  const iComp2 = data.meses.indexOf(mesComp2);
  const mesComp1Default = data.meses[Math.max(0, iComp2 - 1)];
  const mesComp1 = mesComp1Sel && data.meses.includes(mesComp1Sel) ? mesComp1Sel : mesComp1Default;
  const iComp1 = data.meses.indexOf(mesComp1);
  const comparativo = construirComparativo(data, iComp1, iComp2);
  const total1 = comparativo.reduce((s, r) => s + r.v1, 0);
  const total2 = comparativo.reduce((s, r) => s + r.v2, 0);
  const diferenciaTotal = total2 - total1;
  const mayorSuba = comparativo.filter((r) => r.diferencia > 0).sort((a, b) => b.diferencia - a.diferencia)[0];
  const mayorBaja = comparativo.filter((r) => r.diferencia < 0).sort((a, b) => a.diferencia - b.diferencia)[0];
  const comparativoPrincipal = comparativo.slice(0, MAX_COMPARATIVO_VISIBLE);
  const comparativoResto = comparativo.slice(MAX_COMPARATIVO_VISIBLE);

  return (
    <div className="space-y-4">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <h2 className="text-xl font-semibold">Dónde se fue la plata</h2>
          <p className="text-sm text-muted-foreground">Qué categorías pesan más y cuáles se movieron fuera de lo habitual.</p>
        </div>
        {/* aria-pressed (hallazgo real): el activo/inactivo se transmitía
            solo por color -- un lector de pantalla no tenía forma de saber
            cuál de los dos modos está activo. */}
        <div className="flex rounded-xl bg-muted/60 p-1" role="group" aria-label="Modo de vista">
          <Button size="sm" variant={catModo === "actual" ? "default" : "ghost"} aria-pressed={catModo === "actual"} onClick={() => setCatModo("actual")}>Este mes</Button>
          <Button size="sm" variant={catModo === "comparar" ? "default" : "ghost"} aria-pressed={catModo === "comparar"} onClick={() => setCatModo("comparar")}>Comparar</Button>
        </div>
      </div>

      {catModo === "actual" && (
        <>
          <MesSelector meses={meses} value={mesElegido} onChange={setMesSel} />
          {ranking.length === 0 ? (
            <Card><CardContent><EmptyState icon={PieChart} title="Sin datos de categorías" description={`No hay gastos cargados en ${mesElegido} todavía.`} /></CardContent></Card>
          ) : (
            <>
              <Card className="overflow-hidden border-primary/20">
                <CardContent className="grid gap-5 p-5 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-center">
                  <div>
                    <div className="eyebrow mb-2">Gasto categorizado · {mesElegido}</div>
                    <div className="text-3xl font-semibold tracking-tight">{fmtPesos(totalMes)}</div>
                    <p className="mt-1 text-sm text-muted-foreground">Distribuido entre {ranking.length} {ranking.length === 1 ? "categoría" : "categorías"} con gasto.</p>
                    {resumenMes.hayMesAnterior && (
                      <p className={`mt-1.5 text-sm font-medium ${resumenMes.diferenciaTotal > 0 ? "text-destructive" : resumenMes.diferenciaTotal < 0 ? "text-success" : "text-muted-foreground"}`}>
                        {textoVariacionMes(resumenMes.diferenciaTotal, mesAnterior)}
                      </p>
                    )}
                  </div>
                  <div className="rounded-xl bg-muted/55 p-4 sm:min-w-56">
                    <div className="text-xs text-muted-foreground">Principal destino</div>
                    <div className="mt-1 flex items-center gap-2 font-semibold"><span className={`h-2.5 w-2.5 rounded-full ${categoryColor(ranking[0].cat).split(" ")[0]}`} />{ranking[0].cat}</div>
                    <div className="mt-1 text-sm text-muted-foreground">{fmtPesos(ranking[0].v)} · {totalMes > 0 ? Math.round((ranking[0].v / totalMes) * 100) : 0}% del total</div>
                  </div>
                </CardContent>
              </Card>

              {fueraDeRango.length > 0 && (
                <Card className="border-warning/35 bg-warning/5">
                  <CardHeader><CardTitle className="flex items-center gap-2 text-base"><CircleAlert className="h-4 w-4 text-warning" />Para mirar</CardTitle></CardHeader>
                  <CardContent className="space-y-3">
                    {fueraDeRango.slice(0, MAX_ALERTAS_VISIBLES).map((r) => {
                      const exceso = r.p > 0 ? r.v - r.p : null;
                      return (
                        <div key={r.cat} className="text-sm">
                          <div className="flex items-center justify-between gap-3">
                            <span className="whitespace-normal break-words font-medium">{r.cat}</span>
                            <span className="shrink-0 font-semibold">{fmtPesos(r.v)}</span>
                          </div>
                          <div className="mt-0.5 text-xs">
                            {exceso !== null
                              ? <><span className="font-medium text-warning">{fmtPesos(exceso)} sobre su promedio</span><span className="text-muted-foreground"> · +{r.pctSobrePromedio}%</span></>
                              : <span className="text-muted-foreground">Sin promedio previo</span>}
                          </div>
                        </div>
                      );
                    })}
                    {fueraDeRango.length > MAX_ALERTAS_VISIBLES && (
                      <div className="text-xs text-muted-foreground">
                        Y {fueraDeRango.length - MAX_ALERTAS_VISIBLES} {fueraDeRango.length - MAX_ALERTAS_VISIBLES === 1 ? "categoría más" : "categorías más"} fuera de rango.
                      </div>
                    )}
                  </CardContent>
                </Card>
              )}

              <Card>
                <CardHeader>
                  <CardTitle className="flex items-center gap-2 text-base"><PieChart className="h-4 w-4" />Ranking del mes</CardTitle>
                  {/* Dona con las mismas MAX_DONA_VISIBLE categorías del ranking de
                      abajo (+ "Otras" si sobra algo) -- mismo color por categoría que
                      el punto de color de cada fila (categoryHex espeja el hash de
                      categoryColor), para que dona y lista se lean como una sola cosa. */}
                  <CardAction>
                    <ChartContainer config={{}} className="aspect-square h-16 w-16">
                      <RePieChart>
                        <ChartTooltip
                          content={
                            <ChartTooltipContent
                              hideLabel
                              formatter={(value, name) => (
                                <div className="flex w-full items-center justify-between gap-3">
                                  <span className="text-muted-foreground">{name}</span>
                                  <span className="font-mono font-medium text-foreground tabular-nums">{fmtPesos(value)}</span>
                                </div>
                              )}
                            />
                          }
                        />
                        <Pie data={distribucion} dataKey="v" nameKey="cat" innerRadius={22} outerRadius={32} paddingAngle={2} strokeWidth={1}>
                          {distribucion.map((entry) => (
                            <Cell key={entry.cat} fill={entry.cat === "Otras" ? OTRAS_HEX : categoryHex(entry.cat)} />
                          ))}
                        </Pie>
                      </RePieChart>
                    </ChartContainer>
                  </CardAction>
                </CardHeader>
                <CardContent className="space-y-4">
                  {/* Clickeable a Movimientos filtrado (hallazgo real): antes
                      el ranking terminaba en el total de categoría, sin forma
                      de ver qué transacciones lo componen. */}
                  {ranking.slice(0, MAX_RANKING_VISIBLE).map((r, i) => (
                    <button
                      type="button" key={r.cat}
                      onClick={() => irAMovimientos(navigate, r.cat)}
                      className="block w-full space-y-1.5 text-left hover:bg-muted/40 -mx-1 px-1 py-1 rounded-lg"
                    >
                      <div className="flex items-center justify-between gap-3 text-sm">
                        <div className="flex min-w-0 items-center gap-2">
                          <span className="w-4 text-xs text-muted-foreground">{i + 1}</span>
                          <span className={`h-2 w-2 shrink-0 rounded-full ${categoryColor(r.cat).split(" ")[0]}`} />
                          <span className="whitespace-normal break-words font-medium">{r.cat}</span>
                        </div>
                        <div className="shrink-0 text-right">
                          <span className="font-semibold">{fmtPesos(r.v)}</span>
                          <span className="ml-1.5 text-xs text-muted-foreground">{totalMes > 0 ? Math.round((r.v / totalMes) * 100) : 0}%</span>
                        </div>
                      </div>
                      <div className="ml-6 h-2 overflow-hidden rounded-full bg-muted"><div className="h-full rounded-full bg-primary" style={{ width: `${(r.v / maxMes) * 100}%` }} /></div>
                    </button>
                  ))}
                </CardContent>
              </Card>

              <CollapsibleCard id="categorias" colapsadas={colapsadas} onToggle={toggleColapsada} title={<><ListFilter className="h-4 w-4" />Todas las categorías · detalle</>} summary={`${ranking.length}`} defaultCollapsed>
                <div className="divide-y divide-border/60">{ranking.map((r) => (
                  <button
                    type="button" key={r.cat}
                    onClick={() => irAMovimientos(navigate, r.cat)}
                    className="flex w-full items-center justify-between gap-3 py-2.5 text-left text-sm hover:bg-muted/40 -mx-1 px-1 rounded-lg"
                  >
                    <div className="min-w-0"><div className="whitespace-normal break-words font-medium">{r.cat}</div><div className="text-xs text-muted-foreground">{totalMes > 0 ? Math.round((r.v / totalMes) * 100) : 0}% del total{r.p > 0 ? ` · prom. ${fmtPesos(r.p)}` : ""}</div></div>
                    <span className="shrink-0 font-semibold">{fmtPesos(r.v)}</span>
                  </button>
                ))}</div>
              </CollapsibleCard>
            </>
          )}
        </>
      )}

      {catModo === "comparar" && (
        <>
          <div className="flex flex-wrap items-center gap-2"><MesSelector meses={meses} value={mesComp1} onChange={setMesComp1Sel} label="Desde:" /><MesSelector meses={meses} value={mesComp2} onChange={setMesComp2Sel} label="Hasta:" /></div>
          {comparativo.length === 0 ? (
            <Card><CardContent><EmptyState icon={Scale} title="Sin datos para comparar" description={`No hay gastos cargados en ${mesComp1} ni ${mesComp2}.`} /></CardContent></Card>
          ) : (
            <>
              <Card className="border-primary/20">
                <CardContent className="grid gap-4 p-5 sm:grid-cols-3">
                  <div><div className="text-xs text-muted-foreground">{mesComp1}</div><div className="mt-1 text-xl font-semibold">{fmtPesos(total1)}</div></div>
                  <div><div className="text-xs text-muted-foreground">{mesComp2}</div><div className="mt-1 text-xl font-semibold">{fmtPesos(total2)}</div></div>
                  <div className="rounded-xl bg-muted/55 p-3"><div className="text-xs text-muted-foreground">Cambio total <span className="opacity-70">(Hasta − Desde)</span></div><div className="mt-1 text-lg"><Variacion diferencia={diferenciaTotal} /></div></div>
                </CardContent>
              </Card>

              {(mayorSuba || mayorBaja) && <div className="grid gap-3 sm:grid-cols-2">
                {mayorSuba && <Card><CardContent className="p-4"><div className="flex items-center gap-2 text-xs text-muted-foreground"><ArrowUp className="h-3.5 w-3.5 text-destructive" />Mayor suba</div><div className="mt-2 flex items-end justify-between gap-3"><span className="whitespace-normal break-words font-semibold">{mayorSuba.cat}</span><Variacion diferencia={mayorSuba.diferencia} /></div></CardContent></Card>}
                {mayorBaja && <Card><CardContent className="p-4"><div className="flex items-center gap-2 text-xs text-muted-foreground"><ArrowDown className="h-3.5 w-3.5 text-success" />Mayor baja</div><div className="mt-2 flex items-end justify-between gap-3"><span className="whitespace-normal break-words font-semibold">{mayorBaja.cat}</span><Variacion diferencia={mayorBaja.diferencia} /></div></CardContent></Card>}
              </div>}

              <Card>
                <CardHeader><CardTitle className="flex items-center gap-2 text-base"><Scale className="h-4 w-4" />Qué explicó el cambio</CardTitle></CardHeader>
                <CardContent className="divide-y divide-border/60">
                  {comparativoPrincipal.map((r) => <FilaComparativo key={r.cat} r={r} onClick={() => irAMovimientos(navigate, r.cat)} />)}
                </CardContent>
              </Card>

              {comparativoResto.length > 0 && (
                <CollapsibleCard id="categorias-comparar-resto" colapsadas={colapsadas} onToggle={toggleColapsada}
                                 title="Resto de las categorías" summary={`${comparativoResto.length}`} defaultCollapsed>
                  <div className="divide-y divide-border/60">
                    {comparativoResto.map((r) => <FilaComparativo key={r.cat} r={r} onClick={() => irAMovimientos(navigate, r.cat)} />)}
                  </div>
                </CollapsibleCard>
              )}
            </>
          )}
        </>
      )}
    </div>
  );
}
