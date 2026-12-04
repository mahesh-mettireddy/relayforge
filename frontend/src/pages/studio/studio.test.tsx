import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { errorEnvelope, json, page, renderPage } from "../../testing/configPages";
import StudioPage from "./index";

const READ = ["identity:read", "contract:read", "capability:read", "profile:read", "policy:read", "privacy:read", "activation:read"];
const WRITE = [...READ, "contract:write", "contract:publish", "run:create"];

const act = (o: Record<string, unknown> = {}) => ({ id: "ac-1", effective_status: "ACTIVE", contract_revision_id: "rev-p", expires_at: "2999-01-01T00:00:00Z", stale_reason: null, capability_ids: [], ...o });
type Routes = Record<string, (r: Request) => Response | Promise<Response>>;
const PV = "11111111-1111-4111-8111-111111111111";
const MP = "22222222-2222-4222-8222-222222222222";
const PO = "33333333-3333-4333-8333-333333333333";
const PR = "44444444-4444-4444-8444-444444444444";
const CAP = "55555555-5555-4555-8555-555555555555";
const draftRev = {
  id: "rev-d", revision_no: 3, state: "DRAFT", revision: 5, content_hash: "h".repeat(64),
  input_schema: { type: "object" }, output_schema: {}, business_assertions: {}, budgets: { TOKENS: 1000 }, default_mode: "shadow",
  approval_policy: {}, evaluation_requirements: {}, step_graph: {}, capability_ids: [CAP],
  prompt_version_id: PV, model_profile_id: MP, policy_version_id: PO, privacy_version_id: PR,
};

function detail(permissions: string[], routes: Routes = {}, draft: Record<string, unknown> = draftRev, releaseProfile?: "l1-shadow") {
  return renderPage(<StudioPage />, {
    path: "/workflows/c-1",
    route: "/workflows/:id",
    backend: {
      permissions,
      releaseProfile,
      routes: {
        "GET /v1/contracts/c-1/revisions": () => json(page([{ id: "rev-d", revision_no: 3, state: "DRAFT" }, { id: "rev-p", revision_no: 2, state: "PUBLISHED", content_hash: "p".repeat(64) }])),
        "GET /v1/contracts/c-1/revisions/rev-d": () => json(draft, 200, { etag: `"${String(draft.revision)}"` }),
        "GET /v1/capabilities": () => json(page([{ id: "cap-1", capability_key: "orders.read", effect_class: "READ", validation_state: "VALIDATED" }, { id: "cap-2", capability_key: "orders.update", effect_class: "WRITE" }])),
        "GET /v1/prompt-versions": () => json(page([{ id: PV, name: "triage", version_no: 4, lifecycle: "APPROVED" }])),
        "GET /v1/model-profiles": () => json(page([])),
        "GET /v1/policies": () => json(page([])),
        "GET /v1/privacy-policies": () => json(page([])),
        "GET /v1/activations": () => json(page([])),
        ...routes,
      },
    },
  });
}

