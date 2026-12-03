import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { errorEnvelope, json, page, renderPage } from "../../testing/configPages";
import AgentsPage from "./index";

const READER = ["identity:read", "profile:read"];
const WRITER = [...READER, "profile:write"];

const model = {
  id: "mp-1",
  name: "extractor",
  version_no: 2,
  lifecycle: "APPROVED",
  provider: "acme",
  model_id: "acme-large",
  capabilities: { structured_output: true, api_key: "sk-should-not-render" },
  context_limit_tokens: 128000,
  max_output_tokens: 4096,
  temperature: "0",
  tokenizer_strategy: "provider",
  cost: { state: "UNKNOWN", input_per_mtok: null, output_per_mtok: null, currency: null },
  allowed_destination_class: "INTERNAL",
  fallback_profile_id: "mp-0",
  fingerprint: "abcdef0123456789abcdef",
  secret_ref: { provider: "vault", ref: "llm/acme", version: "1" },
};
const fallback = { ...model, id: "mp-0", name: "backup", version_no: 1, lifecycle: "DRAFT", fingerprint: "00" };
const prompt = { id: "pv-1", name: "triage", version_no: 4, lifecycle: "APPROVED", fingerprint: "fe12", template_ref: "11111111-2222-3333-4444-555555555555", variables_schema: {} };

const backend = (permissions: string[], routes: Record<string, (r: Request) => Response | Promise<Response>> = {}) => ({
  permissions,
  routes: { "GET /v1/model-profiles": () => json(page([model, fallback])), "GET /v1/prompt-versions": () => json(page([prompt])), ...routes },
});

