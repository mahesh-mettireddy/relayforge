import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { errorEnvelope, json, page, renderPage } from "../../testing/configPages";
import GovernancePage from "./index";

const READ = ["identity:read", "policy:read", "privacy:read", "membership:read", "grant:read", "activation:read", "capability:read"];
const ALL = [...READ, "policy:write", "privacy:write", "membership:write", "grant:write", "activation:publish", "activation:revoke"];

const policies = [
  { id: "po-1", name: "default", version_no: 1, lifecycle: "APPROVED", rules: [{ rule_id: "r-export", effect: "HARD_DENY" }], diff_from_version_no: null, diff_summary: null, fingerprint: "aa" },
  { id: "po-2", name: "default", version_no: 2, lifecycle: "APPROVED", rules: [{ rule_id: "r-export", effect: "HARD_DENY" }, { rule_id: "r-delete", effect: "HARD_DENY" }], diff_from_version_no: 1, diff_summary: "deny delete", fingerprint: "bb" },
];
const activation = { id: "ac-1", status: "ACTIVE", effective_status: "STALE", stale_reason: "POLICY_CHANGED", contract_revision_id: "cr-1", eval_run_id: "ev-1", manifest_hash: "m".repeat(64), version_vector_hash: "v".repeat(64), revocation_epoch: 5, revision: 4, expires_at: "2030-01-01T00:00:00Z" };
const membership = { id: "mb-1", principal: { id: "p-9", display_name: "Pat" }, role_key: "operator", status: "ACTIVE", revision: 2 };

type Routes = Record<string, (r: Request) => Response | Promise<Response>>;
const setup = (permissions: string[], routes: Routes = {}) =>
  renderPage(<GovernancePage />, {
    backend: {
      permissions,
      routes: {
        "GET /v1/policies": () => json(page(policies)),
        "GET /v1/privacy-policies": () => json(page([])),
        "GET /v1/memberships": () => json(page([membership])),
        "GET /v1/grants": () => json(page([])),
        "GET /v1/activations": () => json(page([activation])),
        "GET /v1/capabilities": () => json(page([{ id: "cap-1", capability_key: "orders.read", effect_class: "READ" }])),
        ...routes,
      },
    },
  });

