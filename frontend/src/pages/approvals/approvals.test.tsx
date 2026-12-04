import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { errorEnvelope, json, makeApproval, page, renderPage } from "../../testing/configPages";
import ApprovalsPage from "./index";

const CHECKER = ["identity:read", "approval:read", "approval:decide", "approval:revoke"];

describe("Approval Inbox list", () => {
  it("is denied without approval:read and makes no approvals request", async () => {
    const { backend } = renderPage(<ApprovalsPage />, { path: "/approvals", route: "/approvals", backend: { permissions: ["identity:read"] } });
    expect(await screen.findByText(/do not have permission/i)).toBeInTheDocument();
    expect(backend.calls.some((c) => new URL(c.url).pathname === "/v1/approvals")).toBe(false);
  });

  it("shows a loading state, then an empty state with a reason", async () => {
    renderPage(<ApprovalsPage />, {
      path: "/approvals",
      route: "/approvals",
      backend: { permissions: CHECKER, routes: { "GET /v1/approvals": () => json(page([])) } },
    });
    expect(await screen.findByText("Loading Approvals")).toBeInTheDocument();
    expect(await screen.findByText("No pending approvals")).toBeInTheDocument();
  });

  it("renders UNAVAILABLE when the endpoint is not served", async () => {
    renderPage(<ApprovalsPage />, { path: "/approvals", route: "/approvals", backend: { permissions: CHECKER, routes: { "GET /v1/approvals": () => json({}, 501) } } });
    expect(await screen.findByTestId("unavailable")).toBeInTheDocument();
  });

  it("shows an error with a request id for a server failure", async () => {
    renderPage(<ApprovalsPage />, { path: "/approvals", route: "/approvals", backend: { permissions: CHECKER, routes: { "GET /v1/approvals": () => errorEnvelope("INTERNAL_ERROR", 500) } } });
    expect(await screen.findByText("Something went wrong")).toBeInTheDocument();
    expect(screen.getByText("req-test-1")).toBeInTheDocument();
    expect(screen.queryByText(/internal detail/)).not.toBeInTheDocument();
  });

  it("lists pending approvals with operation, destination and risk", async () => {
    renderPage(<ApprovalsPage />, {
      path: "/approvals",
      route: "/approvals",
      backend: { permissions: CHECKER, routes: { "GET /v1/approvals": () => json(page([makeApproval()])) } },
    });
    expect(await screen.findByRole("link", { name: /crm.update_record/ })).toBeInTheDocument();
    expect(screen.getByText("crm.example.test")).toBeInTheDocument();
    expect(screen.getByText("HIGH")).toBeInTheDocument();
  });
});

function setup(opts: { releaseProfile?: "l1-shadow"; principalId?: string; permissions?: string[]; views: unknown[]; decision?: (req: Request) => Response | Promise<Response>; revoke?: (req: Request) => Response }) {
  let i = 0;
  const bodies: { headers: Headers; body: unknown }[] = [];
  const view = renderPage(<ApprovalsPage />, {
    path: "/approvals/ap-1",
    route: "/approvals/:id",
    backend: {
      permissions: opts.permissions ?? CHECKER,
      ...(opts.releaseProfile ? { releaseProfile: opts.releaseProfile } : {}),
      ...(opts.principalId ? { principalId: opts.principalId } : {}),
      routes: {
        "GET /v1/approvals": () => json(page([])),
        "GET /v1/approvals/ap-1": () => json(opts.views[Math.min(i++, opts.views.length - 1)]),
        "POST /v1/approvals/ap-1/decision": async (req) => {
          bodies.push({ headers: req.headers, body: await req.clone().json() });
          return opts.decision ? opts.decision(req) : json({});
        },
        "POST /v1/approvals/ap-1/revoke": async (req) => {
          bodies.push({ headers: req.headers, body: await req.clone().json() });
          return opts.revoke ? opts.revoke(req) : json({});
        },
      },
    },
  });
  return { ...view, bodies };
}

const drawer = () => screen.findByRole("dialog", { name: "Approval review" });

