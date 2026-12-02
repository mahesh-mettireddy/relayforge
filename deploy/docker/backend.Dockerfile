# Backend images. Targets: `api` (default, also used by relay and migrate) and `worker` (adds the worker extra and
# the spaCy model that the privacy filter requires at startup, ADR-18).
# Build context: repository root. Tests, docs, examples, evals and spikes are excluded by .dockerignore.
FROM python:3.12.16-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS build
COPY --from=ghcr.io/astral-sh/uv:0.5.11@sha256:0ac957607303916420297a4c9c213bb33fbd3c888f9cd7f4f7273596ebf42b85 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY backend/src ./src
RUN uv sync --frozen --no-dev --no-editable \
 && uv pip uninstall --python /app/.venv/bin/python types-protobuf

# types-protobuf is declared by temporalio 1.9.0 but holds only type stubs (google-stubs), never imported at runtime,
# so it is removed from the venv: the production images carry no type stubs (scripts/ci/verify_image_content.py).

# Worker only: the worker extra (spacy, presidio-analyzer, mcp, typer, click) from uv.lock, then the spaCy model from
# a pinned wheel verified by sha256 (deploy/docker/spacy-model.txt). Nothing is downloaded at runtime.
FROM build AS build-worker
COPY deploy/docker/spacy-model.txt /tmp/spacy-model.txt
RUN uv sync --frozen --no-dev --no-editable --extra worker \
 && uv pip uninstall --python /app/.venv/bin/python types-protobuf \
 && uv pip install --python /app/.venv/bin/python --require-hashes --no-deps -r /tmp/spacy-model.txt

FROM python:3.12.16-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS runtime
# Debian 13 (trixie) already ships the fixed libpam (1.7.0-5, CVE-2025-6020) and zlib (deb13u1, CVE-2026-85091). The
# pinned base digest does not yet carry the libzstd security update (CVE-2026-124851, fixed in 1.5.7+dfsg-1+deb13u1).
# Only that package is upgraded; findings Debian has not fixed are documented in
# docs/operations/IMAGE_VULNERABILITY_REMEDIATION.md and stay visible to the CRITICAL,HIGH Trivy gate.
# Run 46899986852 (trixie) left 53 OS findings, none with a Debian fixed version (trixie-security carries nothing
# newer). Three packages are not needed at runtime, are not Essential and have no reverse dependency in the base image
# (checked in its dpkg status): mount, login (su, login binaries) and libncursesw6 (Python curses module). They are
# purged. openssl-provider-legacy cannot be purged: libssl3t64 depends on it, and removing it makes apt remove
# libssl3t64 and with it apt, coreutils and libapt-pkg7.0 (apt-get exit 100 in run 46901646128). The rest (util-linux, ncurses, perl-base, sqlite, systemd libraries, libssl3t64) is Essential or depended on
# by coreutils, bash, apt or ca-certificates, so it stays and is documented.
RUN apt-get update \
 && apt-get install -y --no-install-recommends --only-upgrade libzstd1 \
 && apt-get purge -y mount login libncursesw6 \
 && rm -rf /var/lib/apt/lists/*
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin relayforge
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