describe("Governance Center", () => {
  it("states that hard deny wins and shows revision diffs with text markers", async () => {
    const user = userEvent.setup();
    setup(READ);
    expect(await screen.findByText("Hard deny always wins over allow and approval.")).toBeInTheDocument();
    await user.click(await screen.findByRole("button", { name: /default version 2/ }));
    const d = await screen.findByRole("dialog", { name: /default version 2/ });
    const region = within(d).getByRole("region", { name: "Revision differences" });
    expect(region.textContent).toMatch(/\+ .*delete/);
    expect(within(region).getAllByText(/added:/).length).toBeGreaterThan(0);
  });

  it("is denied per tab without the read permission and makes no request", async () => {
    const user = userEvent.setup();
    const { backend } = setup(["identity:read", "policy:read"]);
    await user.click(await screen.findByRole("tab", { name: "Privacy" }));
    expect(await screen.findByText(/do not have permission/i)).toBeInTheDocument();
    expect(backend.calls.some((c) => c.url.includes("/v1/privacy-policies"))).toBe(false);
  });

  it("renders loading, empty, unavailable and error states", async () => {
    const user = userEvent.setup();
    setup(READ, { "GET /v1/privacy-policies": () => json({}, 501), "GET /v1/grants": () => errorEnvelope("INTERNAL_ERROR", 500) });
    expect(await screen.findByText("Loading Policies")).toBeInTheDocument();
    await user.click(await screen.findByRole("tab", { name: "Privacy" }));
    expect(await screen.findByTestId("unavailable")).toBeInTheDocument();
    await user.click(screen.getByRole("tab", { name: "Grants and memberships" }));
    expect(await screen.findByText("Something went wrong")).toBeInTheDocument();
    expect(screen.queryByText(/internal detail/)).not.toBeInTheDocument();
  });

  it("hides write controls without write permissions and says why", async () => {
    renderPage(<GovernancePage />, { backend: { permissions: READ, routes: { "GET /v1/policies": () => json(page(policies)) } } });
    expect(await screen.findByText(/Creating a revision needs policy:write/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /New policy revision/ })).not.toBeInTheDocument();
  });

  it("sends the base version with a new policy revision and shows a conflict on 409 without claiming success", async () => {
    const user = userEvent.setup();
    const bodies: unknown[] = [];
    setup(ALL, {
      "POST /v1/policies": async (r) => {
        bodies.push(await r.clone().json());
        return errorEnvelope("REVISION_CONFLICT", 409);
      },
    });
    await user.click(await screen.findByRole("button", { name: "New policy revision" }));
    const d = await screen.findByRole("dialog", { name: "New policy revision" });
    await user.type(within(d).getByLabelText("Name"), "default");
    await user.click(within(d).getByRole("button", { name: "Create revision" }));
    const err = await within(d).findByTestId("change-error");
    expect(err.textContent).toMatch(/revision changed since you loaded it/);
    expect(bodies).toEqual([{ name: "default", base_version_no: 2, rules: [] }]);
    expect(within(d).getByRole("button", { name: "Reload latest versions" })).toBeInTheDocument();
    expect(screen.queryByTestId("gov-notice")).not.toBeInTheDocument();
  });

  it("shows a stale activation distinctly with evidence and manifest fingerprints", async () => {
    const user = userEvent.setup();
    setup(READ);
    await user.click(await screen.findByRole("tab", { name: "Activations" }));
    const table = await screen.findByRole("table", { name: "Activations" });
    expect(within(table).getByText("STALE")).toBeInTheDocument();
    expect(within(table).getByText("POLICY_CHANGED")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "ac-1" }));
    const d = await screen.findByRole("dialog", { name: /Activation ac-1/ });
    expect(within(d).getByText("m".repeat(64))).toBeInTheDocument();
    expect(within(d).getByText("ev-1")).toBeInTheDocument();
    expect(within(d).queryByRole("button", { name: "Revoke activation" })).not.toBeInTheDocument();
    expect(within(d).getByText(/Revoking needs activation:revoke/)).toBeInTheDocument();
  });

  it("revokes an activation only after confirmation, with If-Match, then shows the read-back", async () => {
    const user = userEvent.setup();
    const seen: { body: unknown; ifMatch: string | null }[] = [];
    let revoked = false;
    setup(ALL, {
      "GET /v1/activations": () => json(page([revoked ? { ...activation, effective_status: "REVOKED", status: "REVOKED" } : activation])),
      "POST /v1/activations/ac-1/revoke": async (r) => {
        seen.push({ body: await r.clone().json(), ifMatch: r.headers.get("if-match") });
        revoked = true;
        return json({});
      },
    });
    await user.click(await screen.findByRole("tab", { name: "Activations" }));
    await user.click(await screen.findByRole("button", { name: "ac-1" }));
    const d = await screen.findByRole("dialog", { name: /Activation ac-1/ });
    await user.click(within(d).getByRole("button", { name: "Revoke activation" }));
    expect(seen).toHaveLength(0);
    const confirm = await screen.findByRole("dialog", { name: "Revoke this activation?" });
    expect(confirm.textContent).toMatch(/Activation ac-1 for contract revision cr-1/);
    await user.type(within(confirm).getByLabelText(/Reason/), "bad evidence");
    await user.click(within(confirm).getByRole("button", { name: "Revoke activation" }));
    await waitFor(() => expect(seen).toEqual([{ body: { reason: "bad evidence" }, ifMatch: '"4"' }]));
    expect((await screen.findByTestId("gov-notice")).textContent).toMatch(/read-back/);
    await waitFor(() => expect(within(screen.getByRole("table", { name: "Activations" })).getByText("REVOKED")).toBeInTheDocument());
  });

  it("surfaces an activation revoke conflict as not applied", async () => {
    const user = userEvent.setup();
    setup(ALL, { "POST /v1/activations/ac-1/revoke": () => errorEnvelope("PRECONDITION_FAILED", 412) });
    await user.click(await screen.findByRole("tab", { name: "Activations" }));
    await user.click(await screen.findByRole("button", { name: "ac-1" }));
    const d = await screen.findByRole("dialog", { name: /Activation ac-1/ });
    await user.click(within(d).getByRole("button", { name: "Revoke activation" }));
    const confirm = await screen.findByRole("dialog", { name: "Revoke this activation?" });
    await user.type(within(confirm).getByLabelText(/Reason/), "x");
    await user.click(within(confirm).getByRole("button", { name: "Revoke activation" }));
    expect((await screen.findByTestId("change-error")).textContent).toMatch(/Not applied/);
    expect(screen.queryByTestId("gov-notice")).not.toBeInTheDocument();
  });

  it("requires confirmation to revoke a membership and sends the expected revision", async () => {
    const user = userEvent.setup();
    const seen: { body: unknown; ifMatch: string | null }[] = [];
    setup(ALL, {
      "PATCH /v1/memberships/mb-1": async (r) => {
        seen.push({ body: await r.clone().json(), ifMatch: r.headers.get("if-match") });
        return json({});
      },
    });
    await user.click(await screen.findByRole("tab", { name: "Grants and memberships" }));
    await user.click(await screen.findByRole("button", { name: /Revoke membership of Pat/ }));
    expect(seen).toHaveLength(0);
    const confirm = await screen.findByRole("dialog", { name: "Revoke membership of Pat?" });
    await user.type(within(confirm).getByLabelText(/Reason/), "left team");
    await user.click(within(confirm).getByRole("button", { name: "Revoke membership" }));
    await waitFor(() => expect(seen).toEqual([{ body: { status: "REVOKED", reason: "left team" }, ifMatch: '"2"' }]));
  });

  it("adds a membership by issuer and subject, the contract's external principal reference", async () => {
    const user = userEvent.setup();
    const bodies: unknown[] = [];
    setup(ALL, { "POST /v1/memberships": async (r) => (bodies.push(await r.clone().json()), json({}, 201)) });
    await user.click(await screen.findByRole("tab", { name: "Grants and memberships" }));
    await user.click(await screen.findByRole("button", { name: "Add membership" }));
    const d = await screen.findByRole("dialog", { name: "Add membership?" });
    await user.type(within(d).getByLabelText("Issuer"), "https://idp.example");
    await user.type(within(d).getByLabelText("Subject"), "user-1");
    await user.type(within(d).getByLabelText("Role key"), "operator");
    await user.click(within(d).getByRole("button", { name: "Add membership" }));
    await waitFor(() => expect(bodies).toEqual([{ principal_ref: { issuer: "https://idp.example", subject: "user-1" }, role_key: "operator" }]));
  });

  it("lists your effective permissions and states the limits of what is shown", async () => {
    const user = userEvent.setup();
    setup(READ);
    await user.click(await screen.findByRole("tab", { name: "Grants and memberships" }));
    expect(await screen.findByText("Your effective permissions")).toBeInTheDocument();
    expect(screen.getByText("activation:read")).toBeInTheDocument();
    expect(screen.getByText(/Grants cannot be revoked here/)).toBeInTheDocument();
    expect(screen.getByText(/Outcome preview .* UNAVAILABLE/)).toBeInTheDocument();
  });

  it("blocks publishing until a run mode is chosen and sends nothing", async () => {
    const user = userEvent.setup();
    const posts: unknown[] = [];
    setup(ALL, { "POST /v1/activations": async (r) => (posts.push(await r.clone().json()), json({}, 201)) });
    await user.click(await screen.findByRole("tab", { name: "Activations" }));
    await user.click(await screen.findByRole("button", { name: "Publish activation" }));
    const d = await screen.findByRole("dialog", { name: "Publish activation" });
    await user.type(within(d).getByLabelText("Contract revision ID"), "cr-1");
    await user.type(within(d).getByLabelText(/Evaluation run ID/), "ev-1");
    await user.type(within(d).getByLabelText("Expires"), "2030-01-01T00:00");
    await user.click(await within(d).findByRole("checkbox", { name: /orders.read/ }));
    await user.click(within(d).getByRole("button", { name: "Review and publish" }));
    expect(await within(d).findByText(/at least one mode/)).toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: "Publish this activation?" })).not.toBeInTheDocument();
    expect(posts).toHaveLength(0);
  });

  it("publishes with the contract scope shape { modes }", async () => {
    const user = userEvent.setup();
    const posts: { scope?: unknown }[] = [];
    setup(ALL, { "POST /v1/activations": async (r) => (posts.push((await r.clone().json()) as { scope?: unknown }), json({}, 201)) });
    await user.click(await screen.findByRole("tab", { name: "Activations" }));
    await user.click(await screen.findByRole("button", { name: "Publish activation" }));
    const d = await screen.findByRole("dialog", { name: "Publish activation" });
    await user.type(within(d).getByLabelText("Contract revision ID"), "cr-1");
    await user.type(within(d).getByLabelText(/Evaluation run ID/), "ev-1");
    await user.type(within(d).getByLabelText("Expires"), "2030-01-01T00:00");
    await user.click(await within(d).findByRole("checkbox", { name: /orders.read/ }));
    await user.click(within(d).getByRole("checkbox", { name: "shadow" }));
    await user.click(within(d).getByRole("button", { name: "Review and publish" }));
    await user.click(await screen.findByRole("button", { name: "Publish activation", hidden: false }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]!.scope).toEqual({ modes: ["shadow"] });
  });
});
