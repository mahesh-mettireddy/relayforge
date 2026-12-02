# Example MCP server (official MCP Python SDK, streamable HTTP). Demo and test profiles only (INV-20).
# Build context: examples/financial-reconciliation
FROM python:3.12-slim-bookworm AS build
WORKDIR /build
COPY mcp_server/requirements.txt ./
RUN python -m venv /venv && /venv/bin/pip install --no-cache-dir --require-hashes -r requirements.txt

FROM python:3.12-slim-bookworm
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin mcp
COPY --from=build /venv /venv
ENV PATH="/venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    MCP_BIND=0.0.0.0 MCP_PORT=8000 MCP_RATES_FILE=/app/data/reference_rates.csv
WORKDIR /app
COPY mcp_server/*.py ./mcp_server/
COPY data/reference_rates.csv ./data/reference_rates.csv
USER 10001
EXPOSE 8000
CMD ["python", "-m", "mcp_server"]
