import { useState } from "react";
import { Activity, CalendarClock, CreditCard } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { fmtPesos } from "@/common/format";
import { CollapsibleCard, MesSelector } from "./DashboardShared";
import { AnimatedNumber } from "@/components/ui/animated-number";

const MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sept", "oct", "nov", "dic"];
const MESES_HORIZONTE = 6;
const MAX_LIBERACIONES_VISIBLES = 3;
const MAX_CUOTAS_ACTIVAS_VISIBLES = 4;
const MAX_NOMBRES_POR_GRUPO = 2;

function etiquetaMes(numero) {
  const anio = Math.floor(numero / 12);
  const mes = numero % 12;
  return `${MESES[mes]}-${String(anio).slice(-2)}`;
}

// YYYY-MM-DD en la fecha LOCAL, no UTC -- `new Date().toISOString()` corre
// en UTC, y en Argentina (UTC-3) eso adelanta el día durante buena parte de
// la noche (ver code review, ago-12: el filtro de "próximos vencimientos"
// usaba toISOString() mientras textoFechaVencimiento ya calculaba "hoy" en
// local, así que un vencimiento de HOY podía desaparecer de la lista entre
// las 21:00 y la medianoche).
function fechaLocalIso(fecha = new Date()) {
  const y = fecha.getFullYear();
  const m = String(fecha.getMonth() + 1).padStart(2, "0");
  const d = String(fecha.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

function textoFechaVencimiento(fechaISO) {
  const hoy = new Date();
  hoy.setHours(0, 0, 0, 0);
  const [y, m, d] = fechaISO.split("-").map(Number);
  const fecha = new Date(y, m - 1, d);
  const dias = Math.round((fecha - hoy) / 86400000);
  const ddmm = `${String(d).padStart(2, "0")}/${String(m).padStart(2, "0")}`;
  if (dias === 0) return `hoy (${ddmm})`;
  if (dias === 1) return `mañana (${ddmm})`;
  if (dias > 1 && dias <= 7) return `en ${dias} días (${ddmm})`;
  return ddmm;
}

// Total comprometido en UN mes (mesnum) -- misma regla de siempre: la
// cuota está activa si ini <= numero <= fin, ambos inclusive.
function totalActivoEnMes(cuotas, numero) {
  return cuotas.filter((c) => c.ini <= numero && numero <= c.fin).reduce((s, c) => s + c.m, 0);
}

// Horizonte de `cantidad` meses desde mn -- cada mes lleva su diferencia
// contra el INMEDIATO anterior del horizonte (null en el primero, que es
// la base). No asume que siempre baja: cuotas nuevas pueden subirlo.
function construirHorizonte(cuotas, mn, cantidad) {
  const meses = Array.from({ length: cantidad }, (_, i) => {
    const numero = mn + i;
    return { numero, mes: etiquetaMes(numero), total: totalActivoEnMes(cuotas, numero) };
  });
  return meses.map((item, i) => ({ ...item, diferencia: i === 0 ? null : item.total - meses[i - 1].total }));
}

// Agrupa cuotas que terminan en el mismo mes (`fin`) -- el monto se libera
// DESPUÉS de ese mes, la cuota sigue activa durante él. Dentro de cada
// grupo, orden por monto descendente para mostrar primero lo más relevante
// entre los `MAX_NOMBRES_POR_GRUPO` nombres visibles.
function construirLiberaciones(cuotas, mn) {
  const finesOrdenados = [...new Set(cuotas.filter((c) => c.fin >= mn).map((c) => c.fin))].sort((a, b) => a - b);
  return finesOrdenados.map((fin) => {
    const delGrupo = [...cuotas.filter((c) => c.fin === fin)].sort((a, b) => b.m - a.m);
    return {
      fin,
      total: delGrupo.reduce((s, c) => s + c.m, 0),
      cantidad: delGrupo.length,
      nombres: delGrupo.slice(0, MAX_NOMBRES_POR_GRUPO).map((c) => c.n),
      restantes: Math.max(0, delGrupo.length - MAX_NOMBRES_POR_GRUPO),
    };
  });
}

// Qué cuotas explican el cambio de mn a mn+1 -- "terminan" están activas
// en mn pero no en mn+1; "empiezan" es lo opuesto. Es secundario (no
// reemplaza totalSiguiente - totalActual, que ya contempla ambos a la vez).
function clasificarCambioSiguiente(cuotas, mn) {
  const activaEn = (c, numero) => c.ini <= numero && numero <= c.fin;
  return {
    terminan: cuotas.filter((c) => activaEn(c, mn) && !activaEn(c, mn + 1)),
    empiezan: cuotas.filter((c) => !activaEn(c, mn) && activaEn(c, mn + 1)),
  };
}

function textoCambioCuotas(terminan, empiezan) {
  if (!terminan.length && !empiezan.length) return null;
  if (terminan.length === 1 && !empiezan.length) return `Termina ${terminan[0].n}`;
  if (empiezan.length === 1 && !terminan.length) return `Empieza ${empiezan[0].n}`;
  const partes = [];
  if (terminan.length) partes.push(`Terminan ${terminan.length} ${terminan.length === 1 ? "cuota" : "cuotas"}`);
  if (empiezan.length) partes.push(`empiezan ${empiezan.length} ${empiezan.length === 1 ? "cuota" : "cuotas"}`);
  return partes.join(" · ");
}

// Copy de la lectura inmediata del mes siguiente -- nunca "ahorro": una
// cuota que termina deja de existir, no genera un ingreso.
function textoVariacionSiguiente(totalActual, totalSiguiente) {
  if (totalActual === 0 && totalSiguiente === 0) return { texto: "Sin compromisos pendientes", tono: "muted" };
  const diferencia = totalSiguiente - totalActual;
  if (diferencia < 0) return { texto: `El mes que viene liberás ${fmtPesos(Math.abs(diferencia))}`, tono: "success" };
  if (diferencia > 0) return { texto: `El mes que viene se suman ${fmtPesos(diferencia)}`, tono: "destructive" };
  return { texto: "El mes que viene se mantiene igual", tono: "muted" };
}

function mesesRestantes(c, mn) {
  return c.fin - mn + 1;
}

// Detalle activo: finalización ascendente primero, monto descendente
// dentro del mismo mes de fin.
function ordenarCuotasActivas(cuotas) {
  return [...cuotas].sort((a, b) => a.fin - b.fin || b.m - a.m);
}

export function CuotasSegment({ data, mesElegido, meses, setMesSel, colapsadas, toggleColapsada, verTotalGeneralCuotas, setVerTotalGeneralCuotas }) {
  const [verTodasCuotasActivas, setVerTodasCuotasActivas] = useState(false);
  const mn = data.mesnum[mesElegido];
  const cuotasActivas = ordenarCuotasActivas(data.cuotas.filter((c) => c.ini <= mn && mn <= c.fin));
  const totalCuotas = cuotasActivas.reduce((acc, c) => acc + c.m, 0);
  const totalSiguiente = totalActivoEnMes(data.cuotas, mn + 1);
  const totalGeneralCuotas = data.cuotas.reduce((acc, c) => {
    const inicio = Math.max(c.ini, mn);
    if (inicio > c.fin) return acc;
    return acc + c.m * (c.fin - inicio + 1);
  }, 0);
  const variacionSiguiente = textoVariacionSiguiente(totalCuotas, totalSiguiente);
  const { terminan, empiezan } = clasificarCambioSiguiente(data.cuotas, mn);
  const textoCambio = textoCambioCuotas(terminan, empiezan);
  const colorTono = { success: "text-success", destructive: "text-destructive", muted: "text-muted-foreground" };

  const horizonte = construirHorizonte(data.cuotas, mn, MESES_HORIZONTE);
  const horizonteVacio = horizonte.every((item) => item.total === 0);
  const maxHorizonte = Math.max(...horizonte.map((m) => m.total), 1);

  const liberaciones = construirLiberaciones(data.cuotas, mn);
  const liberacionesPrincipales = liberaciones.slice(0, MAX_LIBERACIONES_VISIBLES);
  const liberacionesResto = liberaciones.slice(MAX_LIBERACIONES_VISIBLES);

  const hoyIso = fechaLocalIso();
  const proximosVencs = [...data.vencs]
    .filter((v) => v.fecha && v.fecha >= hoyIso)
    .sort((a, b) => a.fecha.localeCompare(b.fecha))
    .slice(0, 6);

  return (
    <div className="space-y-4">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <h2 className="text-xl font-semibold">Compromisos en cuotas</h2>
          <p className="text-sm text-muted-foreground">Cuánto pesan ahora y cuándo empezás a liberar plata.</p>
        </div>
        {/* "A partir de:", no "Desde:" (hallazgo real): en Categorías
            "Desde/Hasta" es un rango de dos puntas real -- acá es un ancla
            abierta única ("total pendiente desde este mes en adelante").
            Mismo texto, mismo grupo de nav, contrato distinto. */}
        <MesSelector meses={meses} value={mesElegido} onChange={setMesSel} label="A partir de:" />
      </div>

      <Card className="overflow-hidden border-primary/20">
        <CardContent className="grid gap-5 p-5 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-center">
          <div>
            <div className="eyebrow mb-2">Compromiso de {mesElegido}</div>
            <div className="text-3xl font-semibold tracking-tight"><AnimatedNumber value={totalCuotas} format={fmtPesos} /></div>
            <p className="mt-1 text-sm text-muted-foreground">
              {cuotasActivas.length ? `${cuotasActivas.length} ${cuotasActivas.length === 1 ? "cuota activa" : "cuotas activas"} este mes` : "No tenés cuotas activas este mes"}
            </p>
            <p className={`mt-1.5 text-sm font-medium ${colorTono[variacionSiguiente.tono]}`}>{variacionSiguiente.texto}</p>
            {textoCambio && <p className="mt-0.5 text-xs text-muted-foreground">{textoCambio}</p>}
          </div>
          <div className="rounded-xl bg-muted/55 p-4 sm:min-w-52">
            <div className="text-xs text-muted-foreground">Total de cuotas pendientes desde {mesElegido}</div>
            <div role="status" aria-live="polite" className="mt-1 text-lg font-semibold">{verTotalGeneralCuotas ? fmtPesos(totalGeneralCuotas) : "••••••"}</div>
            {verTotalGeneralCuotas && <p className="mt-0.5 text-xs text-muted-foreground">Suma de todas las mensualidades que quedan.</p>}
            <Button type="button" variant="link" size="xs" className="mt-1 h-auto min-h-11 px-0 py-2 -my-2" onClick={() => setVerTotalGeneralCuotas((v) => !v)}>
              {verTotalGeneralCuotas ? "Ocultar total general" : "Ver total general de cuotas"}
            </Button>
          </div>
        </CardContent>
      </Card>

      <CollapsibleCard
        id="cuotas" colapsadas={colapsadas} onToggle={toggleColapsada}
        title={<><CreditCard className="h-4 w-4" /> Cuotas activas · detalle</>}
        summary={cuotasActivas.length > 0 ? fmtPesos(totalCuotas) : null}
      >
        {cuotasActivas.length === 0 ? (
          <div className="text-sm text-muted-foreground">Sin cuotas activas este mes.</div>
        ) : (
          <div className="divide-y divide-border/60">
            {/* Tope + expandir (hallazgo real): era la única lista de esta
                pantalla sin el mismo tope que el resto (liberaciones,
                vencimientos) -- sin límite, alguien con muchas cuotas activas
                a la vez veía una lista sin cortar. */}
            {(verTodasCuotasActivas ? cuotasActivas : cuotasActivas.slice(0, MAX_CUOTAS_ACTIVAS_VISIBLES)).map((c, i) => {
              const restantes = mesesRestantes(c, mn);
              return (
                <div key={`${c.n}-${c.t}-${i}`} className="flex items-center justify-between gap-3 py-2.5">
                  <div className="min-w-0">
                    <div className="whitespace-normal break-words text-sm font-medium">{c.n}</div>
                    <div className="text-xs text-muted-foreground">{c.t} · termina {etiquetaMes(c.fin)} · {restantes === 1 ? "Último mes" : `Quedan ${restantes} meses`}</div>
                  </div>
                  <span className="shrink-0 text-sm font-semibold">{fmtPesos(c.m)}</span>
                </div>
              );
            })}
            {cuotasActivas.length > MAX_CUOTAS_ACTIVAS_VISIBLES && (
              <Button type="button" variant="link" size="xs" className="mt-1 h-auto min-h-11 px-0 py-2 -my-2" onClick={() => setVerTodasCuotasActivas((v) => !v)}>
                {verTodasCuotasActivas ? "Ver menos" : `Ver las ${cuotasActivas.length - MAX_CUOTAS_ACTIVAS_VISIBLES} restantes`}
              </Button>
            )}
          </div>
        )}
      </CollapsibleCard>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-base"><Activity className="h-4 w-4" />Compromiso por mes</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          {horizonteVacio ? (
            <div className="text-sm text-muted-foreground">Sin compromisos en los próximos meses.</div>
          ) : (
            horizonte.map((item, i) => (
              <div key={item.numero} className="grid grid-cols-[4.5rem_minmax(0,1fr)_auto] items-center gap-3 text-sm">
                <span className={i === 0 ? "font-semibold" : "text-muted-foreground"}>
                  {i === 0 ? <>Este mes<div className="text-[10px] font-normal">{item.mes}</div></> : item.mes}
                </span>
                <div className="h-2 overflow-hidden rounded-full bg-muted">
                  <div className="h-full rounded-full bg-primary transition-[width]" style={{ width: `${(item.total / maxHorizonte) * 100}%` }} />
                </div>
                <div className="min-w-20 text-right">
                  {item.total > 0 ? (
                    <div className="font-medium">{fmtPesos(item.total)}</div>
                  ) : (
                    <div className="font-medium text-success">Sin compromiso</div>
                  )}
                  {i > 0 && item.diferencia !== 0 && (
                    <div className={`text-xs ${item.diferencia > 0 ? "text-destructive" : "text-success"}`}>
                      {item.diferencia > 0 ? "+" : "−"}{fmtPesos(Math.abs(item.diferencia))}
                    </div>
                  )}
                </div>
              </div>
            ))
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-base"><CalendarClock className="h-4 w-4" />Próximas liberaciones</CardTitle>
        </CardHeader>
        <CardContent>
          {liberaciones.length === 0 ? (
            <div className="text-sm text-muted-foreground">No hay cuotas pendientes desde este mes.</div>
          ) : (
            <div className="divide-y divide-border/60">
              {liberacionesPrincipales.map((grupo) => (
                <div key={grupo.fin} className="flex items-center justify-between gap-3 py-3 first:pt-0 last:pb-0">
                  <div className="min-w-0">
                    <div className="text-sm font-medium">Después de {etiquetaMes(grupo.fin)}</div>
                    <div className="whitespace-normal break-words text-xs text-muted-foreground">
                      Terminan {grupo.nombres.join(", ")}{grupo.restantes > 0 ? ` y ${grupo.restantes} más` : ""}
                    </div>
                  </div>
                  <div className="shrink-0 text-right">
                    <div className="font-semibold text-success">Liberás {fmtPesos(grupo.total)}</div>
                    <div className="text-xs text-muted-foreground">por mes</div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>

      {liberacionesResto.length > 0 && (
        <CollapsibleCard id="cuotas-liberaciones-resto" colapsadas={colapsadas} onToggle={toggleColapsada}
                         title="Liberaciones posteriores" summary={`${liberacionesResto.length}`} defaultCollapsed>
          <div className="divide-y divide-border/60">
            {liberacionesResto.map((grupo) => (
              <div key={grupo.fin} className="flex items-center justify-between gap-3 py-2.5 text-sm">
                <div className="min-w-0">
                  <div className="font-medium">Después de {etiquetaMes(grupo.fin)}</div>
                  <div className="whitespace-normal break-words text-xs text-muted-foreground">
                    Terminan {grupo.nombres.join(", ")}{grupo.restantes > 0 ? ` y ${grupo.restantes} más` : ""}
                  </div>
                </div>
                <span className="shrink-0 font-semibold text-success">{fmtPesos(grupo.total)}</span>
              </div>
            ))}
          </div>
        </CollapsibleCard>
      )}

      <CollapsibleCard id="vencimientos" colapsadas={colapsadas} onToggle={toggleColapsada} title={<><CalendarClock className="h-4 w-4" /> Próximos vencimientos</>} summary={proximosVencs.length > 0 ? textoFechaVencimiento(proximosVencs[0].fecha) : null} defaultCollapsed>
        {proximosVencs.length === 0 ? <div className="text-sm text-muted-foreground">Sin vencimientos próximos cargados.</div> : <div className="divide-y divide-border/60">{proximosVencs.map((v, i) => <div key={`${v.tarjeta}-${v.fecha}-${i}`} className="flex items-center justify-between gap-3 py-2.5 text-sm"><span className="min-w-0 whitespace-normal break-words"><span className="font-medium">{v.tarjeta}</span>{v.desc && <span className="text-xs text-muted-foreground"> · {v.desc}</span>}<span className="text-xs text-muted-foreground"> · {textoFechaVencimiento(v.fecha)}</span></span><span className="shrink-0 font-medium">{fmtPesos(v.monto)}</span></div>)}</div>}
      </CollapsibleCard>
    </div>
  );
}
