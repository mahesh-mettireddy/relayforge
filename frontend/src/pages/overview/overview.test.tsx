import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { envelope, json, makeRun, page, renderRuntime, RUN_ID } from "../../testing/runtimeFixtures";
import OverviewPage from "./index";

const ops = {
  window: "1h",
  sample_count: 42,
  metrics: [
    { name: "Run latency p95", value: 1200, state: "MEASURED", unit: "ms" },
    { name: "Model cost", value: null, state: "UNKNOWN", unit: "USD" },
    { name: "Token usage", value: null, state: "UNAVAILABLE", unit: "tokens" },
  ],
  queues: { "rf-write": 3 },
  circuit_states: { crm: "CLOSED" },
  connector_health: {},
  recovery_status: { state: "IDLE" },
  freshness: { as_of: "2025-01-01T10:00:00Z" },
};

const full = {
  "GET /v1/operations": () => json(ops),
  "GET /v1/runs": (req: Request) => json(page(new URL(req.url).searchParams.get("status") ? [] : [makeRun()])),
  "GET /v1/approvals": () => json(page([])),
  "GET /v1/connectors": () => json(page([{ id: "c1", display_name: "CRM", lifecycle_state: "VALIDATED" }])),
};

describe("Overview", () => {
  it("leads with the tagline and the guided journey, with a one-line explanation per step", async () => {
    renderRuntime(<OverviewPage />, { path: "/", backend: { routes: full } });
    const hero = screen.getByTestId("hero");
    expect(within(hero).getByText("Keep your systems. Add intelligence. Retain control.")).toBeInTheDocument();
    const journey = screen.getByTestId("guided-journey");
    expect(hero.compareDocumentPosition(journey) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(journey.querySelectorAll("[data-journey-why]").length).toBe(7);
  });

  it("shows loading, then measured values with window and sample size, and unknown as Unknown", async () => {
    renderRuntime(<OverviewPage />, { path: "/", backend: { routes: full } });
    expect(screen.getAllByText(/Loading/).length).toBeGreaterThan(0);
    expect(await screen.findByText("1200 ms")).toBeInTheDocument();
    expect(screen.getByText(/Window 1h, sample size 42/)).toBeInTheDocument();
    const list = screen.getByRole("list", { name: "Measured metrics" });
    expect(within(list).getByText("Unknown")).toBeInTheDocument();
    expect(within(list).getByText("Unavailable")).toBeInTheDocument();
    expect(within(list).queryByText(/^0/)).toBeNull();
    expect(screen.getByText(/refreshed every 30 seconds/)).toBeInTheDocument();
  });

  it("distinguishes a measured zero from no data: empty page is a count of 0 only when the server said so", async () => {
    renderRuntime(<OverviewPage />, { path: "/", backend: { routes: full } });
    const tile = await screen.findByRole("link", { name: /Active runs/ });
    await waitFor(() => expect(tile).toHaveTextContent("Active runs0"));
  });

  it("shows UNAVAILABLE, never zero, for tiles whose endpoint is not served", async () => {
    renderRuntime(<OverviewPage />, { path: "/" });
    const tile = await screen.findByRole("link", { name: /Pending approvals/ });
    await waitFor(() => expect(tile).toHaveTextContent("UNAVAILABLE"));
    expect(tile).not.toHaveTextContent("0");
    expect(await screen.findByText("Backend unavailable")).toBeInTheDocument();
  });

  it("shows no permission for a denied endpoint and UNKNOWN for a failing one", async () => {
    renderRuntime(<OverviewPage />, {
      path: "/",
      backend: { routes: { ...full, "GET /v1/approvals": () => envelope("FORBIDDEN", 403), "GET /v1/connectors": () => envelope("INTERNAL", 500) } },
    });
    await waitFor(() => expect(screen.getByRole("link", { name: /Pending approvals/ })).toHaveTextContent("No permission"));
    await waitFor(() => expect(screen.getByRole("link", { name: /Connectors/ })).toHaveTextContent("UNKNOWN"));
  });

  it("shows quick start for an empty workspace and no readiness warning without data", async () => {
    renderRuntime(<OverviewPage />, {
      path: "/",
      backend: { routes: { ...full, "GET /v1/runs": () => json(page([])), "GET /v1/connectors": () => json(page([])) } },
    });
    expect(await screen.findByRole("region", { name: "Quick start" })).toBeInTheDocument();
    expect(screen.queryByRole("list", { name: "Readiness warnings" })).toBeNull();
    expect(await screen.findByText("No runs yet")).toBeInTheDocument();
  });

  it("warns about no validated connector only from API state", async () => {
    renderRuntime(<OverviewPage />, {
      path: "/",
      backend: { routes: { ...full, "GET /v1/connectors": () => json(page([{ id: "c1", lifecycle_state: "REGISTERED" }])) } },
    });
    expect(await screen.findByText(/No validated connector/)).toBeInTheDocument();
  });

  it("links recent runs to the run detail", async () => {
    renderRuntime(<OverviewPage />, { path: "/", backend: { routes: full } });
    expect(await screen.findByRole("link", { name: RUN_ID })).toHaveAttribute("href", `/runs/${RUN_ID}`);
  });
});
