# Example ticket service. Demo and test profiles only, never a production image (INV-20).
# Build context: examples/financial-reconciliation
FROM python:3.12-slim-bookworm
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin tickets \
 && mkdir /data && chown 10001:10001 /data
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    TICKETS_BIND=0.0.0.0 TICKETS_PORT=8080 TICKETS_DB=/data/tickets.sqlite3
WORKDIR /app
COPY ticket_service/*.py ./ticket_service/
USER 10001
EXPOSE 8080
CMD ["python", "-m", "ticket_service"]
