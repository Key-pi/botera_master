# Caddy with the Telegram Mini App built in (MINI_APP_PLAN.md > Build and deploy).
# Build context: the repository root (docker-compose.production.yml).

FROM node:22-slim AS miniapp
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
# tsc + vite build; the files carry the /app/ base path the Caddyfile serves.
RUN npm run build

FROM caddy:2.11.7-alpine
COPY --from=miniapp /frontend/dist /srv/miniapp
COPY infrastructure/caddy/Caddyfile /etc/caddy/Caddyfile
