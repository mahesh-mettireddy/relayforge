# Caddy without file capabilities. The official image sets cap_net_bind_service on /usr/bin/caddy, and the
# kernel refuses to exec such a binary when the container runs with cap_drop ALL and no-new-privileges.
# Caddy listens on an unprivileged port (8080) here, so the capability is not needed. Build context: repository root.
FROM caddy:2.9.1
RUN apk add --no-cache libcap-setcap && setcap -r /usr/bin/caddy && apk del libcap-setcap
