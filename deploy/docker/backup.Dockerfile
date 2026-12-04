# One-shot backup job (compose profile `backup`). Runs scripts/ops/backup.py with pg_dump and openssl. It holds no
# application code and no dependency beyond the Python standard library. Build context: repository root.
# The same pinned Alpine 3.24 / CPython 3.12 base as the backend image; only the named packages are upgraded.
FROM python:3.12.16-alpine3.24@sha256:c5ba3deef00c7758561a0f03c26f44f10589263d40e732b8748e0d1f38f6dd89
RUN apk upgrade --no-cache busybox busybox-binsh ssl_client krb5-libs libcrypto3 libssl3 \
 && apk add --no-cache postgresql-client openssl \
 && pg_dump --version && openssl version
RUN adduser -S -D -H -u 10001 -s /sbin/nologin relayforge-backup \
 && mkdir -p /backups && chown 10001 /backups && chmod 0700 /backups
# Only the backup tool, its helper module and the log redactor it imports. The path is outside any git work tree and outside /backups.
COPY scripts/ops/backup.py scripts/ops/ops_common.py /app/scripts/ops/
COPY scripts/ci/redact_logs.py /app/scripts/ci/
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER 10001
WORKDIR /app
