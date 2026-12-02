# Production frontend image. Build context: repository root (the root .dockerignore excludes frontend/, so this
# build uses deploy/docker/frontend.Dockerfile.dockerignore, which BuildKit prefers over the root file).
# Stage 1 installs from the lockfile only (npm ci) and builds. `npm run build` also fails if test fixtures leak
# into dist. Stage 2 contains only the static dist output and the nginx config: no node, no sources, no dev server,
# no secrets. nginx-unprivileged runs as uid 101 and listens on 8080.
FROM node:22.23.5-bookworm-slim@sha256:be979e5523c76fa4d5ca4ebd3099078f220aa47ec39c48ad5b5df9314debd6eb AS build
WORKDIR /app
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY frontend/ ./
# contracts/openapi.json is only needed by `npm run gen:api`, which CI runs; the committed schema is used here.
RUN npm run build

FROM nginxinc/nginx-unprivileged:1.30.6-alpine@sha256:f5116ed4606f3eb015dd4a8e28cb9b351476dc0ad4bc6e9f93b19cec130cdf03 AS runtime
# nginx-unprivileged 1.30.7 is not published yet and the pinned 1.30.6 image carries fixed-upstream CRITICAL and HIGH
# findings (nginx, brotli-libs, libxml2, libxslt, libexpat, openssl, curl, busybox, musl, zlib). Alpine 3.24 ships the
# fixed packages, so only the affected packages are upgraded (as root), then the image returns to uid 101.
USER root
RUN apk upgrade --no-cache nginx brotli-libs busybox busybox-binsh ssl_client curl libcurl libcrypto3 libssl3 \
      libexpat libxml2 libxslt musl musl-utils zlib
COPY deploy/frontend/nginx.conf /etc/nginx/nginx.conf
COPY --from=build /app/dist /usr/share/nginx/html
USER 101
EXPOSE 8080
