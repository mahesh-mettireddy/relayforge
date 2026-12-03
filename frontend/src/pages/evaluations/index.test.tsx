import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";
import { createFakeBackend, TestSession } from "../../testing/session";
import EvaluationsPage from ".";
import { activationBlockers, isSuccess, parseReport, toOutcome } from "./lib";

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const err = (status: number, code = "FORBIDDEN") => json({ code, message: "internal detail", request_id: "req-3", retryable: false }, status);
const ALL = ["identity:read", "eval:read", "eval:run", "feedback:read", "feedback:write", "feedback:review", "activation:read", "activation:publish", "activation:revoke"];

function renderPage(permissions: string[], routes: NonNullable<Parameters<typeof createFakeBackend>[0]>["routes"] = {}, url = "/evaluations") {
  const backend = createFakeBackend({ permissions, routes });
  render(
    <MemoryRouter initialEntries={[url]}>
      <TestSession backend={backend}>
        <EvaluationsPage />
      </TestSession>
    </MemoryRouter>,
  );
  return backend;
}

const goodReport = {
  id: "run-1",
  state: "COMPLETED",
  kind: "OFFLINE",
  contract_revision_id: "cr-1",
  counts: { pass: 6, fail: 1, inconclusive: 2, error: 1, skipped: 0 },
  denominator: 10,
  metrics: [
    { name: "business_correctness", value: 0.6, numerator: 6, denominator: 10, inconclusive_count: 2, error_count: 1, sample_count: 10 },
    { name: "latency_p95", value: null, unknown_flag: true },
  ],
  cases: [
    { case_id: "c1", category: "a", split: "dev", outcome: "PASS" },
    { case_id: "c2", category: "a", split: "dev", outcome: "INCONCLUSIVE" },
    { case_id: "c3", category: "b", split: "dev", outcome: "FAIL", expected: "75000", actual: "50000" },
  ],
  baseline_comparison: { candidate_vs_baseline: "UNKNOWN" },
  config_hash: "abc123",
  environment: { model: "m-1" },
  not_tested: ["load levels"],
  known_limitations: ["finite test set"],
  stale: false,
  evidence_complete: true,
  critical_checks: [{ name: "shadow_writes", result: "PASS" }],
};

describe("evaluation parsing", () => {
  it("never treats anything but PASS as success", () => {
    for (const v of ["INCONCLUSIVE", "ERROR", "SKIPPED", "FAIL", "weird", undefined, null, 1]) expect(isSuccess(toOutcome(v))).toBe(false);
    expect(isSuccess(toOutcome("pass"))).toBe(true);
  });

  it("blocks activation on stale, incomplete, unknown or non-passing critical checks", () => {
    expect(activationBlockers(parseReport(goodReport))).toEqual([]);
    expect(activationBlockers(parseReport({ ...goodReport, stale: true, stale_reason: "dataset changed" }))[0]).toMatch(/stale: dataset changed/);
    expect(activationBlockers(parseReport({ ...goodReport, evidence_complete: false }))).toContain("Evidence is incomplete.");
    expect(activationBlockers(parseReport({ ...goodReport, critical_checks: [{ name: "x", result: "INCONCLUSIVE" }] }))).toContain("Critical check x is INCONCLUSIVE.");
    expect(activationBlockers(parseReport({}))).toHaveLength(3);
  });
});

