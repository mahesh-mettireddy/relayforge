# Backend image for api, relay, worker and migrate (one image per role through the entry point).
# Build context: repository root. Tests, docs, examples, evals and spikes are excluded by .dockerignore.
FROM python:3.12-slim-bookworm AS build
COPY --from=ghcr.io/astral-sh/uv:0.5.11 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY backend/src ./src
RUN uv sync --frozen --no-dev --no-editable

FROM python:3.12-slim-bookworm
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin relayforge
COPY --from=build /app/.venv /app/.venv
# The non-editable install puts the package in site-packages, so the migration job finds alembic.ini and the
# revisions through RELAYFORGE_BACKEND_DIR (infrastructure/db/migrate.py).
COPY backend/alembic.ini /app/backend/alembic.ini
COPY backend/migrations /app/backend/migrations
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 RELAYFORGE_BACKEND_DIR=/app/backend
USER 10001
WORKDIR /tmp
# Compose sets the command: python -m relayforge.entrypoints.<api|relay|worker|migrate>
CMD ["python", "-m", "relayforge.entrypoints.api"]
