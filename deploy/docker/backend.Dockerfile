# Backend images. Targets: `api` (default, also used by relay and migrate) and `worker` (adds the worker extra and
# the spaCy model that the privacy filter requires at startup, ADR-18).
# Build context: repository root. Tests, docs, examples, evals and spikes are excluded by .dockerignore.
#
# Base: the official python:3.12.16-alpine3.24 image, the same CPython 3.12.16 as before on Alpine (musl). The
# Debian 13 slim base carried 53 HIGH findings that Debian has not fixed (util-linux, ncurses, perl-base, sqlite,
# systemd libs, OpenSSL), all in packages apt cannot remove (docs/operations/IMAGE_VULNERABILITY_REMEDIATION.md).
# Every native wheel in backend/uv.lock has a musllinux build (protobuf uses its pure-Python wheel), so uv installs
# the same locked versions here and nothing is compiled from source.
FROM python:3.12.16-alpine3.24@sha256:c5ba3deef00c7758561a0f03c26f44f10589263d40e732b8748e0d1f38f6dd89 AS build
COPY --from=ghcr.io/astral-sh/uv:0.5.11@sha256:0ac957607303916420297a4c9c213bb33fbd3c888f9cd7f4f7273596ebf42b85 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY backend/src ./src
RUN uv sync --frozen --no-dev --no-editable \
 && uv pip uninstall --python /app/.venv/bin/python types-protobuf

# types-protobuf is declared by temporalio but holds only type stubs (google-stubs), never imported at runtime,
# so it is removed from the venv: the production images carry no type stubs (scripts/ci/verify_image_content.py).

# Worker only: the worker extra (spacy, presidio-analyzer, mcp, typer, click) from uv.lock, then the spaCy model from
# a pinned wheel verified by sha256 (deploy/docker/spacy-model.txt). Nothing is downloaded at runtime.
FROM build AS build-worker
COPY deploy/docker/spacy-model.txt /tmp/spacy-model.txt
RUN uv sync --frozen --no-dev --no-editable --extra worker \
 && uv pip uninstall --python /app/.venv/bin/python types-protobuf \
 && uv pip install --python /app/.venv/bin/python --require-hashes --no-deps -r /tmp/spacy-model.txt

FROM python:3.12.16-alpine3.24@sha256:c5ba3deef00c7758561a0f03c26f44f10589263d40e732b8748e0d1f38f6dd89 AS runtime
# The pinned base predates the Alpine 3.24 fixes for busybox (CVE-2026-140044), krb5-libs (1.22.3-r0, fourteen
# CVEs) and OpenSSL (3.5.10-r0, CVE-2026-107494 and CVE-2026-124709). Only those packages are upgraded. Every
# other finding stays visible to the CRITICAL,HIGH Trivy gate.
RUN apk upgrade --no-cache busybox busybox-binsh ssl_client krb5-libs libcrypto3 libssl3
RUN adduser -S -D -H -u 10001 -s /sbin/nologin relayforge
# The non-editable install puts the package in site-packages, so the migration job finds alembic.ini and the
# revisions through RELAYFORGE_BACKEND_DIR (infrastructure/db/migrate.py).
COPY backend/alembic.ini /app/backend/alembic.ini
COPY backend/migrations /app/backend/migrations
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 RELAYFORGE_BACKEND_DIR=/app/backend

FROM runtime AS worker
COPY --from=build-worker /app/.venv /app/.venv
USER 10001
WORKDIR /tmp
# Compose sets the command: python -m relayforge.entrypoints.<api|relay|worker|migrate>
CMD ["python", "-m", "relayforge.entrypoints.worker"]

# Last stage, so a build without --target (api, relay, migrate) produces the image without the worker extra.
FROM runtime AS api
COPY --from=build /app/.venv /app/.venv
USER 10001
WORKDIR /tmp
# Compose sets the command: python -m relayforge.entrypoints.<api|relay|worker|migrate>
CMD ["python", "-m", "relayforge.entrypoints.api"]
