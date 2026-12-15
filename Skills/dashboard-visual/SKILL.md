---
name: dashboard-visual
description: RETIRADA (20-oct-26). Documentaba /dashboard del bot (HTML Chart.js por Telegram) y services/dashboard.py -- ambos se borraron junto con la reducción del bot a único avisador de consumos. Usar solo si alguien pregunta por qué /dashboard ya no existe o busca ese HTML histórico; para dashboards vigentes ver webapp/frontend (Resumen/Categorías/Cuotas, stores Postgres directo) o la skill fincheck-arquitectura.
---

# /dashboard — RETIRADA (20-oct-26)

**`handlers/dashboard.py::comando_dashboard` y `services/dashboard.py::DashboardService` se borraron enteros** como parte de la reducción del bot de Telegram a único avisador de consumos (pedido explícito de Martin: "basta de /deuda, /pagos, etc etc etc, solo me avisa cuando ingresa un consumo"). El comando `/dashboard` (HTML con Chart.js, todos los meses de un vistazo, enviado como documento por Telegram) ya no existe en ningún lugar del código -- no hay reemplazo directo.

Las pantallas de Resumen/Categorías/Cuotas de la **webapp** (`webapp/frontend/src/personal/Dashboard*.jsx`) nunca pasaron por `DashboardService`: consultan sus propios stores Postgres directo (`ResumenStore`, `CategoriasStore`, `CuotasStore`, ver `webapp/backend/main.py`). Esas siguen funcionando igual que siempre -- lo único retirado es el HTML standalone que el bot generaba y mandaba por Telegram.

Si en el futuro se quiere recuperar algo parecido (un export HTML descargable, por ejemplo), es una feature nueva a diseñar desde cero -- el código viejo está en el historial de git (`git log -- services/dashboard.py handlers/dashboard.py`) solo como referencia de implementación, no para restaurar tal cual (ya estaba documentado como 100% Postgres desde el 8-sep-26, sin dependencia de Sheets).
