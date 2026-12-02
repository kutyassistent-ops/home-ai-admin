# Frontend Home AI Admin.
# Сборка из корня проекта (нужны исходники модулей):
#   docker build -f frontend/Dockerfile -t home-ai-admin-frontend .

FROM node:22-alpine AS builder

WORKDIR /app

COPY frontend/package.json frontend/package-lock.json ./frontend/
RUN cd frontend && npm ci --no-audit --no-fund

COPY frontend ./frontend
# build-modules.mjs читает backend/modules/*/frontend и пишет dist рядом
# с модулем. Бандлы отдаёт backend, поэтому в runner их копировать не нужно.
COPY backend/modules ./backend/modules

ARG API_INTERNAL_URL=http://127.0.0.1:8000
ENV API_INTERNAL_URL=$API_INTERNAL_URL

RUN cd frontend && npm run build

FROM node:22-alpine AS runner

ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000 \
    HOSTNAME=0.0.0.0

WORKDIR /app

RUN addgroup -S app && adduser -S app -G app

COPY --from=builder --chown=app:app /app/frontend/.next/standalone ./
COPY --from=builder --chown=app:app /app/frontend/.next/static ./.next/static
COPY --from=builder --chown=app:app /app/frontend/public ./public

USER app

EXPOSE 3000

CMD ["node", "server.js"]
