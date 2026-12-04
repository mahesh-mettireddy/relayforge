import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { json, makeRun, page, renderRuntime, RUN_ID } from "../../testing/runtimeFixtures";
import RunsPage from "./index";
import { parseComparison, parseShadowAdvisory, sumDecimals, totalDifference } from "./shadowModel";

const REPORT_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const CANDIDATE_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const ADVISORY_ID = "cccccccc-cccc-4ccc-8ccc-cccccccccccc";
const CONTENT_HASH = "a".repeat(64);
const artifact = (id: string, name: string) => ({ id, original_name: name, content_type: "application/json", byte_size: 10 });
const report = {
  report: {
    outcome: "DISAGREEMENT",
    content_sha256: CONTENT_HASH,
    reason_codes: [],
    compared_keys: 197,
    agreed_keys: 190,
    snapshot: { same_snapshot: true },
    write_capabilities_registered: 0,
    baseline_counts: { amount_mismatch: 3, matched: 190 },
    candidate_counts: { amount_mismatch: 3, currency_mismatch: 1, matched: 190 },
    disagreements: [{ key: "SYN-T-000007", reason: "CATEGORY_DIFFERS", baseline: "matched", candidate: "currency_mismatch" }],
  },
};
const advisory = {
  kind: "shadow_explanation", advisory: true, changes_outcome: false, deterministic_outcome: "DISAGREEMENT",
  report_content_sha256: CONTENT_HASH, explanation: "Review the currency discrepancy before considering a follow-up.",
};
const candidate = {
  result: {
    entries: [
      { key: "A", category: "amount_mismatch", difference: "168400.02" },
      { key: "B", category: "amount_mismatch", difference: "-0.02" },
      { key: "C", category: "matched", difference: "0" },
    ],
  },
};

describe("shadow comparison model", () => {
  it("adds decimal strings exactly", () => {
    expect(sumDecimals(["168400.02", "-0.02"])).toBe("168400.00");
    expect(sumDecimals(["0.1", "0.2"])).toBe("0.3");
    expect(sumDecimals(["5", "-7"])).toBe("-2");
    expect(sumDecimals([])).toBe("0");
    expect(sumDecimals(["1e3"])).toBeUndefined();
  });

  it("totals only the amount mismatches and reports a missing value as unknown", () => {
    expect(totalDifference(JSON.stringify(candidate))).toBe("168400.00");
    expect(totalDifference(undefined)).toBeUndefined();
    expect(totalDifference(JSON.stringify({ result: {} }))).toBeUndefined();
    expect(totalDifference(JSON.stringify({ result: { entries: [{ category: "amount_mismatch", difference: 5 }] } }))).toBeUndefined();
  });

  it("refuses a document that is not a report", () => {
    expect(parseComparison("not json")).toBeUndefined();
    expect(parseComparison(JSON.stringify({ report: { outcome: "MAYBE" } }))).toBeUndefined();
    expect(parseComparison(JSON.stringify(report))?.disagreements).toHaveLength(1);
  });

  it("refuses advisories from a different comparison or which claim to change the result", () => {
    const view = parseComparison(JSON.stringify(report))!;
    expect(parseShadowAdvisory(JSON.stringify({ ...advisory, report_content_sha256: "b".repeat(64) }), view)).toBeUndefined();
    expect(parseShadowAdvisory(JSON.stringify({ ...advisory, changes_outcome: true }), view)).toBeUndefined();
  });
});

