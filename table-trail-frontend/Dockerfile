# --- build: compile the SPA into static files ---
FROM node:22-alpine AS build

WORKDIR /app

COPY package*.json ./
RUN npm ci

COPY . .

# Vite inlines env vars at build time, so the API URL is a build argument,
# not a runtime env var (docker-compose passes it under build.args).
ARG VITE_API_BASE_URL=http://localhost:8000/api/v1
ENV VITE_API_BASE_URL=$VITE_API_BASE_URL

RUN npm run build

# --- serve: static files via nginx ---
FROM nginx:1.27-alpine

COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html

# Same port as the Vite dev server, so existing FRONTEND_PORT/FRONTEND_URL
# settings keep working.
EXPOSE 5173