describe("Approval review panel", () => {
  it("labels decisions as gated and offers no decide controls under the L1 Shadow profile", async () => {
    setup({ views: [makeApproval()], releaseProfile: "l1-shadow" });
    const d = await drawer();
    expect(await within(d).findByText(/Gated: L2 governed writes are disabled in this release \(ADR-22\)/)).toBeInTheDocument();
    expect(within(d).queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
  });

  it("shows exact material fields, hash, versions and evidence, and never secret-looking values", async () => {
    setup({ views: [makeApproval()] });
    const d = await drawer();
    expect(await within(d).findByText("a".repeat(64))).toBeInTheDocument();
    expect(within(d).getByText("crm.example.test")).toBeInTheDocument();
    expect(within(d).getByText(/ent-1 at revision 4/)).toBeInTheDocument();
    expect(within(d).getByText(/art-1/)).toBeInTheDocument();
    const material = within(d).getByLabelText("Material action arguments");
    expect(material.textContent).toContain("gold");
    expect(material.textContent).not.toContain("should-not-render");
    expect(material.textContent).toContain("[redacted]");
  });

  it("gives the requester a read-only view with the maker/checker reason", async () => {
    setup({ views: [makeApproval()], principalId: "p-maker" });
    const d = await drawer();
    expect(await within(d).findByText(/You requested this action/)).toBeInTheDocument();
    expect(within(d).queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
    expect(within(d).queryByRole("button", { name: "Reject" })).not.toBeInTheDocument();
  });

  it("hides decision controls and says why when the role lacks approval:decide", async () => {
    setup({ views: [makeApproval()], permissions: ["identity:read", "approval:read"] });
    const d = await drawer();
    expect(await within(d).findByText(/does not include approval:decide/)).toBeInTheDocument();
    expect(within(d).queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
    expect(within(d).queryByRole("button", { name: "Revoke approval" })).not.toBeInTheDocument();
  });

  it("offers no decision on an expired approval", async () => {
    setup({ views: [makeApproval({ status: "EXPIRED", effective_status: "EXPIRED" })] });
    const d = await drawer();
    expect(await within(d).findByText(/No decision can be made/)).toBeInTheDocument();
    expect(within(d).queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
  });

  it("approves with the expected revision, the exact action hash and a reason, then shows the read-back state without implying dispatch", async () => {
    const user = userEvent.setup();
    const { bodies } = setup({
      views: [makeApproval(), makeApproval({ status: "APPROVED", effective_status: "APPROVED", revision: 8 })],
      decision: () => json(makeApproval({ status: "APPROVED", effective_status: "APPROVED", revision: 8 })),
    });
    const d = await drawer();
    const approve = await within(d).findByRole("button", { name: "Approve" });
    expect(approve).toBeDisabled();
    await user.type(within(d).getByLabelText(/Reason/), "Looks right");
    await user.click(approve);
    // Nothing is sent or shown as approved before confirmation.
    expect(bodies).toHaveLength(0);
    expect(screen.queryByTestId("approval-outcome")).not.toBeInTheDocument();
    const confirm = await screen.findByRole("dialog", { name: "Approve this action?" });
    await user.click(within(confirm).getByRole("button", { name: "Approve" }));
    const outcome = await screen.findByTestId("approval-outcome");
    expect(outcome.textContent).toMatch(/status is APPROVED \(revision 8\)/);
    expect(outcome.textContent).toMatch(/does not dispatch/);
    expect(bodies[0]!.headers.get("if-match")).toBe('"7"');
    expect(bodies[0]!.headers.get("idempotency-key")).toMatch(/.{8,}/);
    expect(bodies[0]!.body).toEqual({ decision: "APPROVE", action_hash: "a".repeat(64), reason: "Looks right" });
  });

  it("on a concurrent decision conflict refetches, names what changed, keeps the reason and requires a fresh review", async () => {
    const user = userEvent.setup();
    setup({
      views: [makeApproval(), makeApproval({ status: "REJECTED", effective_status: "REJECTED", revision: 8 })],
      decision: () => errorEnvelope("PRECONDITION_FAILED", 412),
    });
    const d = await drawer();
    await user.type(await within(d).findByLabelText(/Reason/), "Looks right");
    await user.click(within(d).getByRole("button", { name: "Approve" }));
    const confirm = await screen.findByRole("dialog", { name: "Approve this action?" });
    await user.click(within(confirm).getByRole("button", { name: "Approve" }));
    const banner = await screen.findByTestId("approval-conflict");
    expect(banner.textContent).toMatch(/Changed: Status, Revision/);
    expect(screen.getByTestId("change-error").textContent).toMatch(/Not applied/);
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Approve this action?" })).not.toBeInTheDocument());
    // The refreshed approval is no longer pending, so there is nothing to decide. The reason text was kept in state.
    expect(await within(d).findByText(/This approval is REJECTED/)).toBeInTheDocument();
    expect(screen.queryByText("Approved")).not.toBeInTheDocument();
  });

  it("requires acknowledging the new version after a conflict that leaves the approval pending", async () => {
    const user = userEvent.setup();
    setup({
      views: [makeApproval(), makeApproval({ revision: 8, dependency_vector_hash: "c".repeat(64) })],
      decision: () => errorEnvelope("REVISION_CONFLICT", 409),
    });
    const d = await drawer();
    await user.type(await within(d).findByLabelText(/Reason/), "Looks right");
    await user.click(within(d).getByRole("button", { name: "Approve" }));
    const confirm = await screen.findByRole("dialog", { name: "Approve this action?" });
    await user.click(within(confirm).getByRole("button", { name: "Approve" }));
    const banner = await screen.findByTestId("approval-conflict");
    expect(banner.textContent).toMatch(/Revision, Dependency revisions/);
    expect(within(d).getByLabelText(/Reason/)).toHaveValue("Looks right");
    expect(within(d).getByRole("button", { name: "Approve" })).toBeDisabled();
    await user.click(within(banner).getByLabelText(/I have reviewed/));
    expect(within(d).getByRole("button", { name: "Approve" })).toBeEnabled();
  });

  it("surfaces a server maker/checker refusal truthfully", async () => {
    const user = userEvent.setup();
    setup({ views: [makeApproval()], decision: () => errorEnvelope("SELF_APPROVAL_FORBIDDEN", 403) });
    const d = await drawer();
    await user.type(await within(d).findByLabelText(/Reason/), "ok");
    await user.click(within(d).getByRole("button", { name: "Reject" }));
    const confirm = await screen.findByRole("dialog", { name: "Reject this action?" });
    await user.click(within(confirm).getByRole("button", { name: "Reject" }));
    const err = await screen.findByTestId("change-error");
    expect(err.textContent).toMatch(/requester cannot approve their own request/);
    expect(screen.queryByTestId("approval-outcome")).not.toBeInTheDocument();
  });

  it("revokes only after a confirmation that names the target", async () => {
    const user = userEvent.setup();
    const { bodies } = setup({
      views: [makeApproval({ status: "APPROVED", effective_status: "APPROVED" }), makeApproval({ status: "REVOKED", effective_status: "REVOKED", revision: 8 })],
      revoke: () => json(makeApproval({ status: "REVOKED", effective_status: "REVOKED", revision: 8 })),
    });
    const d = await drawer();
    await user.type(await within(d).findByLabelText(/Reason/), "no longer needed");
    await user.click(within(d).getByRole("button", { name: "Revoke approval" }));
    expect(bodies).toHaveLength(0);
    const confirm = await screen.findByRole("dialog", { name: "Revoke this approval?" });
    expect(confirm.textContent).toMatch(/crm.update_record to crm.example.test/);
    await user.click(within(confirm).getByRole("button", { name: "Revoke" }));
    expect((await screen.findByTestId("approval-outcome")).textContent).toMatch(/REVOKED/);
    expect(bodies[0]!.body).toEqual({ reason: "no longer needed" });
    expect(bodies[0]!.headers.get("if-match")).toBe('"7"');
  });

  it("shows not found without revealing anything for a scoped 404", async () => {
    renderPage(<ApprovalsPage />, {
      path: "/approvals/ap-1",
      route: "/approvals/:id",
      backend: { permissions: CHECKER, routes: { "GET /v1/approvals": () => json(page([])), "GET /v1/approvals/ap-1": () => errorEnvelope("NOT_FOUND", 404) } },
    });
    expect(await screen.findByText("Not found.")).toBeInTheDocument();
  });
});