describe("Workflow Studio list", () => {
  it("is denied without contract:read and calls nothing", async () => {
    const { backend } = renderPage(<StudioPage />, { path: "/workflows", route: "/workflows", backend: { permissions: ["identity:read"] } });
    expect(await screen.findByText(/do not have permission/i)).toBeInTheDocument();
    expect(backend.calls.some((c) => c.url.includes("/v1/contracts"))).toBe(false);
  });

  it("shows loading, rows, a search request and hides create without contract:write", async () => {
    const user = userEvent.setup();
    const { backend } = renderPage(<StudioPage />, {
      path: "/workflows",
      route: "/workflows",
      backend: { permissions: READ, routes: { "GET /v1/contracts": async () => (await new Promise((r) => setTimeout(r, 40)), json(page([{ id: "c-1", name: "invoice-triage", latest_published_revision_id: "rev-p" }]))) } },
    });
    expect(await screen.findByText("Loading Contracts")).toBeInTheDocument();
    expect(await screen.findByRole("link", { name: "invoice-triage" })).toBeInTheDocument();
    expect(screen.getByText(/Creating a contract needs contract:write/)).toBeInTheDocument();
    await user.type(screen.getByLabelText("Search contracts"), "inv");
    await user.click(screen.getByRole("button", { name: "Search" }));
    await waitFor(() => expect(backend.calls.some((c) => c.url.includes("q=inv"))).toBe(true));
  });

  it("renders empty, unavailable and error states", async () => {
    const empty = renderPage(<StudioPage />, { path: "/workflows", route: "/workflows", backend: { permissions: READ, routes: { "GET /v1/contracts": () => json(page([])) } } });
    expect(await screen.findByText("No contracts")).toBeInTheDocument();
    empty.unmount();
    const un = renderPage(<StudioPage />, { path: "/workflows", route: "/workflows", backend: { permissions: READ, routes: { "GET /v1/contracts": () => json({}, 501) } } });
    expect(await screen.findByTestId("unavailable")).toBeInTheDocument();
    un.unmount();
    renderPage(<StudioPage />, { path: "/workflows", route: "/workflows", backend: { permissions: READ, routes: { "GET /v1/contracts": () => errorEnvelope("INTERNAL_ERROR", 500) } } });
    expect(await screen.findByText("Something went wrong")).toBeInTheDocument();
  });

  it("creates a contract with the full draft the contract requires and nothing invented", async () => {
    const user = userEvent.setup();
    const bodies: unknown[] = [];
    renderPage(<StudioPage />, {
      path: "/workflows",
      route: "/workflows",
      extraRoutes: ["/workflows/:id"],
      backend: {
        permissions: WRITE,
        routes: {
          "GET /v1/contracts": () => json(page([])),
          "GET /v1/prompt-versions": () => json(page([{ id: PV, name: "triage", version_no: 4, lifecycle: "APPROVED" }])),
          "GET /v1/model-profiles": () => json(page([{ id: MP, name: "extractor", version_no: 2, lifecycle: "APPROVED" }])),
          "GET /v1/policies": () => json(page([{ id: PO, name: "default", version_no: 1, lifecycle: "APPROVED" }])),
          "GET /v1/privacy-policies": () => json(page([{ id: PR, name: "pii", version_no: 1, lifecycle: "APPROVED" }])),
          "POST /v1/contracts": async (r) => {
            bodies.push(await r.clone().json());
            return json({ id: "c-9", name: "x" }, 201);
          },
          "GET /v1/contracts/c-9/revisions": () => json(page([])),
        },
      },
    });
    await user.click(await screen.findByRole("button", { name: "New contract" }));
    const d = await screen.findByRole("dialog", { name: "New contract" });
    await user.type(within(d).getByLabelText("Name"), "invoice-triage");
    await user.click(within(d).getByRole("button", { name: "Create contract" }));
    expect(await within(d).findByText("Select a prompt version")).toBeInTheDocument();
    expect(bodies).toHaveLength(0);
    await user.selectOptions(await within(d).findByLabelText("Prompt version"), PV);
    await user.selectOptions(within(d).getByLabelText("Model profile"), MP);
    await user.selectOptions(within(d).getByLabelText("Policy version"), PO);
    await user.selectOptions(within(d).getByLabelText("Privacy version"), PR);
    await user.click(within(d).getByRole("button", { name: "Create contract" }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toEqual({
      name: "invoice-triage",
      draft: {
        input_schema: {}, output_schema: {}, business_assertions: {}, budgets: {}, default_mode: "dry_run", approval_policy: {}, evaluation_requirements: {}, step_graph: {}, capability_ids: [],
        prompt_version_id: PV, model_profile_id: MP, policy_version_id: PO, privacy_version_id: PR,
      },
    });
  });
});

describe("Workflow Studio detail", () => {
  it("separates the editable draft from immutable published revisions", async () => {
    const user = userEvent.setup();
    detail(WRITE);
    expect(await screen.findByText("DRAFT (editable)")).toBeInTheDocument();
    await user.click(screen.getByRole("tab", { name: "Revisions" }));
    const table = await screen.findByRole("table", { name: "Contract revisions" });
    expect(within(table).getByText("PUBLISHED (immutable)")).toBeInTheDocument();
    expect(within(table).getByText("rev-d")).toBeInTheDocument();
    expect(within(table).getByText("rev-p")).toBeInTheDocument();
    expect(within(table).queryByRole("button", { name: /edit/i })).not.toBeInTheDocument();
  });

  it("shows the draft capability IDs and lists model and prompt references", async () => {
    detail(WRITE);
    expect(await screen.findByLabelText("Capability IDs (one per line)")).toHaveValue(CAP);
    expect(await screen.findByRole("option", { name: "triage v4 (APPROVED)" })).toBeInTheDocument();
  });

  it("is read-only with a reason without contract:write", async () => {
    detail(READ);
    expect(await screen.findByText(/Saving is unavailable: Your role does not include contract:write/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save draft" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Publish draft" })).toBeDisabled();
  });

  it("saves the draft with If-Match from the ETag, then shows the server read-back message", async () => {
    const user = userEvent.setup();
    const seen: { ifMatch: string | null; body: Record<string, unknown> }[] = [];
    detail(WRITE, {
      "PUT /v1/contracts/c-1/draft": async (r) => {
        seen.push({ ifMatch: r.headers.get("if-match"), body: (await r.clone().json()) as Record<string, unknown> });
        return json({ ...draftRev, revision: 6 });
      },
    });
    await user.click(await screen.findByRole("button", { name: "Save draft" }));
    await waitFor(() => expect(seen).toHaveLength(1));
    expect(seen[0]!.ifMatch).toBe('"5"');
    expect(seen[0]!.body.default_mode).toBe("shadow");
    expect(seen[0]!.body.capability_ids).toEqual([CAP]);
    expect(seen[0]!.body.prompt_version_id).toBe(PV);
    expect(seen[0]!.body.budgets).toEqual({ TOKENS: 1000 });
    expect((await screen.findByTestId("studio-notice")).textContent).toMatch(/does not publish/);
  });

  it("blocks secret-looking content in draft JSON and sends nothing", async () => {
    const user = userEvent.setup();
    const seen: unknown[] = [];
    detail(WRITE, { "PUT /v1/contracts/c-1/draft": () => (seen.push(1), json({})) });
    const field = await screen.findByLabelText("Input schema (JSON)");
    await user.clear(field);
    await user.click(field);
    await user.paste('{"api_key":"abc"}');
    await user.click(screen.getByRole("button", { name: "Save draft" }));
    expect(await screen.findByText(/must not contain secret values/i)).toBeInTheDocument();
    expect(seen).toHaveLength(0);
  });

  it("handles a revision conflict: not applied, newest draft reloaded, edits kept until discarded", async () => {
    const user = userEvent.setup();
    let server: Record<string, unknown> = draftRev;
    detail(WRITE, {
      "GET /v1/contracts/c-1/revisions/rev-d": () => json(server, 200, { etag: `"${String(server.revision)}"` }),
      "PUT /v1/contracts/c-1/draft": () => {
        server = { ...draftRev, revision: 6, default_mode: "dry_run" };
        return errorEnvelope("PRECONDITION_FAILED", 412);
      },
    });
    await screen.findByText("DRAFT (editable)");
    const mode = await screen.findByLabelText("Default mode");
    await user.selectOptions(mode, "live");
    await user.click(screen.getByRole("button", { name: "Save draft" }));
    const banner = await screen.findByTestId("studio-conflict");
    expect(banner.textContent).toMatch(/Your change was not applied/);
    expect(screen.getByTestId("change-error").textContent).toMatch(/Not applied/);
    expect(screen.queryByTestId("studio-notice")).not.toBeInTheDocument();
    await user.click(within(banner).getByRole("button", { name: /Discard my edits/ }));
    await waitFor(() => expect(screen.getByLabelText("Default mode")).toHaveValue("dry_run"));
    expect(screen.queryByTestId("studio-conflict")).not.toBeInTheDocument();
  });

  it("publishes the exact draft revision and content hash only after confirmation", async () => {
    const user = userEvent.setup();
    const seen: { ifMatch: string | null; body: unknown }[] = [];
    detail(WRITE, {
      "POST /v1/contracts/c-1/publish": async (r) => {
        seen.push({ ifMatch: r.headers.get("if-match"), body: await r.clone().json() });
        return json({}, 201);
      },
    });
    await user.click(await screen.findByRole("button", { name: "Publish draft" }));
    expect(seen).toHaveLength(0);
    const confirm = await screen.findByRole("dialog", { name: "Publish this draft?" });
    expect(confirm.textContent).toMatch(/immutable/);
    await user.click(within(confirm).getByRole("button", { name: "Publish" }));
    await waitFor(() => expect(seen).toEqual([{ ifMatch: '"5"', body: { draft_revision_id: "rev-d", expected_content_hash: "h".repeat(64) } }]));
  });

  it("shows a publish conflict as not applied", async () => {
    const user = userEvent.setup();
    detail(WRITE, { "POST /v1/contracts/c-1/publish": () => errorEnvelope("REVISION_CONFLICT", 409) });
    await user.click(await screen.findByRole("button", { name: "Publish draft" }));
    const confirm = await screen.findByRole("dialog", { name: "Publish this draft?" });
    await user.click(within(confirm).getByRole("button", { name: "Publish" }));
    expect((await screen.findByTestId("studio-conflict")).textContent).toMatch(/not applied/);
    expect(screen.queryByTestId("studio-notice")).not.toBeInTheDocument();
  });

  it("disables publish with a reason when the server reports no content hash", async () => {
    detail(WRITE, {}, { ...draftRev, content_hash: undefined });
    expect(await screen.findByText(/did not report the draft content hash/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Publish draft" })).toBeDisabled();
  });

  it("compares revisions through the diff endpoint with text markers", async () => {
    const user = userEvent.setup();
    const urls: string[] = [];
    detail(WRITE, {
      "GET /v1/contracts/c-1/diff": (r) => {
        urls.push(new URL(r.url).search);
        return json({ changes: [{ path: "budgets.max_steps", before: 5, after: 8 }] });
      },
    });
    await user.click(await screen.findByRole("tab", { name: "Compare" }));
    await user.selectOptions(screen.getByLabelText("From"), "2");
    await user.selectOptions(screen.getByLabelText("To"), "3");
    await user.click(screen.getByRole("button", { name: "Compare" }));
    const list = await screen.findByRole("list", { name: "Revision differences" });
    expect(list.textContent).toMatch(/budgets\.max_steps/);
    expect(within(list).getByText(/removed:/)).toBeInTheDocument();
    expect(within(list).getByText(/added:/)).toBeInTheDocument();
    expect(urls[0]).toBe("?from=2&to=3");
  });

  it("explains run eligibility: live needs an ACTIVE activation, dry run needs a published revision", async () => {
    const user = userEvent.setup();
    detail(WRITE);
    await user.click(await screen.findByRole("tab", { name: "Run eligibility" }));
    expect(await screen.findByText(/No ACTIVE activation covers the published revision/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Start live run" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Start dry run run" })).toBeEnabled();
  });

  it("enables live only with an ACTIVE activation for the published revision", async () => {
    const user = userEvent.setup();
    detail(WRITE, { "GET /v1/activations": () => json(page([act()])) });
    await user.click(await screen.findByRole("tab", { name: "Run eligibility" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Start live run" })).toBeEnabled());
  });

  it("honors L1 Shadow even when an existing activation is active", async () => {
    const user = userEvent.setup();
    detail(WRITE, { "GET /v1/activations": () => json(page([act()])) }, draftRev, "l1-shadow");
    await user.click(await screen.findByRole("tab", { name: "Run eligibility" }));
    expect(await screen.findByText(/Live runs are unavailable in L1 Shadow/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Start live run" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Start shadow run" })).toBeEnabled();
  });

  it("never posts a live run for an unactivated or stale workflow, even when the disabled button is clicked", async () => {
    const user = userEvent.setup();
    const posts: unknown[] = [];
    detail(WRITE, {
      "POST /v1/runs": () => (posts.push(1), json({ run_id: "r-1" }, 202)),
      "GET /v1/activations": () => json(page([act({ effective_status: "STALE", stale_reason: "prompt changed" }), act({ id: "ac-2", contract_revision_id: "rev-other" })])),
    });
    await user.click(await screen.findByRole("tab", { name: "Run eligibility" }));
    const live = await screen.findByRole("button", { name: "Start live run" });
    await screen.findByText(/No ACTIVE activation covers the published revision/);
    expect(live).toBeDisabled();
    await user.click(live);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(posts).toHaveLength(0);
  });

  it("shows a stale activation as not eligible", async () => {
    const user = userEvent.setup();
    detail(WRITE, { "GET /v1/activations": () => json(page([act({ effective_status: "STALE", stale_reason: "prompt changed" })])) });
    await user.click(await screen.findByRole("tab", { name: "Run eligibility" }));
    expect(await screen.findByText(/No ACTIVE activation/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Start live run" })).toBeDisabled();
  });

  it("blocks the run with a field message and no POST when inputs are not a JSON object", async () => {
    const user = userEvent.setup();
    const posts: unknown[] = [];
    detail(WRITE, { "POST /v1/runs": () => (posts.push(1), json({ run_id: "r-1" }, 202)) });
    await user.click(await screen.findByRole("tab", { name: "Run eligibility" }));
    await user.click(await screen.findByRole("button", { name: "Start dry run run" }));
    await user.type(screen.getByLabelText("Goal"), "triage");
    const inputs = screen.getByLabelText("Inputs (JSON)");
    await user.clear(inputs);
    await user.click(inputs);
    await user.paste("[1, 2]");
    await user.click(screen.getByRole("button", { name: "Start run" }));
    expect(await screen.findByText(/Must be a JSON object/)).toBeInTheDocument();
    expect(posts).toHaveLength(0);
  });

  it("disables live with a precise reason for an expired activation and for another revision", async () => {
    const user = userEvent.setup();
    detail(WRITE, { "GET /v1/activations": () => json(page([act({ expires_at: "2000-01-01T00:00:00Z" })])) });
    await user.click(await screen.findByRole("tab", { name: "Run eligibility" }));
    expect(await screen.findByText(/has expired/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Start live run" })).toBeDisabled();
  });

  it("disables live when activations exist only for another revision", async () => {
    const user = userEvent.setup();
    detail(WRITE, { "GET /v1/activations": () => json(page([act({ id: "ac-2", contract_revision_id: "rev-old" })])) });
    await user.click(await screen.findByRole("tab", { name: "Run eligibility" }));
    expect(await screen.findByText(/only for other revisions/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Start live run" })).toBeDisabled();
  });

  it("disables live with an explicit reason when the activation list is truncated", async () => {
    const user = userEvent.setup();
    detail(WRITE, { "GET /v1/activations": () => json(page([act()], "cursor-2")) });
    await user.click(await screen.findByRole("tab", { name: "Run eligibility" }));
    expect(await screen.findByText(/activation state is unknown/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Start live run" })).toBeDisabled();
  });

  it("does not enable live while activations are loading", async () => {
    const user = userEvent.setup();
    detail(WRITE, { "GET /v1/activations": async () => (await new Promise((r) => setTimeout(r, 80)), json(page([act()]))) });
    await user.click(await screen.findByRole("tab", { name: "Run eligibility" }));
    expect(screen.getByRole("button", { name: "Start live run" })).toBeDisabled();
    expect(screen.getByText(/Activations are still loading/)).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("button", { name: "Start live run" })).toBeEnabled());
  });

  it("shows the server's 409 admission refusal honestly and re-reads activations", async () => {
    const user = userEvent.setup();
    let activationReads = 0;
    detail(WRITE, {
      "GET /v1/activations": () => (activationReads++, json(page([act()]))),
      "POST /v1/runs": () => errorEnvelope("ACTIVATION_STALE", 409),
    });
    await user.click(await screen.findByRole("tab", { name: "Run eligibility" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Start live run" })).toBeEnabled());
    await user.click(screen.getByRole("button", { name: "Start live run" }));
    await user.type(screen.getByLabelText("Goal"), "go");
    await user.click(screen.getByRole("button", { name: "Start run" }));
    expect(await screen.findByText(/activation is missing, stale or expired/)).toBeInTheDocument();
    expect(screen.getByText(/Nothing was started/)).toBeInTheDocument();
    await waitFor(() => expect(activationReads).toBeGreaterThan(1));
  });

  it("shows a 403 MODE_FORBIDS_WRITE admission refusal as the server's decision", async () => {
    const user = userEvent.setup();
    detail(WRITE, { "POST /v1/runs": () => errorEnvelope("MODE_FORBIDS_WRITE", 403) });
    await user.click(await screen.findByRole("tab", { name: "Run eligibility" }));
    await user.click(await screen.findByRole("button", { name: "Start shadow run" }));
    await user.type(screen.getByLabelText("Goal"), "go");
    await user.click(screen.getByRole("button", { name: "Start run" }));
    expect(await screen.findByText(/does not allow write capabilities/)).toBeInTheDocument();
  });

  it.each([
    ["an unknown effective_status", act({ effective_status: "PENDING" }), /unknown effective_status/],
    ["a missing expires_at", (() => { const a: Record<string, unknown> = act(); delete a.expires_at; return a; })(), /no valid expires_at/],
    ["a missing capability set", (() => { const a: Record<string, unknown> = act(); delete a.capability_ids; return a; })(), /scope is unknown/],
  ])("keeps live disabled with an explicit reason for %s", async (_n, item, reason) => {
    const user = userEvent.setup();
    const posts: unknown[] = [];
    detail(WRITE, { "POST /v1/runs": () => (posts.push(1), json({ run_id: "r-1" }, 202)), "GET /v1/activations": () => json(page([item])) });
    await user.click(await screen.findByRole("tab", { name: "Run eligibility" }));
    expect(await screen.findByText(reason)).toBeInTheDocument();
    const liveBtn = screen.getByRole("button", { name: "Start live run" });
    expect(liveBtn).toBeDisabled();
    expect(screen.getByRole("button", { name: "Start dry run run" })).toBeEnabled();
    await user.click(liveBtn);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(posts).toHaveLength(0);
  });

  it("keeps live disabled when a capability descriptor is malformed", async () => {
    const user = userEvent.setup();
    detail(WRITE, {
      "GET /v1/activations": () => json(page([act({ capability_ids: ["cap-1"] })])),
      "GET /v1/capabilities": () => json(page([{ id: "cap-1", effect_class: "read" }])),
    });
    await user.click(await screen.findByRole("tab", { name: "Run eligibility" }));
    expect(await screen.findByText(/could not be read, so the activation scope is unknown/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Start live run" })).toBeDisabled();
  });

  it("re-disables live when the activation expires while the page is open", async () => {
    const user = userEvent.setup();
    detail(WRITE, { "GET /v1/activations": () => json(page([act({ expires_at: new Date(Date.now() + 1500).toISOString() })])) });
    await user.click(await screen.findByRole("tab", { name: "Run eligibility" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Start live run" })).toBeEnabled());
    await waitFor(() => expect(screen.getByRole("button", { name: "Start live run" })).toBeDisabled(), { timeout: 4000 });
    expect(screen.getByText(/The activation has expired/)).toBeInTheDocument();
  });

  it("disables Start run and shows the reason when expiry passes with the dialog open", async () => {
    const user = userEvent.setup();
    const posts: unknown[] = [];
    detail(WRITE, { "POST /v1/runs": () => (posts.push(1), json({ run_id: "r-1" }, 202)), "GET /v1/activations": () => json(page([act({ expires_at: new Date(Date.now() + 2500).toISOString() })])) });
    await user.click(await screen.findByRole("tab", { name: "Run eligibility" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Start live run" })).toBeEnabled());
    await user.click(screen.getByRole("button", { name: "Start live run" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByRole("button", { name: "Start run" })).toBeEnabled();
    await waitFor(() => expect(within(dialog).getByRole("button", { name: "Start run" })).toBeDisabled(), { timeout: 5000 });
    expect(within(dialog).getByTestId("run-refusal")).toHaveTextContent(/has expired.*Nothing was started/);
    expect(posts).toHaveLength(0);
  });

  it("refuses at confirm when the activation expired between the last tick and the click", async () => {
    const user = userEvent.setup();
    const posts: unknown[] = [];
    detail(WRITE, { "POST /v1/runs": () => (posts.push(1), json({ run_id: "r-1" }, 202)), "GET /v1/activations": () => json(page([act({ expires_at: new Date(Date.now() + 60_000).toISOString() })])) });
    await user.click(await screen.findByRole("tab", { name: "Run eligibility" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Start live run" })).toBeEnabled());
    await user.click(screen.getByRole("button", { name: "Start live run" }));
    await user.type(await screen.findByLabelText("Goal"), "go");
    // The clock jumps past expiry without the tick having fired (a throttled background timer).
    const real = Date.now.bind(Date);
    const spy = vi.spyOn(Date, "now").mockImplementation(() => real() + 120_000);
    try {
      await user.click(screen.getByRole("button", { name: "Start run" }));
      expect(await screen.findByTestId("run-refusal")).toHaveTextContent(/has expired.*Nothing was started/);
      expect(posts).toHaveLength(0);
    } finally {
      spy.mockRestore();
    }
  });

  it("shows UNAVAILABLE when revisions cannot be read and not found for a scoped 404", async () => {
    detail(READ, { "GET /v1/contracts/c-1/revisions": () => json({}, 503) });
    expect(await screen.findByTestId("unavailable")).toBeInTheDocument();
  });
});
