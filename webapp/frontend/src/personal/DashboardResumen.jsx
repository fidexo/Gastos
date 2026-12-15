import { useCallback, useEffect, useState } from "react";
import { CartesianGrid, Line, LineChart, ReferenceLine, XAxis } from "recharts";
import { Card, CardContent } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import {
  ArrowDownRight, ArrowRight, ArrowUpRight, CalendarClock, CreditCard,
  PieChart, Scale, Sparkles, TrendingDown, TrendingUp, Wallet,
} from "lucide-react";
import { fmtPesos } from "@/common/format";
import { fadeScrollRef } from "@/common/useFadeScrollX";
import { CollapsibleCard, MesSelector } from "./DashboardShared";
import { api } from "@/lib/api";
import { AnimatedNumber } from "@/components/ui/animated-number";
import { ChartContainer, ChartTooltip, ChartTooltipContent } from "@/components/ui/chart";
import { historialSaldoPorMes } from "./dashboardResumenHelpers";

function Variacion({ actual, anterior }) {
  // anterior===null: no hay mes anterior. anterior===0: SÍ hay mes anterior
  // y gastó $0 -- antes ambos casos pisaban "Sin comparación anterior"
  // (hallazgo real): alguien que no gastó nada el mes pasado perdía el dato
  // más útil (que este mes es un aumento real) tratado igual que "sin dato".
  if (anterior == null) return <span className="text-muted-foreground">Sin comparación anterior</span>;
  if (anterior === 0) {
    if (actual === 0) return <span className="text-muted-foreground">Sin cambios frente al mes anterior</span>;
    return (
      <span className="flex items-center gap-1 text-destructive">
        <ArrowUpRight className="h-3.5 w-3.5" />
        {fmtPesos(actual)} más que el mes anterior (sin gasto)
      </span>
    );
  }
  const diferencia = actual - anterior;
  const porcentaje = Math.abs(diferencia / anterior) * 100;
  const subio = diferencia > 0;
  const Icon = subio ? ArrowUpRight : ArrowDownRight;
  return (
    <span className={`flex items-center gap-1 ${subio ? "text-destructive" : "text-success"}`}>
      <Icon className="h-3.5 w-3.5" />
      {porcentaje.toFixed(0)}% {subio ? "más" : "menos"} que el mes anterior
    </span>
  );
}

function AccesoAnalisis({ label, detalle, icon: Icon, path, navigate }) {
  // Sin aria-label (hallazgo real): pisaba el texto visible completo
  // ("Cuotas, Compromisos y vencimientos") por solo "Cuotas" -- el detalle
  // quedaba sighted-only. El botón ya tiene texto real, no hace falta.
  return (
    <button type="button" onClick={() => navigate(path)}
            className="group flex items-center gap-3 rounded-2xl border bg-card p-3 text-left transition-colors hover:bg-accent active:scale-[0.98]">
      <Icon className="h-5 w-5 shrink-0 text-muted-foreground transition-colors group-hover:text-primary" />
      <span className="min-w-0 flex-1">
        <span className="block text-sm font-semibold">{label}</span>
        <span className="block truncate text-xs text-muted-foreground">{detalle}</span>
      </span>
      <ArrowRight className="h-4 w-4 text-muted-foreground transition-transform group-hover:translate-x-0.5" />
    </button>
  );
}

function BotonReintentar({ onClick }) {
  if (!onClick) return null;
  return <Button type="button" size="sm" variant="outline" className="shrink-0" onClick={onClick}>Reintentar</Button>;
}

