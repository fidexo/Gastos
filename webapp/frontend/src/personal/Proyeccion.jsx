import { useCallback, useEffect, useState } from "react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { fmtPesos } from "@/common/format";
import { CollapsibleCard } from "./DashboardShared";
import { Skeleton } from "@/components/ui/skeleton";
import { fadeScrollRef } from "@/common/useFadeScrollX";

// ─────────────────────────────────────────────────────────────────────────────
// PROYECCIÓN
// ─────────────────────────────────────────────────────────────────────────────

// Vista rápida del saldo (ago-11): antes solo estaba la tabla, sin forma de
// ver de un vistazo si el saldo mejora o empeora mes a mes. Se probaron 3
// mockups (saldo solo / franja ingresos-egresos + saldo / filas tipo bullet
// chart) -- Martin eligió esta: nada de ejes ni escalas que explicar, la
// barra es el egreso del mes y la marca vertical es el ingreso -- si la
// marca queda a la derecha del final de la barra, sobró plata ese mes.
// Mismo criterio de color que el resto de la app (Pagos.jsx, DashboardCategorias.jsx):
// --success = bien, --destructive = mal (tokens de index.css).
function ProyeccionBullets({ meses, datos }) {
  const max = Math.max(1, ...meses.flatMap((m) => [datos[m]?.ingresos || 0, datos[m]?.total_egresos || 0])) * 1.05;
  return (
    <div className="space-y-4">
      <div className="flex gap-4 text-xs text-muted-foreground">
        <span className="flex items-center gap-1.5"><i className="inline-block w-2 h-2 rounded-sm bg-foreground/25" />Barra = egresos</span>
        <span className="flex items-center gap-1.5"><i className="inline-block w-[3px] h-2.5 rounded-sm bg-primary" />Marca = ingresos</span>
      </div>
      <div className="space-y-2.5">
        {meses.map((mes) => {
          const d = datos[mes] || {};
          const positivo = (d.saldo || 0) >= 0;
          return (
            <div key={mes} className="grid grid-cols-[52px_1fr_84px] items-center gap-2.5 text-sm"
                 aria-label={`${mes}: egresos ${fmtPesos(d.total_egresos || 0)}, ingresos ${fmtPesos(d.ingresos || 0)}`}>
              <span className="text-muted-foreground font-medium truncate">{mes}</span>
              <div className="relative h-4 rounded-md bg-muted">
                <div className="absolute inset-y-0 left-0 rounded-md bg-foreground/25" style={{ width: `${((d.total_egresos || 0) / max) * 100}%` }} />
                <div className="absolute -top-1 w-[3px] h-6 rounded-full bg-primary" style={{ left: `${((d.ingresos || 0) / max) * 100}%` }} />
              </div>
              <span className={`text-right font-semibold ${positivo ? "text-success" : "text-destructive"}`}>
                {fmtPesos(d.saldo)}
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

export default function ProyeccionTab({ colapsadas, toggleColapsada, irAPagos }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(true);

  const cargar = useCallback(() => {
    setLoading(true);
    setError(null);
    api.proyeccion()
      .then(setData)
      .catch((e) => setError({ mensaje: e.message, status: e.status }))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    // queueMicrotask: cargar() dispara setLoading(true)/setError(null) de
    // forma sincrónica -- ok en el onClick de "Reintentar" (evento real),
    // pero no directo en el cuerpo del efecto de montaje.
    queueMicrotask(cargar);
  }, [cargar]);

  if (loading) return (
    <Card>
      <CardHeader>
        <Skeleton className="h-5 w-40" />
        <Skeleton className="h-4 w-56" />
      </CardHeader>
      <CardContent className="space-y-2.5">
        {Array.from({ length: 4 }).map((_, i) => (
          <div key={i} className="grid grid-cols-[52px_1fr_84px] items-center gap-2.5">
            <Skeleton className="h-4 w-10" />
            <Skeleton className="h-4 w-full rounded-md" />
            <Skeleton className="h-4 w-16 ml-auto" />
          </div>
        ))}
      </CardContent>
    </Card>
  );
  if (error && [404, 409].includes(error.status)) return (
    <Card>
      <CardContent className="py-8 space-y-3">
        <p role="status" className="text-sm text-muted-foreground">{error.mensaje}</p>
        {error.status === 409 && irAPagos && (
          <Button variant="outline" onClick={irAPagos}>Ir a Mis Pagos</Button>
        )}
      </CardContent>
    </Card>
  );
  if (error) return (
    <div className="py-10 text-center space-y-3">
      <div role="alert" className="text-sm text-destructive">Error: {error.mensaje}</div>
      <Button variant="outline" onClick={cargar} disabled={loading}>Reintentar</Button>
    </div>
  );
  if (!data) return null;

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle>Saldo proyectado</CardTitle>
          <CardDescription>¿Sobra o falta plata cada mes?</CardDescription>
        </CardHeader>
        <CardContent>
          <ProyeccionBullets meses={data.meses} datos={data.datos} />
        </CardContent>
      </Card>

      <CollapsibleCard
        id="proyeccion-tabla" colapsadas={colapsadas} onToggle={toggleColapsada}
        title="Proyección" description="Ingresos, egresos y saldo proyectados, mes a mes"
        summary={`Hasta ${data.meses[data.meses.length - 1]} · ${fmtPesos(data.datos[data.meses[data.meses.length - 1]]?.saldo)}`}
      >
          <div ref={fadeScrollRef} className="overflow-x-auto fade-scroll-x rounded-md outline-none focus-visible:ring-3 focus-visible:ring-ring/50" tabIndex={0} role="region" aria-label="Tabla de proyección mes a mes">
            <table className="w-full text-sm">
              <thead>
                <tr className="text-left text-muted-foreground border-b">
                  <th className="py-2 pr-4 font-medium">Mes</th>
                  <th className="py-2 pr-4 font-medium">Ingresos</th>
                  <th className="py-2 pr-4 font-medium">Fijos</th>
                  <th className="py-2 pr-4 font-medium">Variable</th>
                  <th className="py-2 pr-4 font-medium">Cuotas</th>
                  <th className="py-2 pr-4 font-medium">Total egresos</th>
                  <th className="py-2 pr-4 font-medium">Saldo</th>
                </tr>
              </thead>
              <tbody>
                {data.meses.map((mes) => {
                  const d = data.datos[mes] || {};
                  return (
                    <tr key={mes} className="border-b last:border-0 hover:bg-muted/50 transition-colors">
                      <td className="py-2 pr-4 font-semibold">{mes}</td>
                      <td className="py-2 pr-4">{fmtPesos(d.ingresos)}</td>
                      <td className="py-2 pr-4">{fmtPesos(d.fijos)}</td>
                      <td className="py-2 pr-4">{fmtPesos(d.variable)}</td>
                      <td className="py-2 pr-4">{fmtPesos(d.cuotas)}</td>
                      <td className="py-2 pr-4">{fmtPesos(d.total_egresos)}</td>
                      <td className={`py-2 pr-4 font-medium ${d.saldo < 0 ? "text-destructive" : ""}`}>{fmtPesos(d.saldo)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
      </CollapsibleCard>

    </div>
  );
}