describe("Agent Profiles", () => {
  it("is denied without profile:read and calls nothing", async () => {
    const { backend: b } = renderPage(<AgentsPage />, { backend: { permissions: ["identity:read"] } });
    expect(await screen.findByText(/do not have permission/i)).toBeInTheDocument();
    expect(b.calls.some((c) => c.url.includes("/v1/model-profiles"))).toBe(false);
  });

  it("shows loading, lifecycle, budgets and fingerprints", async () => {
    renderPage(<AgentsPage />, { backend: backend(READER) });
    expect(await screen.findByText("Loading Model profiles")).toBeInTheDocument();
    const table = await screen.findByRole("table", { name: "Model profiles" });
    expect(within(table).getAllByText("128000").length).toBeGreaterThan(0);
    expect(within(table).getByText("abcdef0123456789")).toBeInTheDocument();
    expect(within(table).getAllByText("APPROVED").length).toBeGreaterThan(0);
  });

  it("renders unavailable, empty and error states", async () => {
    const user = userEvent.setup();
    renderPage(<AgentsPage />, {
      backend: backend(READER, { "GET /v1/model-profiles": () => json({}, 501), "GET /v1/prompt-versions": () => json(page([])) }),
    });
    expect(await screen.findByTestId("unavailable")).toBeInTheDocument();
    await user.click(screen.getByRole("tab", { name: "Prompt versions" }));
    expect(await screen.findByText("No prompt versions")).toBeInTheDocument();
  });

  it("inspects an immutable version with explicit fallback and no automatic switch, and redacts secrets", async () => {
    const user = userEvent.setup();
    renderPage(<AgentsPage />, { backend: backend(READER) });
    await user.click(await screen.findByRole("button", { name: /extractor/ }));
    const d = await screen.findByRole("dialog", { name: /Model profile extractor/ });
    expect(within(d).getByText("Immutable version")).toBeInTheDocument();
    expect(within(d).getByText(/backup v1 \(DRAFT\)\. Not switched automatically/)).toBeInTheDocument();
    expect(within(d).getByText("vault:llm/acme@1")).toBeInTheDocument();
    expect(within(d).getByText(/no endpoint for it/)).toBeInTheDocument();
    expect(d.textContent).not.toContain("sk-should-not-render");
    expect(within(d).queryByRole("button", { name: /^Edit/ })).not.toBeInTheDocument();
    expect(within(d).queryByRole("button", { name: "New version from this" })).not.toBeInTheDocument();
  });

  it("hides creation without profile:write and says why", async () => {
    renderPage(<AgentsPage />, { backend: backend(READER) });
    expect(await screen.findByText(/Creating needs profile:write/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New model profile" })).not.toBeInTheDocument();
  });

  it("creates a new version with a secret reference only and does not claim approval", async () => {
    const user = userEvent.setup();
    const bodies: Record<string, unknown>[] = [];
    renderPage(<AgentsPage />, {
      backend: backend(WRITER, {
        "POST /v1/model-profiles": async (r) => {
          bodies.push((await r.clone().json()) as Record<string, unknown>);
          return json({ ...model, version_no: 3, lifecycle: "DRAFT" }, 201);
        },
      }),
    });
    await user.click(await screen.findByRole("button", { name: /extractor/ }));
    await user.click(await screen.findByRole("button", { name: "New version from this" }));
    const d = await screen.findByRole("dialog", { name: "New model profile version" });
    expect(d.querySelectorAll('input[type="password"]')).toHaveLength(0);
    // The base version's credential reference is not prefilled: it must be entered again by name.
    await user.click(within(d).getByRole("button", { name: "Create new version" }));
    expect(await within(d).findByText("A secret reference is required")).toBeInTheDocument();
    expect(bodies).toHaveLength(0);
    await user.type(d.querySelector<HTMLInputElement>("#mp-secret-provider")!, "vault");
    await user.type(d.querySelector<HTMLInputElement>("#mp-secret-ref")!, "sk-live-abcdefghijklmnop");
    await user.click(within(d).getByRole("button", { name: "Create new version" }));
    expect(await within(d).findByText(/looks like a secret value/)).toBeInTheDocument();
    await user.clear(d.querySelector<HTMLInputElement>("#mp-secret-ref")!);
    await user.type(d.querySelector<HTMLInputElement>("#mp-secret-ref")!, "llm/acme");
    await user.click(within(d).getByRole("button", { name: "Create new version" }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]!.secret_ref).toEqual({ provider: "vault", ref: "llm/acme" });
    expect(bodies[0]!.context_limit_tokens).toBe(128000);
    // Contract shapes: immutable version chain via base_version_no, decimal temperature as text, nested cost with null prices.
    expect(bodies[0]!.base_version_no).toBe(2);
    expect(bodies[0]!.temperature).toBe("0");
    expect(bodies[0]!.cost).toEqual({ state: "UNKNOWN", input_per_mtok: null, output_per_mtok: null, currency: null });
    expect(bodies[0]!.capabilities).toEqual({ structured_output: true, reasoning_tokens: false, cached_tokens: false });
    expect(bodies[0]!.allowed_destination_class).toBe("INTERNAL");
    expect(JSON.stringify(bodies[0])).not.toMatch(/api_key|password/);
    expect((await screen.findByTestId("agents-notice")).textContent).toMatch(/does not approve or activate/);
  });

  it("shows a server rejection as not applied", async () => {
    const user = userEvent.setup();
    renderPage(<AgentsPage />, {
      backend: backend(WRITER, { "POST /v1/prompt-versions": () => errorEnvelope("VALIDATION_FAILED", 422) }),
    });
    await user.click(await screen.findByRole("tab", { name: "Prompt versions" }));
    await user.click(await screen.findByRole("button", { name: "New prompt version" }));
    const d = await screen.findByRole("dialog", { name: "New prompt version" });
    await user.type(within(d).getByLabelText("Name"), "triage");
    await user.type(within(d).getByLabelText("Template artifact ID"), "11111111-2222-3333-4444-555555555555");
    await user.click(within(d).getByRole("button", { name: "Create new version" }));
    expect((await within(d).findByTestId("change-error")).textContent).toMatch(/Not applied/);
  });
});