export function ResumenSemanalCard({ data, error, onReintentar }) {
  if (error) return (
    <Card><CardContent role="alert" className="flex items-center justify-between gap-3 py-5 text-sm text-muted-foreground">
      <span>No se pudo cargar el resumen de los últimos 7 días.</span>
      <BotonReintentar onClick={onReintentar} />
    </CardContent></Card>
  );
  if (!data) return null;
  if (!data.hay_datos) return (
    <Card>
      <CardContent className="space-y-1 py-5">
        <div className="font-semibold">Últimos 7 días</div>
        <div className="text-sm text-muted-foreground">Todavía no hay gastos cargados para comparar.</div>
      </CardContent>
    </Card>
  );
  const diferencia = Number(data.diferencia_monto || 0);
  const porcentaje = data.variacion_porcentual;
  return (
    <Card>
      <CardContent className="space-y-4 py-5">
        <div>
          <div className="text-sm font-medium text-muted-foreground">Gastado en los últimos 7 días</div>
          <div className="mt-1 text-2xl font-semibold tabular-nums">{fmtPesos(data.total_ultimos_7_dias)}</div>
          <div className={`mt-1 text-xs ${diferencia > 0 ? "text-destructive" : diferencia < 0 ? "text-success" : "text-muted-foreground"}`}>
            {porcentaje == null
              ? `${fmtPesos(Math.abs(diferencia))} vs. una semana anterior sin gastos`
              : `${Math.abs(porcentaje).toFixed(0)}% ${diferencia > 0 ? "más" : diferencia < 0 ? "menos" : "sin cambios"} · ${fmtPesos(Math.abs(diferencia))} ${diferencia >= 0 ? "más" : "menos"}`}
          </div>
        </div>
        {!!data.top_categorias?.length && (
          <div className="space-y-2 border-t pt-3">
            <div className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Top categorías</div>
            {data.top_categorias.map((item, indice) => (
              <div key={item.categoria} className="flex justify-between gap-3 text-sm">
                <span>{indice + 1}. {item.categoria}</span><span className="font-medium tabular-nums">{fmtPesos(item.monto)}</span>
              </div>
            ))}
          </div>
        )}
      </CardContent>
    </Card>
  );
}

