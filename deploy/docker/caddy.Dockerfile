# Caddy without file capabilities. The official image sets cap_net_bind_service on /usr/bin/caddy, and the
# kernel refuses to exec such a binary when the container runs with cap_drop ALL and no-new-privileges.
# Caddy listens on an unprivileged port (8080) here, so the capability is not needed. Build context: repository root.
#
# Build stage: the official Caddy builder image (Go 1.27.4, xcaddy v0.4.7) rebuilds the same Caddy release, v2.11.9,
# with golang.org/x/net raised from v0.60.0 to v0.62.0 (CVE-2026-78661, fixed in 0.62.0; no Caddy release carries it
# yet). No module is added or removed. Modules are fetched through the Go module proxy and verified against the Go
# checksum database. Remove this stage when an official Caddy image ships x/net 0.62.0 or later.
FROM caddy:2.11.9-builder-alpine@sha256:86e132d1d6db8850352b2dbc15f82a4cb25363ac305ee41e11405873e5931f37 AS build
RUN XCADDY_SETCAP=0 xcaddy build v2.11.9 --replace golang.org/x/net=golang.org/x/net@v0.62.0 --output /tmp/caddy \
 && /tmp/caddy version | grep -q '^v2\.11\.9 ' \
 && go version -m /tmp/caddy | grep -Eq '=>[[:space:]]+golang\.org/x/net[[:space:]]+v0\.62\.0'

FROM caddy:2.11.9-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0
# The pinned base carries busybox and openssl versions that Alpine has already fixed (CVE-2026-140044,
# CVE-2026-107494, CVE-2026-124709); only those packages are upgraded.
COPY --from=build /tmp/caddy /usr/bin/caddy
RUN apk upgrade --no-cache busybox busybox-binsh ssl_client libcrypto3 libssl3 \
 && apk add --no-cache libcap-getcap && test -z "$(getcap /usr/bin/caddy)" && apk del libcap-getcap \
 && caddy version | grep -q '^v2\.11\.9 '
