import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { envelope, json, makeRun, page, renderRuntime, RUN_ID } from "../../testing/runtimeFixtures";
import ContextPage from "./index";
import { parseContext } from "./contextModel";

const build = {
  id: "b1",
  step_id: "s1",
  built_at: "2025-01-01T10:00:00Z",
  prompt: "RAW PROMPT TEXT MUST NOT APPEAR",
  messages: [{ role: "user", content: "RAW MESSAGE" }],
  budget_ledger: {
    context_limit: 8192,
    output_reserve: 2048,
    safety_margin: 410,
    allocation: { instructions: 1024, evidence: 2048, history: 1024 },
  },
  usage: {
    estimated_input_tokens: { value: 4000, state: "ESTIMATED" },
    input_tokens: { value: null, state: "UNKNOWN" },
    output_tokens: { value: 120, state: "ACTUAL" },
  },
  allowed_capability_set: [{ capability_key: "crm.read", capability_version: 3 }],
  facts: [
    { key: "invoice.total", revision: 4, provenance: { source_type: "CONNECTOR", artifact_id: "99999999-9999-4999-8999-999999999999" } },
    { key: "invoice.old", revision: 2, superseded: true },
  ],
  dependency_vector: { policy_version: 12, grants_version: 3 },
  retrieval: [{ source: "crm", decision: "included", reason: "relevant" }],
  compaction: [{ kind: "history", reason: "over budget" }],
  sanitization: { masked_fields: 3 },
  truncation: [{ source: "evidence", reason: "rows" }],
  invalidations: [{ reason: "fact superseded" }],
};

const route = { path: `/runs/${RUN_ID}/context`, route: "/runs/:id/context" };
const ctx = (body: unknown) => ({ routes: { [`GET /v1/runs/${RUN_ID}/context`]: () => json(body) } });

