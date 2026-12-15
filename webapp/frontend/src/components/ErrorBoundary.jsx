import { Component } from "react";
import { Button } from "@/components/ui/button";

// Red de seguridad: sin esto, un error de render sin manejar (ej. el bug real
// de compartido_con=null en GASTOS TC que rompía Movimientos > Tarjeta)
// desmonta TODA la app y deja solo el fondo de la página -- pantalla en
// negro si dark mode está activo, en blanco si no, sin ningún mensaje.
export class ErrorBoundary extends Component {
  constructor(props) {
    super(props);
    this.state = { error: null };
  }

  static getDerivedStateFromError(error) {
    return { error };
  }

  componentDidCatch(error, info) {
    console.error("Error no manejado en la UI:", error, info);
  }

  render() {
    if (this.state.error) {
      return (
        <div className="min-h-screen flex items-center justify-center bg-background text-foreground p-4 text-center">
          <div className="max-w-sm space-y-3">
            <p className="text-sm text-muted-foreground">Algo se rompió al mostrar esta pantalla.</p>
            <Button onClick={() => window.location.reload()}>Recargar</Button>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}
