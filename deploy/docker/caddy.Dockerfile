# Caddy without file capabilities. The official image sets cap_net_bind_service on /usr/bin/caddy, and the
# kernel refuses to exec such a binary when the container runs with cap_drop ALL and no-new-privileges.
# Caddy listens on an unprivileged port (8080) here, so the capability is not needed. Build context: repository root.
FROM caddy:2.11.9-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0
RUN apk add --no-cache libcap-setcap && setcap -r /usr/bin/caddy && apk del libcap-setcap
