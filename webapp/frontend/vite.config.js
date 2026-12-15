import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import path from 'path'
import { fileURLToPath } from 'url'

// __dirname no existe en ESM -- este archivo se ejecuta como módulo (package.json
// no tiene "type": "commonjs"), así que hay que derivarlo de import.meta.url.
const __dirname = path.dirname(fileURLToPath(import.meta.url))

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
    // Sin esto, el pre-bundling de Vite (esbuild) a veces empaqueta una
    // copia propia de react/react-dom adentro de react-router-dom en vez de
    // compartir la del resto de la app -- "Invalid hook call" / "Cannot
    // read properties of null (reading 'useRef')" en <BrowserRouter> apenas
    // se agregó la librería (jul-29), aunque `npm ls` mostraba una sola
    // versión deduped. Forzar dedupe resuelve el pre-bundling, no el
    // instalado (que ya estaba bien).
    dedupe: ["react", "react-dom"],
  },
  optimizeDeps: {
    include: ["react-router-dom"],
  },
  test: {
    environment: 'jsdom',
    // jsdom solo expone window.localStorage con un origin http(s) real --
    // sin esto (default about:blank) App.jsx explota al leer el tema guardado.
    environmentOptions: { jsdom: { url: 'http://localhost:3000' } },
    setupFiles: './src/test/setup.js',
    globals: true,
  },
})