export function ResumenSegment({ data, mesElegido, meses, setMesSel, tieneFamilia, proyectado, proyectadoError, onReintentarProyectado, resumenSemanal, resumenSemanalError, onReintentarSemanal, colapsadas, toggleColapsada, navigate }) {
  const [anual, setAnual] = useState(null);
  const [errorAnual, setErrorAnual] = useState(null);
  const cargarAnual = useCallback(() => {
    setErrorAnual(null);
    api.resumenAnual().then(setAnual).catch((e) => setErrorAnual(e.message));
  }, []);
  useEffect(() => { queueMicrotask(cargarAnual); }, [cargarAnual]);
  const kSel = data.kpis[mesElegido] || {};
  const indiceMes = data.meses.indexOf(mesElegido);
  const mesAnterior = indiceMes > 0 ? data.meses[indiceMes - 1] : null;
  const kAnterior = mesAnterior ? data.kpis[mesAnterior] || {} : null;

  // Cuentas sin la "receta" de RESUMEN de Martin configurada (hoy, cualquier
  // usuario que no sea él -- ver services/resumen_db.py::calcular_resumen)
  // reciben un resumen PARCIAL: saldo/total_mío/ingresos ni siquiera vienen
  // en la respuesta (no son $0 reales, son datos que todavía no se pueden
  // calcular). Mostrar la card completa igual haría ver "Gastaste $0,
  // Ingresaste $0" como si fuera la situación real -- se muestra en cambio
  // lo poco que SÍ es un hecho directo (bruto por tarjeta, sueldo, gastos
  // sueltos), sin inventar ni el resto ni un "Historial"/"Resumen anual"
  // que también saldría en $0 para cada mes.
  if (kSel.resumen_parcial) {
    const tarjetas = Object.entries(kSel.tarjetas_pagos || {});
    return (
      <>
        <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
          <div className="space-y-1">
            <h2 className="text-xl font-semibold">Resumen mensual</h2>
            <p className="text-sm text-muted-foreground">Cómo viene el mes y qué explica el resultado.</p>
          </div>
          <MesSelector meses={meses} value={mesElegido} onChange={setMesSel} />
        </div>
        <ResumenSemanalCard data={resumenSemanal} error={resumenSemanalError} onReintentar={onReintentarSemanal} />
        <Card>
          <CardContent className="space-y-3 py-6">
            <p className="text-sm text-muted-foreground">
              Todavía no armamos tu resumen mensual completo (saldo, ingresos y gastos totales) -- por ahora mostramos lo que ya sabemos con certeza de este mes.
            </p>
            {kSel.faltan_para_resumen?.length > 0 && (
              <p className="text-sm">
                Para completarlo falta cargar {kSel.faltan_para_resumen.join(" y ")} en Mis Pagos &gt; Carga manual.
              </p>
            )}
            {tarjetas.map(([tarjeta, monto]) => (
              <div key={tarjeta} className="flex items-center justify-between gap-2 rounded-xl bg-muted/50 p-3 text-sm">
                <span className="flex items-center gap-2 text-muted-foreground"><CreditCard className="h-4 w-4" />{tarjeta}</span>
                <span className="font-semibold">{fmtPesos(monto)}</span>
              </div>
            ))}
            {kSel.sueldo > 0 && (
              <div className="flex items-center justify-between gap-2 rounded-xl bg-muted/50 p-3 text-sm">
                <span className="flex items-center gap-2 text-muted-foreground"><Wallet className="h-4 w-4" />Sueldo</span>
                <span className="font-semibold">{fmtPesos(kSel.sueldo)}</span>
              </div>
            )}
            {kSel.gastos_manuales_bot > 0 && (
              <div className="flex items-center justify-between gap-2 rounded-xl bg-muted/50 p-3 text-sm">
                <span className="flex items-center gap-2 text-muted-foreground"><Wallet className="h-4 w-4" />Otros gastos cargados</span>
                <span className="font-semibold">{fmtPesos(kSel.gastos_manuales_bot)}</span>
              </div>
            )}
          </CardContent>
        </Card>
        <div>
          <div className="mb-2 px-1 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Profundizar</div>
          <div className="grid gap-2 sm:grid-cols-2">
            <AccesoAnalisis label="Cuotas" detalle="Compromisos y vencimientos" icon={CalendarClock} path="/cuotas" navigate={navigate} />
            <AccesoAnalisis label="Categorías" detalle="En qué estás gastando" icon={PieChart} path="/categorias" navigate={navigate} />
          </div>
        </div>
      </>
    );
  }
  const historial = historialSaldoPorMes(data);
  const saldo = Number(kSel.saldo || 0);
  const gasto = Number(kSel.total_mio || 0);
  const ingresos = Number(kSel.ingresos || 0);
  const estructural = Number(kSel.saldo_estructural || 0);
  const fmtAbsoluto = (n) => fmtPesos(Math.abs(Number(n || 0)));

  return (
    <>
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div className="space-y-1">
          <h2 className="text-xl font-semibold">Resumen mensual</h2>
          <p className="text-sm text-muted-foreground">Cómo viene el mes y qué explica el resultado.</p>
        </div>
        <MesSelector meses={meses} value={mesElegido} onChange={setMesSel} />
      </div>

      <Card className="overflow-hidden">
        <CardContent className="space-y-6 py-6">
          <div className="flex items-start justify-between gap-4">
            <div>
              <div className="text-sm font-medium text-muted-foreground">Saldo del mes</div>
              <div className={`mt-1 text-3xl font-semibold tracking-tight tabular-nums ${saldo < 0 ? "text-destructive" : "text-foreground"}`}>
                <AnimatedNumber value={Math.abs(saldo)} format={(n) => fmtPesos(n)} />
              </div>
              <div className="mt-1 text-xs text-muted-foreground">{saldo < 0 ? "Los egresos superan los ingresos" : "Disponible después de los egresos"}</div>
            </div>
            {/* Estado como pill discreto en vez de ícono grande en círculo de color
                -- mismo dato, sin el patrón "hero metric + acento circular" que
                lee como demo genérica (ver craft-floor de la skill impeccable). */}
            <span className={`inline-flex shrink-0 items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium ${saldo < 0 ? "bg-destructive/10 text-destructive" : "bg-success-bg text-success"}`}>
              {saldo < 0 ? <TrendingDown className="h-3.5 w-3.5" /> : <TrendingUp className="h-3.5 w-3.5" />}
              {saldo < 0 ? "Déficit" : "Superávit"}
            </span>
          </div>

          <div className="grid grid-cols-2 gap-4 border-t pt-5">
            <div>
              <div className="flex items-center gap-1.5 text-xs text-muted-foreground"><CreditCard className="h-3.5 w-3.5" />Gastaste</div>
              <div className="mt-1 text-lg font-semibold tabular-nums"><AnimatedNumber value={gasto} format={fmtPesos} /></div>
              <div className="mt-1 text-xs"><Variacion actual={gasto} anterior={kAnterior ? Number(kAnterior.total_mio || 0) : null} /></div>
            </div>
            <div>
              <div className="flex items-center gap-1.5 text-xs text-muted-foreground"><Wallet className="h-3.5 w-3.5" />Ingresaste</div>
              <div className="mt-1 text-lg font-semibold tabular-nums"><AnimatedNumber value={ingresos} format={fmtPesos} /></div>
              <div className="mt-1 text-xs text-muted-foreground">{mesAnterior ? `Comparado con ${mesAnterior}` : "Primer mes disponible"}</div>
            </div>
          </div>

          {/* Antes 3 <Card> anidadas dentro de esta misma card -- "card dentro
              de card" es el otro patrón genérico que craft-floor banea. Mismos
              3 datos, ahora como una fila más dividida por el mismo border-t. */}
          <div className="grid grid-cols-3 gap-x-3 gap-y-3 border-t pt-5 sm:gap-x-4">
            <div>
              <div className="flex items-center gap-1.5 text-xs text-muted-foreground"><Scale className="h-3.5 w-3.5 shrink-0" /><span className="truncate">Sin cuotas</span></div>
              <div className={`mt-1.5 text-base font-bold tabular-nums ${estructural < 0 ? "text-destructive" : ""}`}>
                {fmtAbsoluto(estructural)}
              </div>
              {/* Visible, no solo sr-only (síntesis de auditorías 3-nov-26): sin
                  signo, el color era la única pista de a favor/en contra. */}
              <div className="text-xs text-muted-foreground">{estructural < 0 ? "En contra" : "A favor"}</div>
            </div>
            <div>
              <div className="text-xs text-muted-foreground">Gasto/ingr.</div>
              <div className="mt-1.5 text-base font-bold tabular-nums">{ingresos > 0 ? `${Math.round((gasto / ingresos) * 100)}%` : "—"}</div>
            </div>
            <div>
              <div className="text-xs text-muted-foreground">Ahorro</div>
              <div className={`mt-1.5 text-base font-bold tabular-nums ${ingresos > 0 && ingresos - gasto < 0 ? "text-destructive" : ""}`}>
                {ingresos > 0 ? `${Math.round(((ingresos - gasto) / ingresos) * 100)}%` : "—"}
              </div>
            </div>
          </div>
        </CardContent>
      </Card>

      <ResumenSemanalCard data={resumenSemanal} error={resumenSemanalError} onReintentar={onReintentarSemanal} />

      {proyectado?.disponible ? (
        <CollapsibleCard id="proyectado" colapsadas={colapsadas} onToggle={toggleColapsada} title={<><Sparkles className="h-4 w-4" /> Próximos resúmenes</>} defaultCollapsed>
          <div className="pb-2 text-xs text-muted-foreground">Mails ya detectados + cuotas conocidas, antes de que llegue el resumen oficial.</div>
          {/* Agrupado por mes primero (2-sep-26, pedido de Martin: "así sé
              cuánto voy a gastar mes a mes") -- el total del mes es lo
              prominente, el desglose por tarjeta (con su etiqueta real,
              ya no Visa/Mastercard fijo) queda abajo como detalle. */}
          <div className="divide-y divide-border/60">
            {proyectado.meses.map((m) => (
              <div key={m.mes} className="py-2">
                <div className="flex justify-between gap-3 text-sm">
                  <span className="font-medium">{m.mes}</span>
                  <span className="shrink-0 font-semibold">{fmtPesos(m.total)}</span>
                </div>
                {m.tarjetas.map((t) => {
                  const detalle = [t.consumos ? `consumos ${fmtPesos(t.consumos)}` : null, t.cuotas ? `cuotas ${fmtPesos(t.cuotas)}` : null].filter(Boolean).join(" + ");
                  return (
                    <div key={t.etiqueta} className="flex justify-between gap-3 pl-3 text-xs text-muted-foreground">
                      <span className="truncate">{t.etiqueta}{detalle && ` · ${detalle}`}</span>
                      <span className="shrink-0">{fmtPesos(t.total)}</span>
                    </div>
                  );
                })}
              </div>
            ))}
          </div>
        </CollapsibleCard>
      ) : proyectadoError ? (
        // Distingue una falla real del endpoint (mostrable, ver code review)
        // de la ausencia legítima de datos (Dani sin MAILS_BNA, disponible=false
        // sin error) -- antes las dos pisaban proyectado=null y la card
        // desaparecía igual en ambos casos.
        <div role="alert" className="flex items-center justify-between gap-3 text-xs text-muted-foreground">
          <span>No se pudo cargar la vista previa de próximos resúmenes.</span>
          <BotonReintentar onClick={onReintentarProyectado} />
        </div>
      ) : null}

      <div>
        <div className="mb-2 px-1 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Profundizar</div>
        {/* Sin Pagos acá (ago-26): tiene su propio lugar en la tab bar
            principal, ahora -- repetirlo acá también sería la misma
            pantalla accesible por dos caminos a la vez, sin necesidad. */}
        <div className="grid gap-2 sm:grid-cols-2">
          <AccesoAnalisis label="Cuotas" detalle="Compromisos y vencimientos" icon={CalendarClock} path="/cuotas" navigate={navigate} />
          <AccesoAnalisis label="Categorías" detalle="En qué estás gastando" icon={PieChart} path="/categorias" navigate={navigate} />
          <AccesoAnalisis label="Proyección" detalle="Cómo siguen los próximos meses" icon={TrendingUp} path="/proyeccion" navigate={navigate} />
        </div>
      </div>

      <CollapsibleCard id="resumen" colapsadas={colapsadas} onToggle={toggleColapsada}
                       title="Historial mensual" description="Comparación completa, más reciente primero" defaultCollapsed>
        {historial.length > 1 && (
          <ChartContainer config={{ saldo: { label: "Saldo" } }} className="mb-4 aspect-[2/1] w-full">
            <LineChart data={historial} margin={{ left: 4, right: 8, top: 8, bottom: 0 }}>
              <CartesianGrid vertical={false} strokeDasharray="3 3" />
              <XAxis dataKey="mes" tickLine={false} axisLine={false} tickMargin={8} />
              <ReferenceLine y={0} stroke="var(--border)" />
              <ChartTooltip
                content={
                  <ChartTooltipContent
                    formatter={(value) => (
                      <div className="flex w-full items-center justify-between gap-3">
                        <span className="text-muted-foreground">Saldo</span>
                        <span className="font-mono font-medium text-foreground tabular-nums">{fmtPesos(value)}</span>
                      </div>
                    )}
                  />
                }
              />
              <Line type="monotone" dataKey="saldo" stroke="var(--primary)" strokeWidth={2} dot={false} />
            </LineChart>
          </ChartContainer>
        )}
        {/* tabIndex+region (auditoría a11y 19-28 nov-26): una tabla con
            scroll horizontal tiene que poder enfocarse para scrollear con
            el teclado. */}
        <div ref={fadeScrollRef} className="overflow-x-auto fade-scroll-x rounded-md outline-none focus-visible:ring-3 focus-visible:ring-ring/50" tabIndex={0} role="region" aria-label="Tabla del historial mensual">
          <table className="w-full text-sm">
            <thead><tr className="border-b text-left text-muted-foreground">
              <th className="py-2 pr-4 font-medium">Mes</th><th className="py-2 pr-4 font-medium">Ingresos</th>
              <th className="py-2 pr-4 font-medium">Total mío</th><th className="py-2 pr-4 font-medium">Saldo</th>
              {tieneFamilia && <th className="py-2 pr-4 font-medium">Familia</th>}<th className="py-2 pr-4 font-medium">Sin cuotas</th>
            </tr></thead>
            <tbody>{meses.map((mes) => {
              const k = data.kpis[mes] || {};
              return <tr key={mes} className="border-b transition-colors last:border-0 hover:bg-muted/50">
                <td className="py-2 pr-4 font-semibold">{mes}</td><td className="py-2 pr-4">{fmtPesos(k.ingresos)}</td>
                <td className="py-2 pr-4">{fmtPesos(k.total_mio)}</td><td className={`py-2 pr-4 font-medium ${k.saldo < 0 ? "text-destructive" : ""}`}>{fmtPesos(k.saldo)}</td>
                {tieneFamilia && <td className="py-2 pr-4">{fmtPesos(k.total_familia)}</td>}<td className="py-2 pr-4">{fmtPesos(k.saldo_estructural)}</td>
              </tr>;
            })}</tbody>
          </table>
        </div>
      </CollapsibleCard>

      <CollapsibleCard id="resumen-anual" colapsadas={colapsadas} onToggle={toggleColapsada}
                       title="Resumen anual" description={anual ? `Nominal, pesos de ${anual.mes_base} y USD blue` : "Nominal, inflación y dólar"} defaultCollapsed>
        {errorAnual && (
          <div role="alert" className="flex items-center justify-between gap-3 text-sm text-destructive">
            <span>{errorAnual}</span>
            <BotonReintentar onClick={cargarAnual} />
          </div>
        )}
        {!anual && !errorAnual && <div className="text-sm text-muted-foreground">Cargando…</div>}
        {anual && <div ref={fadeScrollRef} className="overflow-x-auto fade-scroll-x rounded-md outline-none focus-visible:ring-3 focus-visible:ring-ring/50" tabIndex={0} role="region" aria-label="Tabla del resumen anual"><table className="w-full text-sm">
          <thead><tr className="border-b text-left text-muted-foreground"><th className="py-2 pr-3">Año</th><th className="py-2 pr-3">Métrica</th><th className="py-2 pr-3">Nominal</th><th className="py-2 pr-3">Constante</th><th className="py-2">USD</th></tr></thead>
          <tbody>{anual.anios.flatMap((a) => [["Ingresos", a.ingresos], ["Saldo", a.saldo]].map(([label, v]) =>
            <tr key={`${a.anio}-${label}`} className="border-b last:border-0"><td className="py-2 pr-3 font-semibold">{a.anio}</td><td className="py-2 pr-3">{label}</td><td className="py-2 pr-3">{fmtPesos(v.nominal)}</td><td className="py-2 pr-3">{v.constantes == null ? "Sin datos" : fmtPesos(v.constantes)}</td><td className="py-2">{v.usd == null ? "Sin datos" : `USD ${Math.round(v.usd).toLocaleString("es-AR")}`}</td></tr>
          ))}</tbody>
        </table></div>}
      </CollapsibleCard>
    </>
  );
}