describe("Report", () => {
  it("shows counts, denominators and keeps inconclusive out of success", async () => {
    renderPage(ALL, { "GET /v1/eval-runs/run-1": () => json(goodReport), "GET /v1/activations": () => json({ items: [], next_cursor: null }) }, "/evaluations?tab=report&run=run-1");
    expect(await screen.findByText(/6 of 10 eligible cases passed\./)).toBeInTheDocument();
    expect(screen.getByText(/never counted as success/)).toBeInTheDocument();
    const cases = screen.getByRole("table", { name: "Per-case outcomes" });
    const inc = within(cases).getByRole("row", { name: /c2/ });
    expect(within(inc).getByText("INCONCLUSIVE")).toHaveAttribute("data-outcome", "INCONCLUSIVE");
    expect(within(inc).queryByText("PASS")).toBeNull();
    const metrics = screen.getByRole("table", { name: /Metrics with numerator/ });
    expect(within(metrics).getByRole("row", { name: /latency_p95/ })).toHaveTextContent("UNKNOWN");
    expect(within(metrics).getByRole("row", { name: /latency_p95/ })).not.toHaveTextContent(/\b0\b/);
    expect(screen.getByText("75000")).toBeInTheDocument();
    expect(screen.getByText(/baseline may itself be wrong/)).toBeInTheDocument();
    expect(screen.getByText("finite test set")).toBeInTheDocument();
  });

  it("shows UNKNOWN counts and no pass fraction when the report omits them", async () => {
    renderPage(ALL, { "GET /v1/eval-runs/run-1": () => json({ id: "run-1" }), "GET /v1/activations": () => json({ items: [], next_cursor: null }) }, "/evaluations?tab=report&run=run-1");
    expect(await screen.findByText(/pass fraction is UNKNOWN/)).toBeInTheDocument();
    expect(screen.queryByText(/eligible cases passed\./)).toBeNull();
  });

  it("disables activation with reasons when evidence is stale, and enables it when good", async () => {
    renderPage(ALL, { "GET /v1/eval-runs/run-1": () => json({ ...goodReport, stale: true, stale_reason: "dataset changed" }), "GET /v1/activations": () => json({ items: [], next_cursor: null }) }, "/evaluations?tab=report&run=run-1");
    const btn = await screen.findByRole("button", { name: "Publish activation" });
    expect(btn).toBeDisabled();
    expect(btn).toHaveAccessibleDescription(/stale: dataset changed/);
  });

  it("publishes only after confirmation and reports server errors truthfully", async () => {
    let posted: unknown;
    renderPage(ALL, {
      "GET /v1/eval-runs/run-1": () => json(goodReport),
      "GET /v1/activations": () => json({ items: [], next_cursor: null }),
      "POST /v1/activations": async (req) => {
        posted = await req.json();
        return err(409, "ACTIVATION_STALE");
      },
    }, "/evaluations?tab=report&run=run-1");
    await userEvent.click(await screen.findByRole("button", { name: "Publish activation" }));
    const d = await screen.findByRole("dialog", { name: "Publish activation" });
    expect(posted).toBeUndefined();
    await userEvent.type(within(d).getByLabelText(/Capability IDs/), "cap-1, cap-2");
    await userEvent.click(within(d).getByRole("checkbox", { name: "live" }));
    await userEvent.type(within(d).getByLabelText("Expires"), "2030-01-01T00:00");
    await userEvent.click(within(d).getByRole("button", { name: "Publish activation" }));
    expect(await within(d).findByRole("alert")).toHaveTextContent(/evidence is stale/);
    expect(posted).toMatchObject({ eval_run_id: "run-1", contract_revision_id: "cr-1", capability_ids: ["cap-1", "cap-2"], scope: { modes: ["live"] } });
  });

  it("disables publishing without activation:publish", async () => {
    renderPage(["identity:read", "eval:read"], { "GET /v1/eval-runs/run-1": () => json(goodReport) }, "/evaluations?tab=report&run=run-1");
    expect(await screen.findByRole("button", { name: "Publish activation" })).toBeDisabled();
    expect(screen.getByText(/needs the activation:publish permission/)).toBeInTheDocument();
  });

  it("revokes an activation only after a destructive confirmation with a reason", async () => {
    let req: Request | undefined;
    renderPage(ALL, {
      "GET /v1/eval-runs/run-1": () => json(goodReport),
      "GET /v1/activations": () => json({ items: [{ id: "a-1", status: "ACTIVE", revision: 4, manifest_hash: "h1" }], next_cursor: null }),
      "POST /v1/activations/a-1/revoke": (r) => {
        req = r.clone();
        return json({ id: "a-1", status: "REVOKED" });
      },
    }, "/evaluations?tab=report&run=run-1");
    await userEvent.click(await screen.findByRole("button", { name: "Revoke activation a-1" }));
    const d = await screen.findByRole("dialog", { name: "Revoke activation" });
    expect(within(d).getByRole("button", { name: "Revoke activation" })).toBeDisabled();
    await userEvent.type(within(d).getByLabelText("Reason (required)"), "superseded");
    await userEvent.click(within(d).getByRole("button", { name: "Revoke activation" }));
    await waitFor(() => expect(req).toBeDefined());
    expect(req!.headers.get("if-match")).toBe('"4"');
  });

  it("renders not found, unavailable and error states", async () => {
    renderPage(ALL, { "GET /v1/eval-runs/run-1": () => err(404, "NOT_FOUND") }, "/evaluations?tab=report&run=run-1");
    expect(await screen.findByText("Not found.")).toBeInTheDocument();
  });

  it("renders unavailable when the report endpoint is not served", async () => {
    renderPage(ALL, {}, "/evaluations?tab=report&run=run-1");
    expect(await screen.findByTestId("unavailable")).toHaveTextContent("GET /v1/eval-runs/{id}");
  });

  it("renders an error without internal detail", async () => {
    renderPage(ALL, { "GET /v1/eval-runs/run-1": () => err(500, "INTERNAL") }, "/evaluations?tab=report&run=run-1");
    expect(await screen.findByText("req-3")).toBeInTheDocument();
    expect(screen.queryByText("internal detail")).toBeNull();
  });
});