describe("Context Inspector", () => {
  it("shows loading, then real fields with estimated and actual separated and unknown as UNKNOWN", async () => {
    const { container } = renderRuntime(<ContextPage />, { ...route, backend: ctx(build) });
    expect(screen.getByText("Loading Context")).toBeInTheDocument();
    expect(await screen.findByText("Budget composition")).toBeInTheDocument();
    expect(within(screen.getByRole("table", { name: "Token budget by section" })).getByText("evidence")).toBeInTheDocument();
    expect(screen.getByText("Input, estimated").nextSibling).toHaveTextContent("4,000 (estimated)");
    expect(screen.getByText("Input, actual").nextSibling).toHaveTextContent("UNKNOWN");
    expect(screen.getByText("Output, actual").nextSibling).toHaveTextContent("120 (actual)");
    expect(screen.getByText("Output, estimated").nextSibling).toHaveTextContent("UNKNOWN");
    expect(screen.getByText(/Reduction versus baseline: Not measured/)).toBeInTheDocument();
    expect(screen.getByText("crm.read v3")).toBeInTheDocument();
    expect(screen.getByText("Superseded")).toBeInTheDocument();
    expect(screen.getByText("fact superseded")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "CONNECTOR" })).toHaveAttribute("href", "/v1/artifacts/99999999-9999-4999-8999-999999999999?download=true");
    expect(container.innerHTML).not.toContain("RAW PROMPT");
    expect(container.innerHTML).not.toContain("RAW MESSAGE");
  });

  it("never shows a reduction that was not measured and shows no invented savings", async () => {
    renderRuntime(<ContextPage />, { ...route, backend: ctx({ ...build, baseline: { measured: false, reduction: "62%" } }) });
    await screen.findByText("Budget composition");
    expect(screen.queryByText(/62%/)).toBeNull();
  });

  it("shows a measured reduction with its definition", async () => {
    renderRuntime(<ContextPage />, { ...route, backend: ctx({ ...build, baseline: { measured: true, reduction: "20%", definition: "uncompressed rows" } }) });
    expect(await screen.findByText(/20%.*uncompressed rows/)).toBeInTheDocument();
  });

  it("shows an empty state, not zeros, when nothing was built", async () => {
    renderRuntime(<ContextPage />, { ...route, backend: ctx({}) });
    expect(await screen.findByText(/No context has been built/)).toBeInTheDocument();
  });

  it("shows stored deterministic provenance when no model context exists", async () => {
    const input = "99999999-9999-4999-8999-999999999999";
    const report = "88888888-8888-4888-8888-888888888888";
    renderRuntime(<ContextPage />, { path: `/runs/${RUN_ID}/context`, route: "/runs/:id/context", backend: {
      routes: {
        [`GET /v1/runs/${RUN_ID}/context`]: () => json({ run_id: RUN_ID, step_id: null, envelopes: [] }),
        [`GET /v1/runs/${RUN_ID}/artifacts`]: () => json(page([{ id: report, name: "comparison.report.json" }])),
        [`GET /v1/artifacts/${report}`]: () => json({
          report: { outcome: "AGREEMENT" },
          input_artifacts: { settlement: { artifact_id: input, sha256: "a".repeat(64) } },
        }),
      },
    } });
    const provenance = await screen.findByRole("region", { name: "Deterministic input provenance" });
    expect(within(provenance).getByRole("link", { name: "settlement" }))
      .toHaveAttribute("href", `/v1/artifacts/${input}?download=true`);
    expect(screen.getByText(/Token usage is unknown/)).toBeInTheDocument();
    expect(screen.queryByText("Estimated and actual tokens")).toBeNull();
  });

  it("shows API-047 envelopes, citation references, revisions and per-call usage", async () => {
    const envelope = {
      envelope_id: "latest", estimated_input_tokens: 208, input_tokens: { state: "UNKNOWN", value: null },
      dependency_vector_hash: "f".repeat(64), dependency_revisions: [{ dep_type: "policy", dep_id: "read", revision_no: 4 }],
      budget: { granted: { EVIDENCE: 320 } }, fact_revisions: [{ entity_id: "fact-1", revision_no: 2, provenance_ref: "citation-1" }],
      sanitization: { masked_fields: 3 }, notes: [{ kind: "RETRIEVAL", code: "lookup", detail: "shown 2 of 2" }],
      model_calls: [{ id: "call-1", outcome: "FAILED", failure_code: "MODEL_UNAVAILABLE", usage: {
        input_tokens: { state: "ACTUAL", value: 70 }, output_tokens: { state: "UNKNOWN", value: null },
      } }],
    };
    renderRuntime(<ContextPage />, { ...route, backend: ctx({ run_id: RUN_ID, envelopes: [
      envelope, { ...envelope, envelope_id: "older", estimated_input_tokens: 180 },
    ] }) });
    expect(await screen.findByText("208")).toBeInTheDocument();
    expect(screen.queryByText("180")).toBeNull();
    expect(screen.getByText("policy read").nextSibling).toHaveTextContent("4");
    expect(screen.getByText("masked_fields").nextSibling).toHaveTextContent("3");
    expect(screen.getByText("citation-1").closest("a")).toBeNull();
    expect(screen.getByText("lookup")).toHaveTextContent("shown 2 of 2");
    const call = within(screen.getByRole("table", { name: "Token usage by model call" }));
    expect(call.getByText("FAILED (MODEL_UNAVAILABLE)")).toBeInTheDocument();
    expect(call.getByText("70")).toBeInTheDocument();
    expect(call.getByText("UNKNOWN")).toBeInTheDocument();
  });

  it("shows denied, error and unavailable states", async () => {
    const denied = renderRuntime(<ContextPage />, { ...route, backend: { routes: { [`GET /v1/runs/${RUN_ID}/context`]: () => envelope("FORBIDDEN", 403) } } });
    expect(await screen.findByText("You do not have permission to view or change this.")).toBeInTheDocument();
    denied.unmount();
    const err = renderRuntime(<ContextPage />, { ...route, backend: { routes: { [`GET /v1/runs/${RUN_ID}/context`]: () => envelope("INTERNAL", 500) } } });
    expect(await screen.findByText("Something went wrong")).toBeInTheDocument();
    err.unmount();
    renderRuntime(<ContextPage />, route);
    expect(await screen.findByTestId("unavailable")).toBeInTheDocument();
  });

  it("lists real runs when opened without a run", async () => {
    renderRuntime(<ContextPage />, { path: "/context", route: "/context", backend: { routes: { "GET /v1/runs": () => json(page([makeRun()])) } } });
    expect(await screen.findByRole("link", { name: RUN_ID })).toHaveAttribute("href", `/runs/${RUN_ID}/context`);
  });
});

describe("parseContext", () => {
  it("ignores unrecognised shapes", () => {
    expect(parseContext(null)).toEqual([]);
    expect(parseContext([])).toEqual([]);
    expect(parseContext({ items: [] })).toEqual([]);
  });
  it("does not turn a malformed count into zero", () => {
    const [b] = parseContext({ usage: { input_tokens: { value: "7", state: "ACTUAL" } } });
    expect(b?.actualInput).toEqual({ value: null, state: "UNKNOWN" });
  });
});
