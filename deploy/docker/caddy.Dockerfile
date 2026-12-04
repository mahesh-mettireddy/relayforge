# Caddy without file capabilities. The official image sets cap_net_bind_service on /usr/bin/caddy, and the
# kernel refuses to exec such a binary when the container runs with cap_drop ALL and no-new-privileges.
# Caddy listens on an unprivileged port (8080) here, so the capability is not needed. Build context: repository root.
#
# Build stage: the official Caddy builder image (Go 1.27.4, xcaddy v0.4.7) rebuilds the same Caddy release, v2.11.9,
# with two module replacements. No module is added to the module list (`caddy list-modules` is identical).
# 1. golang.org/x/net v0.60.0 -> v0.62.0 (CVE-2026-78661, fixed in 0.62.0; no Caddy release carries it yet).
# 2. github.com/smallstep/certificates v0.30.2 -> v0.30.3-0.20261105213751-6d5a251fbe01 (CVE-2026-116587, go-jose/v3
#    3.0.5, no fixed v3 release). That commit (smallstep/certificates PR 2848, "Update crypto that includes go-jose v4")
#    removes go-jose/v3 from the build and takes go-jose/v4 4.1.9. It is the exact version Caddy's master branch
#    requires; no tagged smallstep or Caddy release has it yet. The build fails if go-jose/v3 is still linked.
# Modules are fetched through the Go module proxy and verified against the Go checksum database. Remove this stage
# when an official Caddy image ships both fixes (x/net 0.62.0 or later and no go-jose/v3).
FROM caddy:2.11.9-builder-alpine@sha256:86e132d1d6db8850352b2dbc15f82a4cb25363ac305ee41e11405873e5931f37 AS build
RUN XCADDY_SETCAP=0 xcaddy build v2.11.9 \
      --replace golang.org/x/net=golang.org/x/net@v0.62.0 \
      --replace github.com/smallstep/certificates=github.com/smallstep/certificates@v0.30.3-0.20261105213751-6d5a251fbe01 \
      --output /tmp/caddy \
 && /tmp/caddy version | grep -q '^v2\.11\.9 ' \
 && go version -m /tmp/caddy | grep -Eq '=>[[:space:]]+golang\.org/x/net[[:space:]]+v0\.62\.0' \
 && go version -m /tmp/caddy | grep -Eq '=>[[:space:]]+github\.com/smallstep/certificates[[:space:]]+v0\.30\.3-0\.20261105213751-6d5a251fbe01' \
 && ! go version -m /tmp/caddy | grep -q 'go-jose/go-jose/v3'

FROM caddy:2.11.9-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0
# The pinned base carries busybox and openssl versions that Alpine has already fixed (CVE-2026-140044,
# CVE-2026-107494, CVE-2026-124709); only those packages are upgraded.
COPY --from=build /tmp/caddy /usr/bin/caddy
RUN apk upgrade --no-cache busybox busybox-binsh ssl_client libcrypto3 libssl3 \
 && apk add --no-cache libcap-getcap && test -z "$(getcap /usr/bin/caddy)" && apk del libcap-getcap \
 && caddy version | grep -q '^v2\.11\.9 '
