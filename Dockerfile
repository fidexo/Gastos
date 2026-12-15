# Imagen de la webapp para Cloud Run -- backend FastAPI + frontend ya
# compilado, un solo contenedor sirviendo todo desde el mismo origen (así
# no hace falta CORS entre frontend y backend en producción).
#
# El bot de Telegram NO corre acá -- esta imagen es solo para la webapp.

# --- Etapa 1: build del frontend (Vite) ---
FROM node:20-slim AS frontend-build
WORKDIR /build
COPY webapp/frontend/package*.json ./
RUN npm ci
COPY webapp/frontend/ ./
# Vacío a propósito -- src/lib/api.js lo trata como "usar URLs relativas al
# mismo origen" (con "??", no "||", justamente para distinguir esto de
# "no seteado"). Correcto porque esta imagen sirve frontend Y backend
# desde el mismo dominio -- bug real (jul-26): sin esto, el build de
# producción quedaba con el fallback de desarrollo (http://localhost:8000)
# horneado adentro, y fallaba con "Failed to fetch" en cualquier dominio real.
ENV VITE_API_URL=""
RUN npm run build

# --- Etapa 2: backend Python + estáticos ya compilados ---
FROM python:3.13-slim
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Todo el código del repo excepto lo excluido en .dockerignore (secretos,
# node_modules, tests, etc.)
COPY . .

# El frontend compilado reemplaza cualquier dist/ local (igual .dockerignore
# ya la excluye) -- este es el único que se sirve.
COPY --from=frontend-build /build/dist ./webapp/frontend/dist

# Cloud Run inyecta $PORT en runtime (default 8080) -- el server tiene que
# escuchar en ese puerto, no en uno fijo.
ENV PORT=8080
EXPOSE 8080

# --proxy-headers + --forwarded-allow-ips='*': Cloud Run termina TLS en su
# propio borde y reenvía al contenedor por HTTP plano, marcando el
# esquema real vía X-Forwarded-Proto. Sin esto, uvicorn no confía en ese
# header y request.url_for() arma redirect_uri=http://... en vez de
# https://... -- bug real (jul-26): Google rechazaba el login con
# "Error 400: redirect_uri_mismatch" porque el URI generado no
# coincidía (por el esquema) con el https:// registrado en el cliente OAuth.
CMD ["sh", "-c", "uvicorn webapp.backend.main:app --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips='*'"]
