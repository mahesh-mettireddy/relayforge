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
# The pinned 1.30.6 image carries nginx 1.30.6-r1, which has CRITICAL and HIGH findings fixed in 1.30.7 and later
# (CVE-2026-113425, -118899, -121810, -123007, -123633, -123634). nginx here is the nginx.org package (pkg-oss), not the
# Alpine one, so `apk upgrade nginx` leaves it untouched (Trivy still reported 1.30.6-r1 in run 46899986852) and no
# nginxinc/nginx-unprivileged 1.30.7 or later stable tag exists. The nginx.org apk for 1.30.8-r1 (Alpine 3.24, x86_64)
# is installed from a fixed URL and verified by SHA-256. The dynamic modules (xslt, geoip, image-filter, njs) are
# removed first: they are built against exactly 1.30.6, nothing loads them (deploy/frontend/nginx.conf has no
# load_module), and removing them drops their libraries from use. The other packages are Alpine's and take `apk upgrade`.
ARG NGINX_APK_URL=https://nginx.org/packages/alpine/v3.24/main/x86_64/nginx-1.30.8-r1.apk
ARG NGINX_APK_SHA256=ecbb5438fd86b2b8ef868b331c5e24e38dc5877bc89fe0da39a699c706a0ddef
# --allow-untrusted is needed because the nginx.org signing key is not in /etc/apk/keys. It is acceptable only because the
# downloaded .apk is checked against the pinned SHA-256 first (sha256sum -c aborts the build on mismatch).
# The package ships etc/nginx/nginx.conf.apk-new and conf.d/default.conf.apk-new (the files already exist, so apk does not
# overwrite them). The COPY below replaces /etc/nginx/nginx.conf, which only includes mime.types, so conf.d is never
# loaded; default.conf and the .apk-new files are deleted anyway so no second server block can exist.
USER root
RUN set -eux; \
    test "$(cat /etc/apk/arch)" = x86_64; \
    apk upgrade --no-cache brotli-libs busybox busybox-binsh ssl_client curl libcurl libcrypto3 libssl3 \
      libexpat libxml2 libxslt musl musl-utils zlib; \
    wget -q -O /tmp/nginx.apk "$NGINX_APK_URL"; \
    echo "$NGINX_APK_SHA256  /tmp/nginx.apk" | sha256sum -c -; \
    apk del nginx-module-xslt nginx-module-geoip nginx-module-image-filter nginx-module-njs; \
    apk add --no-cache --allow-untrusted /tmp/nginx.apk; \
    rm -f /tmp/nginx.apk; \
    test "$(nginx -v 2>&1)" = "nginx version: nginx/1.30.8"; \
    apk info -e nginx; \
    apk list --installed nginx | grep -q '^nginx-1.30.8-r1 '; \
    rm -f /etc/nginx/conf.d/default.conf /etc/nginx/nginx.conf.apk-new /etc/nginx/conf.d/default.conf.apk-new
COPY deploy/frontend/nginx.conf /etc/nginx/nginx.conf
COPY --from=build /app/dist /usr/share/nginx/html
USER 101
EXPOSE 8080
