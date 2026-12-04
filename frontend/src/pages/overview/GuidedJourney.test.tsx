import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { envelope, json, makeRun, page, renderRuntime, RUN_ID } from "../../testing/runtimeFixtures";
import OverviewPage from "./index";

const ops = { window: "1h", sample_count: 1, metrics: [], queues: {}, circuit_states: {}, recovery_status: {}, freshness: {} };
const CONTRACT_ID = "33333333-3333-4333-8333-333333333333";
const CONNECTOR_ID = "44444444-4444-4444-8444-444444444444";

const served = {
  "GET /v1/operations": () => json(ops),
  "GET /v1/approvals": () => json(page([])),
  "GET /v1/connectors": () => json(page([
    { id: "55555555-5555-4555-8555-555555555555", name: "Other connector", effective_state: "REGISTERED" },
    { id: CONNECTOR_ID, name: "Financial reconciliation ledger", effective_state: "VALIDATED" },
  ])),
  "GET /v1/contracts": () => json(page([{ id: CONTRACT_ID, name: "Settlement reconciliation" }])),
  "GET /v1/runs": () => json(page([makeRun({ id: RUN_ID, mode: "shadow", status: "COMPLETED" })])),
  "GET /v1/eval-runs": () => json(page([{ id: "e1", kind: "OFFLINE", state: "COMPLETED" }])),
  "GET /v1/audit": () => json(page([{ id: "a1" }])),
};

const journey = () => screen.getByRole("region", { name: "Explore Financial Reconciliation" });

describe("Explore Financial Reconciliation", () => {
  it("links each step through the real routes using the records the API returned", async () => {
    renderRuntime(<OverviewPage />, { path: "/", backend: { routes: served } });
    await within(journey()).findByText(/Financial reconciliation ledger, lifecycle/);
    const steps = within(within(journey()).getByRole("list", { name: "Journey steps" }));
    await waitFor(() => expect(steps.getByRole("link", { name: "Open the run" })).toBeInTheDocument());
    expect(steps.getByRole("link", { name: "Open the connector" })).toHaveAttribute("href", `/connectors/${CONNECTOR_ID}`);
    expect(steps.getByRole("link", { name: "Open the contract" })).toHaveAttribute("href", `/workflows/${CONTRACT_ID}`);
    expect(steps.getByRole("link", { name: "Open the run" })).toHaveAttribute("href", `/runs/${RUN_ID}`);
    expect(steps.getByRole("link", { name: "Open Mission Control" })).toHaveAttribute("href", `/runs/${RUN_ID}/mission`);
    expect(steps.getByRole("link", { name: "Open Context Inspector" })).toHaveAttribute("href", `/runs/${RUN_ID}/context`);
    expect(steps.getByRole("link", { name: "Open Evaluation Lab" })).toHaveAttribute("href", "/evaluations");
    expect(steps.getByRole("link", { name: "Open Governance" })).toHaveAttribute("href", "/governance");
    expect(await steps.findByText("Decisions are recorded for this run.")).toBeInTheDocument();
  });

  it("follows only a Shadow run, never a live run", async () => {
    renderRuntime(<OverviewPage />, {
      path: "/",
      backend: { routes: { ...served, "GET /v1/runs": () => json(page([makeRun({ id: RUN_ID, mode: "live" })])) } },
    });
    expect(await within(journey()).findByText("No Shadow run exists yet.")).toBeInTheDocument();
    expect(within(journey()).queryByRole("link", { name: "Open Mission Control" })).toBeNull();
    expect(within(journey()).getAllByText("Needs a Shadow run (step 3).")).toHaveLength(2);
  });

  it("states honestly what is unavailable, denied or empty, and shows no invented record", async () => {
    renderRuntime(<OverviewPage />, {
      path: "/",
      backend: { routes: {
        ...served,
        "GET /v1/connectors": () => json(page([])),
        "GET /v1/contracts": () => envelope("FORBIDDEN", 403),
        "GET /v1/eval-runs": () => envelope("INTERNAL", 500),
        "GET /v1/audit": () => envelope("FORBIDDEN", 403),
      } },
    });
    const region = journey();
    expect(await within(region).findByText("No connector is registered yet.")).toBeInTheDocument();
    expect(await within(region).findByText("No permission to read this.", { selector: "div" })).toBeInTheDocument();
    expect(await within(region).findByText("Unknown: the request failed.")).toBeInTheDocument();
    expect(within(region).getAllByText("No permission to read this.").length).toBeGreaterThanOrEqual(2);
  });

  it("shows the demo reset path and says the application has no global reset", async () => {
    renderRuntime(<OverviewPage />, { path: "/", backend: { routes: served } });
    expect(await within(journey()).findByText(/scripts\/demo\/reset\.sh --yes/)).toBeInTheDocument();
    expect(within(journey()).getByText(/no global reset/)).toBeInTheDocument();
  });
});
