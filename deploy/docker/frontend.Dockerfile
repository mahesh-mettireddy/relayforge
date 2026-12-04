# Production frontend image. Build context: repository root (the root .dockerignore excludes frontend/, so this
# build uses deploy/docker/frontend.Dockerfile.dockerignore, which BuildKit prefers over the root file).
# Stage 1 installs from the lockfile only (npm ci) and builds. `npm run build` also fails if test fixtures leak
# into dist. Stage 2 contains only the static dist output and the nginx config: no node, no sources, no dev server,
# no secrets. nginx runs as uid 101 and listens on 8080.
FROM node:22.23.5-bookworm-slim@sha256:be979e5523c76fa4d5ca4ebd3099078f220aa47ec39c48ad5b5df9314debd6eb AS build
WORKDIR /app
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY frontend/ ./
# contracts/openapi.json is only needed by `npm run gen:api`, which CI runs; the committed schema is used here.
RUN npm run build

FROM nginx:1.30.8-alpine@sha256:8eb04fe3b385090e9aa02961f77398ad09b6bf33ab07f6669a5bb7acce22c0d3 AS runtime
# The pinned official index supplies the same fixed nginx release to AMD64 and ARM64.
# Update the signed Alpine packages, then remove the dynamic modules the static config never loads.
USER root
RUN set -eux; \
    apk upgrade --no-cache brotli-libs busybox busybox-binsh ssl_client curl libcurl libcrypto3 libssl3 \
      libexpat libxml2 libxslt musl musl-utils zlib; \
    apk del nginx-module-acme nginx-module-xslt nginx-module-geoip nginx-module-image-filter nginx-module-njs; \
    test "$(nginx -v 2>&1)" = "nginx version: nginx/1.30.8"; \
    apk list --installed nginx | grep -q '^nginx-1.30.8-r1 '; \
    rm -f /etc/nginx/conf.d/default.conf
COPY deploy/frontend/nginx.conf /etc/nginx/nginx.conf
COPY --from=build /app/dist /usr/share/nginx/html
USER 101
EXPOSE 8080
# The stock shell entrypoint assumes writable configuration. Start nginx directly as uid 101.
ENTRYPOINT ["nginx", "-g", "daemon off;"]
CMD []
