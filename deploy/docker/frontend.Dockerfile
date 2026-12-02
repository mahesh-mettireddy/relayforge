# Production frontend image. Build context: repository root (the root .dockerignore excludes frontend/, so this
# build uses deploy/docker/frontend.Dockerfile.dockerignore, which BuildKit prefers over the root file).
# Stage 1 installs from the lockfile only (npm ci) and builds. `npm run build` also fails if test fixtures leak
# into dist. Stage 2 contains only the static dist output and the nginx config: no node, no sources, no dev server,
# no secrets. nginx-unprivileged runs as uid 101 and listens on 8080.
FROM node:22.19.0-bookworm-slim AS build
WORKDIR /app
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY frontend/ ./
# contracts/openapi.json is only needed by `npm run gen:api`, which CI runs; the committed schema is used here.
RUN npm run build

FROM nginxinc/nginx-unprivileged:1.27.3-alpine AS runtime
COPY deploy/frontend/nginx.conf /etc/nginx/nginx.conf
COPY --from=build /app/dist /usr/share/nginx/html
USER 101
EXPOSE 8080