describe("Run Explorer shadow comparison", () => {
  const routes = (items: unknown[]) => ({
    [`GET /v1/runs/${RUN_ID}`]: () => json(makeRun({ mode: "shadow" })),
    [`GET /v1/runs/${RUN_ID}/actions`]: () => json(page([])),
    [`GET /v1/runs/${RUN_ID}/commands`]: () => json(page([])),
    [`GET /v1/runs/${RUN_ID}/artifacts`]: () => json(page(items)),
    [`GET /v1/artifacts/${REPORT_ID}`]: () => new Response(JSON.stringify(report), { status: 200, headers: { "content-type": "application/json" } }),
    [`GET /v1/artifacts/${CANDIDATE_ID}`]: () => new Response(JSON.stringify(candidate), { status: 200, headers: { "content-type": "application/json" } }),
    [`GET /v1/artifacts/${ADVISORY_ID}`]: () => json(advisory),
  });

  it("shows outcome, counts, the exact total difference and the honest AI explanation label", async () => {
    renderRuntime(<RunsPage />, {
      path: `/runs/${RUN_ID}`,
      route: "/runs/:id",
      backend: { routes: routes([artifact(REPORT_ID, "comparison.report.json"), artifact(CANDIDATE_ID, "candidate.json")]) },
    });
    await userEvent.setup().click(await screen.findByRole("tab", { name: "Shadow comparison" }));
    const panel = await screen.findByTestId("shadow-comparison");
    expect(within(panel).getByText("DISAGREEMENT")).toBeInTheDocument();
    expect(within(panel).getByText("197")).toBeInTheDocument();
    expect(await within(panel).findByText("168400.00")).toBeInTheDocument();
    expect(within(panel).getByText("SYN-T-000007")).toBeInTheDocument();
    expect(within(panel).getByText("CATEGORY_DIFFERS")).toBeInTheDocument();
    expect(screen.getByText(/MODEL_UNAVAILABLE/)).toBeInTheDocument();
    expect(within(panel).getByRole("table", { name: "Counts by category" })).toBeInTheDocument();
  });

  it("shows the stored, report-bound advisory separately from the comparison", async () => {
    renderRuntime(<RunsPage />, {
      path: `/runs/${RUN_ID}`, route: "/runs/:id",
      backend: { routes: routes([
        artifact(REPORT_ID, "comparison.report.json"),
        { ...artifact(ADVISORY_ID, `shadow-explanation-${CONTENT_HASH.slice(0, 16)}.json`),
          kind: "REPORT", state: "ACTIVE", source_run_id: RUN_ID },
      ]) },
    });
    await userEvent.setup().click(await screen.findByRole("tab", { name: "Shadow comparison" }));
    const region = await screen.findByRole("region", { name: "AI advisory" });
    expect(await within(region).findByText(advisory.explanation)).toBeInTheDocument();
    expect(within(screen.getByTestId("shadow-comparison")).getByText("DISAGREEMENT")).toBeInTheDocument();
  });

  it("labels both sides, flags currency mismatches in text, and states the ledger is unchanged only from the report", async () => {
    renderRuntime(<RunsPage />, {
      path: `/runs/${RUN_ID}`, route: "/runs/:id",
      backend: { routes: routes([artifact(REPORT_ID, "comparison.report.json")]) },
    });
    await userEvent.setup().click(await screen.findByRole("tab", { name: "Shadow comparison" }));
    const panel = await screen.findByTestId("shadow-comparison");
    expect(within(panel).getAllByText("Legacy baseline (existing process)").length).toBeGreaterThan(0);
    expect(within(panel).getAllByText("RelayForge candidate").length).toBeGreaterThan(0);
    expect(within(panel).getByTestId("currency-alert")).toHaveTextContent("1 record has a currency mismatch");
    expect(within(panel).getAllByText("Currency mismatch").length).toBeGreaterThan(0);
    expect(await within(panel).findByText("Original ledger unchanged: shadow mode, 0 writes")).toBeInTheDocument();
  });

  it("makes no ledger claim when the report does not say zero writes", async () => {
    const noWrites = { report: { ...report.report, write_capabilities_registered: 2 } };
    const r = routes([artifact(REPORT_ID, "comparison.report.json")]);
    r[`GET /v1/artifacts/${REPORT_ID}`] = () => new Response(JSON.stringify(noWrites), { status: 200, headers: { "content-type": "application/json" } });
    renderRuntime(<RunsPage />, { path: `/runs/${RUN_ID}`, route: "/runs/:id", backend: { routes: r } });
    await userEvent.setup().click(await screen.findByRole("tab", { name: "Shadow comparison" }));
    await screen.findByTestId("shadow-comparison");
    expect(screen.queryByTestId("ledger-unchanged")).toBeNull();
  });

  it("says plainly when the run persisted no report", async () => {
    renderRuntime(<RunsPage />, { path: `/runs/${RUN_ID}`, route: "/runs/:id", backend: { routes: routes([]) } });
    await userEvent.setup().click(await screen.findByRole("tab", { name: "Shadow comparison" }));
    expect(await screen.findByText(/persisted no comparison report/)).toBeInTheDocument();
  });
});
