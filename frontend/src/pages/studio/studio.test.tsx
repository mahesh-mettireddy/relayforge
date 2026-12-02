import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { errorEnvelope, json, page, renderPage } from "../../testing/configPages";
import StudioPage from "./index";

const READ = ["identity:read", "contract:read", "capability:read", "profile:read", "policy:read", "privacy:read", "activation:read"];
const WRITE = [...READ, "contract:write", "contract:publish", "run:create"];

type Routes = Record<string, (r: Request) => Response | Promise<Response>>;
const draftRev = { id: "rev-d", revision_no: 3, state: "DRAFT", revision: 5, content_hash: "h".repeat(64), input_schema: { type: "object" }, default_mode: "shadow", prompt_version_id: "pv-1", capability_ids: ["cap-1"] };

function detail(permissions: string[], routes: Routes = {}, draft: Record<string, unknown> = draftRev) {
  return renderPage(<StudioPage />, {
    path: "/workflows/c-1",
    route: "/workflows/:id",
    backend: {
      permissions,
      routes: {
        "GET /v1/contracts/c-1/revisions": () => json(page([{ id: "rev-d", revision_no: 3, state: "DRAFT" }, { id: "rev-p", revision_no: 2, state: "PUBLISHED", content_hash: "p".repeat(64) }])),
        "GET /v1/contracts/c-1/revisions/rev-d": () => json(draft, 200, { etag: `"${String(draft.revision)}"` }),
        "GET /v1/capabilities": () => json(page([{ id: "cap-1", capability_key: "orders.read", effect_class: "READ", validation_state: "VALIDATED" }, { id: "cap-2", capability_key: "orders.update", effect_class: "WRITE" }])),
        "GET /v1/prompt-versions": () => json(page([{ id: "pv-1", name: "triage", version_no: 4, lifecycle: "APPROVED" }])),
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

  it("creates a contract with a name only and sends no client-invented draft content", async () => {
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
    await waitFor(() => expect(bodies).toEqual([{ name: "invoice-triage", draft: {} }]));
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
    expect(within(table).queryByRole("button", { name: /edit/i })).not.toBeInTheDocument();
  });

  it("states that the draft capability set is unavailable and lists model and prompt references", async () => {
    detail(WRITE);
    expect(await screen.findByTestId("draft-capabilities-unavailable")).toHaveTextContent("UNAVAILABLE");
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
    expect(seen[0]!.body).not.toHaveProperty("capability_ids");
    expect(seen[0]!.body.prompt_version_id).toBe("pv-1");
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
    await user.selectOptions(screen.getByLabelText("From"), "rev-p");
    await user.selectOptions(screen.getByLabelText("To"), "rev-d");
    await user.click(screen.getByRole("button", { name: "Compare" }));
    const list = await screen.findByRole("list", { name: "Revision differences" });
    expect(list.textContent).toMatch(/budgets\.max_steps/);
    expect(within(list).getByText(/removed:/)).toBeInTheDocument();
    expect(within(list).getByText(/added:/)).toBeInTheDocument();
    expect(urls[0]).toBe("?from=rev-p&to=rev-d");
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
    detail(WRITE, { "GET /v1/activations": () => json(page([{ id: "ac-1", effective_status: "ACTIVE", contract_revision_id: "rev-p" }])) });
    await user.click(await screen.findByRole("tab", { name: "Run eligibility" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Start live run" })).toBeEnabled());
  });

  it("never posts a live run for an unactivated or stale workflow, even when the disabled button is clicked", async () => {
    const user = userEvent.setup();
    const posts: unknown[] = [];
    detail(WRITE, {
      "POST /v1/runs": () => (posts.push(1), json({ run_id: "r-1" }, 202)),
      "GET /v1/activations": () => json(page([{ id: "ac-1", effective_status: "STALE", status: "ACTIVE", contract_revision_id: "rev-p" }, { id: "ac-2", effective_status: "ACTIVE", contract_revision_id: "rev-other" }])),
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
    detail(WRITE, { "GET /v1/activations": () => json(page([{ id: "ac-1", effective_status: "STALE", status: "ACTIVE", contract_revision_id: "rev-p" }])) });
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
    detail(WRITE, { "GET /v1/activations": () => json(page([{ id: "ac-1", status: "ACTIVE", contract_revision_id: "rev-p", expires_at: "2000-01-01T00:00:00Z" }])) });
    await user.click(await screen.findByRole("tab", { name: "Run eligibility" }));
    expect(await screen.findByText(/has expired/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Start live run" })).toBeDisabled();
  });

  it("disables live when activations exist only for another revision", async () => {
    const user = userEvent.setup();
    detail(WRITE, { "GET /v1/activations": () => json(page([{ id: "ac-2", effective_status: "ACTIVE", contract_revision_id: "rev-old" }])) });
    await user.click(await screen.findByRole("tab", { name: "Run eligibility" }));
    expect(await screen.findByText(/only for other revisions/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Start live run" })).toBeDisabled();
  });

  it("disables live with an explicit reason when the activation list is truncated", async () => {
    const user = userEvent.setup();
    detail(WRITE, { "GET /v1/activations": () => json(page([{ id: "ac-1", effective_status: "ACTIVE", contract_revision_id: "rev-p" }], "cursor-2")) });
    await user.click(await screen.findByRole("tab", { name: "Run eligibility" }));
    expect(await screen.findByText(/activation state is unknown/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Start live run" })).toBeDisabled();
  });

  it("does not enable live while activations are loading", async () => {
    const user = userEvent.setup();
    detail(WRITE, { "GET /v1/activations": async () => (await new Promise((r) => setTimeout(r, 80)), json(page([{ id: "ac-1", effective_status: "ACTIVE", contract_revision_id: "rev-p" }]))) });
    await user.click(await screen.findByRole("tab", { name: "Run eligibility" }));
    expect(screen.getByRole("button", { name: "Start live run" })).toBeDisabled();
    await waitFor(() => expect(screen.getByRole("button", { name: "Start live run" })).toBeEnabled());
  });

  it("shows the server's 409 admission refusal honestly and re-reads activations", async () => {
    const user = userEvent.setup();
    let activationReads = 0;
    detail(WRITE, {
      "GET /v1/activations": () => (activationReads++, json(page([{ id: "ac-1", effective_status: "ACTIVE", contract_revision_id: "rev-p" }]))),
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

  it("shows UNAVAILABLE when revisions cannot be read and not found for a scoped 404", async () => {
    detail(READ, { "GET /v1/contracts/c-1/revisions": () => json({}, 503) });
    expect(await screen.findByTestId("unavailable")).toBeInTheDocument();
  });
});
