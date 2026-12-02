import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";
import { createFakeBackend, TestSession } from "../../testing/session";
import OperationsPage from ".";

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const envelope404 = () => json({ code: "NOT_FOUND", message: "x", request_id: "r-9", retryable: false }, 404);

function renderPage(opts: Parameters<typeof createFakeBackend>[0]) {
  const backend = createFakeBackend({ permissions: ["identity:read", "ops:read"], ...opts });
  render(
    <MemoryRouter>
      <TestSession backend={backend}>
        <OperationsPage />
      </TestSession>
    </MemoryRouter>,
  );
  return backend;
}

const ops = {
  window: "1h",
  sample_count: 42,
  metrics: [
    { name: "run_latency_p50", value: 120, state: "MEASURED", unit: "ms" },
    { name: "run_latency_p95", value: 480, state: "MEASURED", unit: "ms" },
    { name: "error_rate", value: null, state: "UNKNOWN", unit: "ratio" },
    { name: "queue_wait", value: null, state: "UNAVAILABLE", unit: "ms" },
  ],
  queues: [{ name: "runs", depth: 3 }],
  circuit_states: [{ connector: "erp", state: "degraded" }],
  connector_health: [],
  recovery_status: { pending: 0 },
  freshness: null,
};

describe("Operations", () => {
  it("shows measured values with window and sample size, and unknown or unavailable as such, never zero", async () => {
    renderPage({
      routes: {
        "GET /v1/operations": () => json(ops),
        "GET /health/ready": () => json({ status: "ready" }),
      },
    });
    const table = await screen.findByRole("table", { name: "Metrics with state, value and unit" });
    expect(screen.getByText(/Window: 1h\. Sample size: 42/)).toBeInTheDocument();
    const rate = within(table).getByRole("row", { name: /error_rate/ });
    expect(rate).toHaveTextContent("UNKNOWN");
    expect(rate).not.toHaveTextContent(/\b0\b/);
    expect(within(table).getByRole("row", { name: /queue_wait/ })).toHaveTextContent("UNAVAILABLE");
    expect(screen.getByText(/UNKNOWN\. The API did not report this\./)).toBeInTheDocument();
    expect(screen.getByRole("table", { name: "Circuit states" })).toHaveTextContent("Degraded");
    expect(screen.getByText("Ready")).toBeInTheDocument();
  });

  it("treats MEASURED without a value as unknown", async () => {
    renderPage({
      routes: {
        "GET /v1/operations": () => json({ ...ops, metrics: [{ name: "m", value: null, state: "MEASURED", unit: "ms" }] }),
        "GET /health/ready": () => json({ status: "ready" }),
      },
    });
    const table = await screen.findByRole("table", { name: "Metrics with state, value and unit" });
    expect(within(table).getByRole("row", { name: /^m / })).toHaveTextContent("UNKNOWN");
  });

  it("shows not ready on a 503 from readiness without calling it unavailable", async () => {
    renderPage({
      routes: {
        "GET /v1/operations": () => json(ops),
        "GET /health/ready": () => json({ status: "not_ready" }, 503),
      },
    });
    expect(await screen.findByText("Not ready")).toBeInTheDocument();
  });

  it("shows not ready when the served route answers 503 with an error envelope", async () => {
    renderPage({
      routes: {
        "GET /v1/operations": () => json(ops),
        "GET /health/ready": () => json({ code: "SERVICE_UNAVAILABLE", message: "The service is not ready.", request_id: "r-1", retryable: true }, 503),
      },
    });
    expect(await screen.findByText("Not ready")).toBeInTheDocument();
  });

  it("renders the unavailable state when operations is not served", async () => {
    renderPage({ routes: { "GET /health/ready": () => json({ status: "ready" }) } });
    expect(await screen.findByText("GET /v1/operations")).toBeInTheDocument();
    expect(screen.getAllByTestId("unavailable").length).toBeGreaterThan(0);
    expect(screen.queryByText("Measured metrics")).toBeNull();
  });

  it("shows denied without ops:read and makes no operations call", async () => {
    const b = renderPage({ permissions: ["identity:read"], routes: { "GET /health/ready": () => json({ status: "ready" }) } });
    expect(await screen.findByText("You do not have permission to view or change this.")).toBeInTheDocument();
    expect(screen.getByText(/needs the ops:health_detail permission/)).toBeInTheDocument();
    expect(b.calls.some((c) => c.url.includes("/v1/operations"))).toBe(false);
  });

  it("shows an error state with the request id on a server error", async () => {
    renderPage({
      routes: {
        "GET /v1/operations": () => json({ code: "INTERNAL", message: "boom", request_id: "req-77", retryable: false }, 500),
        "GET /health/ready": () => json({ status: "ready" }),
      },
    });
    expect(await screen.findByText("req-77")).toBeInTheDocument();
    expect(screen.queryByText("boom")).toBeNull();
  });

  it("shows component health when permitted", async () => {
    renderPage({
      permissions: ["identity:read", "ops:read", "ops:health_detail"],
      routes: {
        "GET /v1/operations": () => json(ops),
        "GET /health/ready": () => json({ status: "ready" }),
        "GET /health/detail": () => json({ components: [{ name: "db", state: "weird", checked_at: "2025-01-01T00:00:00Z" }] }),
      },
    });
    const t = await screen.findByRole("table", { name: "Component health" });
    expect(t).toHaveTextContent("db");
    expect(t).toHaveTextContent("unknown");
  });

  it("shows empty metrics as no data", async () => {
    renderPage({
      routes: {
        "GET /v1/operations": () => json({ ...ops, metrics: [] }),
        "GET /health/ready": () => envelope404(),
      },
    });
    expect(await screen.findByText("No metrics reported")).toBeInTheDocument();
  });
});