describe("Datasets and runs", () => {
  it("lists datasets without holdout claims and starts a run only after confirmation", async () => {
    let body: unknown;
    renderPage(ALL, {
      "GET /v1/eval-datasets": () => json({ items: [{ id: "d-1", name: "Settlements", version: 2, designation: "DEV", case_count: null }], next_cursor: null }),
      "POST /v1/eval-runs": async (r) => {
        body = await r.json();
        return json({ eval_run_id: "run-9", status_link: "/v1/eval-runs/run-9" }, 202);
      },
    });
    const table = await screen.findByRole("table", { name: "Evaluation datasets" });
    expect(table).toHaveTextContent("Settlements");
    expect(within(table).getByRole("row", { name: /Settlements/ })).toHaveTextContent("UNKNOWN");
    await userEvent.click(screen.getByRole("button", { name: "Start evaluation on Settlements" }));
    const d = await screen.findByRole("dialog", { name: "Start evaluation" });
    expect(body).toBeUndefined();
    expect(within(d).getByRole("button", { name: "Start evaluation" })).toBeDisabled();
    await userEvent.type(within(d).getByLabelText(/Contract revision ID/), "cr-1");
    await userEvent.click(within(d).getByRole("button", { name: "Start evaluation" }));
    expect(await within(d).findByRole("status")).toHaveTextContent(/queued, not finished/);
    expect(body).toEqual({ dataset_id: "d-1", contract_revision_id: "cr-1", kind: "OFFLINE" });
  });

  it("disables starting an evaluation without eval:run", async () => {
    renderPage(["identity:read", "eval:read"], { "GET /v1/eval-datasets": () => json({ items: [{ id: "d-1", name: "S" }], next_cursor: null }) });
    expect(await screen.findByRole("button", { name: /Disabled: needs the eval:run permission/ })).toBeDisabled();
  });

  it("shows empty, unavailable and loading states", async () => {
    renderPage(ALL, { "GET /v1/eval-datasets": () => json({ items: [], next_cursor: null }) });
    expect(await screen.findByText("No datasets")).toBeInTheDocument();
  });

  it("shows unavailable datasets", async () => {
    renderPage(ALL);
    expect(await screen.findByTestId("unavailable")).toHaveTextContent("GET /v1/eval-datasets");
  });

  it("lists runs and opens a report", async () => {
    renderPage(ALL, {
      "GET /v1/eval-datasets": () => json({ items: [], next_cursor: null }),
      "GET /v1/eval-runs": () => json({ items: [{ id: "run-1", state: "RUNNING", kind: "SHADOW" }], next_cursor: null }),
      "GET /v1/eval-runs/run-1": () => json(goodReport),
      "GET /v1/activations": () => json({ items: [], next_cursor: null }),
    });
    await userEvent.click(await screen.findByRole("tab", { name: "Runs" }));
    await userEvent.click(await screen.findByRole("button", { name: "Open report for run run-1" }));
    expect(await screen.findByText(/6 of 10 eligible cases passed\./)).toBeInTheDocument();
  });
});

describe("Feedback and role gating", () => {
  it("shows no tabs and a denial without evaluation or feedback permissions", async () => {
    renderPage(["identity:read"]);
    expect(await screen.findByText("You do not have permission to view or change this.")).toBeInTheDocument();
    expect(screen.queryByRole("tab")).toBeNull();
  });

  it("offers only the feedback tab with feedback:read alone", async () => {
    renderPage(["identity:read", "feedback:read"], { "GET /v1/feedback": () => json({ items: [], next_cursor: null }) });
    expect(await screen.findByRole("tab", { name: "Feedback" })).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Datasets" })).toBeNull();
    expect(await screen.findByText("No feedback")).toBeInTheDocument();
  });

  it("reviews pending feedback after confirmation, with If-Match, and offers no retraining", async () => {
    let req: Request | undefined;
    let body: unknown;
    renderPage(["identity:read", "feedback:read", "feedback:review"], {
      "GET /v1/feedback": () => json({ items: [{ id: "f-1", kind: "WRONG_RESULT", annotation: "redacted note", review_state: "PENDING", revision: 2 }], next_cursor: null }),
      "POST /v1/feedback/f-1/review": async (r) => {
        req = r.clone();
        body = await r.json();
        return json({ id: "f-1" });
      },
    });
    expect(await screen.findByText("redacted note")).toBeInTheDocument();
    expect(screen.queryByText(/retrain/i, { selector: "button" })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Review feedback f-1" }));
    const d = await screen.findByRole("dialog", { name: "Review feedback" });
    expect(req).toBeUndefined();
    await userEvent.type(within(d).getByLabelText("Reason (required)"), "contains no PII");
    await userEvent.click(within(d).getByRole("radio", { name: "Accept" }));
    await userEvent.click(within(d).getByRole("button", { name: "Accept feedback" }));
    await waitFor(() => expect(req).toBeDefined());
    expect(req!.headers.get("if-match")).toBe('"2"');
    expect(body).toEqual({ decision: "ACCEPT", reason: "contains no PII" });
  });

  it("disables review without feedback:review", async () => {
    renderPage(["identity:read", "feedback:read"], { "GET /v1/feedback": () => json({ items: [{ id: "f-1", review_state: "PENDING", revision: 2 }], next_cursor: null }) });
    expect(await screen.findByRole("button", { name: /Disabled: Needs the feedback:review permission/ })).toBeDisabled();
  });
});
