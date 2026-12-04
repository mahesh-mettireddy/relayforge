import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { ACTION_ID, envelope, json, makeAction, makeCommand, makeRun, page, renderRuntime, RUN_ID } from "../../testing/runtimeFixtures";
import RunsPage from "./index";

const listRoutes = (runs = [makeRun()]) => ({ "GET /v1/runs": () => json(page(runs)) });

describe("Run Explorer list", () => {
  it("shows a loading state, then rows with status text", async () => {
    renderRuntime(<RunsPage />, { path: "/runs", route: "/runs", backend: { routes: listRoutes() } });
    expect(await screen.findByText("Loading Runs")).toBeInTheDocument();
    expect(await screen.findByRole("link", { name: RUN_ID })).toBeInTheDocument();
    expect(within(screen.getByRole("table")).getByText("EXECUTING")).toBeInTheDocument();
  });

  it("shows an empty state that is not an error", async () => {
    renderRuntime(<RunsPage />, { path: "/runs", route: "/runs", backend: { routes: listRoutes([]) } });
    expect(await screen.findByText("No runs match")).toBeInTheDocument();
  });

  it("shows the denied state without revealing anything", async () => {
    renderRuntime(<RunsPage />, { path: "/runs", route: "/runs", backend: { routes: { "GET /v1/runs": () => envelope("FORBIDDEN", 403) } } });
    expect(await screen.findByText("You do not have permission to view or change this.")).toBeInTheDocument();
  });

  it("shows the error state with the request id only", async () => {
    renderRuntime(<RunsPage />, { path: "/runs", route: "/runs", backend: { routes: { "GET /v1/runs": () => envelope("INTERNAL", 500) } } });
    expect(await screen.findByText("Something went wrong")).toBeInTheDocument();
    expect(screen.queryByText(/internal text/)).toBeNull();
  });

  it("shows UNAVAILABLE when the endpoint is not served", async () => {
    renderRuntime(<RunsPage />, { path: "/runs", route: "/runs" });
    expect(await screen.findByTestId("unavailable")).toBeInTheDocument();
  });

  it("sends filters to the server and pages with the cursor", async () => {
    const user = userEvent.setup();
    const seen: string[] = [];
    const { backend } = renderRuntime(<RunsPage />, {
      path: "/runs",
      route: "/runs",
      backend: {
        routes: {
          "GET /v1/runs": (req) => {
            seen.push(new URL(req.url).search);
            return json(page([makeRun()], new URL(req.url).searchParams.get("cursor") ? null : "c2"));
          },
        },
      },
    });
    await screen.findByRole("link", { name: RUN_ID });
    await user.selectOptions(screen.getByLabelText("Status"), "FAILED");
    await user.type(screen.getByLabelText("Search"), "invoice");
    await user.click(screen.getByRole("button", { name: "Apply filters" }));
    await waitFor(() => expect(seen.some((s) => s.includes("status=FAILED") && s.includes("q=invoice"))).toBe(true));
    await user.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() => expect(seen.some((s) => s.includes("cursor=c2"))).toBe(true));
    expect(backend.calls.length).toBeGreaterThan(2);
  });
});

describe("Run Explorer detail", () => {
  const detailRoutes = (actions = [makeAction()]) => ({
    [`GET /v1/runs/${RUN_ID}`]: () => json(makeRun()),
    [`GET /v1/runs/${RUN_ID}/actions`]: () => json(page(actions)),
    [`GET /v1/runs/${RUN_ID}/commands`]: () => json(page([makeCommand()])),
    [`GET /v1/runs/${RUN_ID}/artifacts`]: () =>
      json(page([{ id: "77777777-7777-4777-8777-777777777777", name: "report.pdf", media_type: "application/pdf", size_bytes: 10, storage_url: "https://s3.example.test/secret?sig=abc", presigned_url: "https://s3.example.test/x" }])),
  });

  it("shows run detail with links to Mission Control and Context Inspector", async () => {
    renderRuntime(<RunsPage />, { path: `/runs/${RUN_ID}`, route: "/runs/:id", backend: { routes: detailRoutes() } });
    expect(await screen.findByRole("link", { name: "Open Mission Control" })).toHaveAttribute("href", `/runs/${RUN_ID}/mission`);
    expect(screen.getByRole("link", { name: "Open Context Inspector" })).toHaveAttribute("href", `/runs/${RUN_ID}/context`);
  });

  it("does not render a storage URL for artifacts and downloads through the API route", async () => {
    const user = userEvent.setup();
    const { container } = renderRuntime(<RunsPage />, { path: `/runs/${RUN_ID}`, route: "/runs/:id", backend: { routes: detailRoutes() } });
    await user.click(await screen.findByRole("tab", { name: "Artifacts" }));
    const link = await screen.findByRole("link", { name: /Download/ });
    expect(link.getAttribute("href")).toBe("/v1/artifacts/77777777-7777-4777-8777-777777777777?download=true");
    expect(container.innerHTML).not.toContain("s3.example.test");
    expect(container.innerHTML).not.toContain("sig=abc");
  });

  it("shows an unresolved action and offers reconcile only with permission", async () => {
    const user = userEvent.setup();
    const uncertain = makeAction({ status: "NEEDS_RECONCILIATION" });
    const { unmount } = renderRuntime(<RunsPage />, { path: `/runs/${RUN_ID}`, route: "/runs/:id", backend: { permissions: ["run:read"], routes: detailRoutes([uncertain]) } });
    await user.click(await screen.findByRole("tab", { name: "Actions and attempts" }));
    expect(await screen.findByText(/needs the action:reconcile permission/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Reconcile" })).toBeNull();
    unmount();

    let body: unknown;
    let ifMatch: string | null = null;
    renderRuntime(<RunsPage />, {
      path: `/runs/${RUN_ID}`,
      route: "/runs/:id",
      backend: {
        permissions: ["run:read", "action:reconcile"],
        routes: {
          ...detailRoutes([uncertain]),
          [`POST /v1/actions/${ACTION_ID}/reconcile`]: async (req) => {
            body = await req.json();
            ifMatch = req.headers.get("if-match");
            return json({ id: "r1", action_id: ACTION_ID, state: "PERSISTED" }, 202);
          },
        },
      },
    });
    await user.click(await screen.findByRole("tab", { name: "Actions and attempts" }));
    await user.click(await screen.findByRole("button", { name: "Reconcile" }));
    const dialog = await screen.findByRole("dialog");
    await user.type(within(dialog).getByLabelText("Reason"), "checked");
    await user.click(within(dialog).getByRole("button", { name: "Request reconciliation" }));
    expect(await screen.findByText(/not resolved yet/)).toBeInTheDocument();
    expect(body).toEqual({ resolution: "VERIFY_NOW", reason: "checked" });
    expect(ifMatch).toBe('"3"');
  });

  it("marks a manually attested receipt as not verified", async () => {
    const user = userEvent.setup();
    const a = makeAction({ status: "VERIFIED", resolution_basis: "MANUAL_ATTESTATION", receipt: { external_reference: null, verification_state: "VERIFIED_SUCCESS", verified_at: null, attested: true } });
    renderRuntime(<RunsPage />, { path: `/runs/${RUN_ID}`, route: "/runs/:id", backend: { routes: detailRoutes([a]) } });
    await user.click(await screen.findByRole("tab", { name: "Actions and attempts" }));
    expect(await screen.findByText(/manual attestation, not verified/)).toBeInTheDocument();
    expect(document.querySelector('[data-status="verified"]')).toBeNull();
  });

  it("shows an audit export as pending until the status endpoint says READY", async () => {
    const user = userEvent.setup();
    renderRuntime(<RunsPage />, {
      path: `/runs/${RUN_ID}`,
      route: "/runs/:id",
      backend: {
        permissions: ["run:read", "audit:export"],
        routes: {
          ...detailRoutes(),
          "GET /v1/audit": () => json(page([{
            id: "a1", event_type: "run.admitted", occurred_at: "2025-01-01T10:00:00Z",
            actor_kind: "HUMAN", actor_principal_id: "principal-a", decision: "ALLOW",
            data: { server_only: "unrendered metadata" },
          }])),
          "POST /v1/audit/exports": () => json({ id: "ex-1", state: "REQUESTED", status_link: "/v1/audit/exports/ex-1" }, 202),
          "GET /v1/audit/exports/ex-1": () => json({ id: "ex-1", state: "RUNNING", status_link: "x" }),
        },
      },
    });
    await user.click(await screen.findByRole("tab", { name: "Audit" }));
    const audit = within(await screen.findByRole("table", { name: "Audit events for this run" }));
    expect(audit.getByText("HUMAN principal-a")).toBeInTheDocument();
    expect(audit.getByText("ALLOW")).toBeInTheDocument();
    expect(audit.queryByText("unrendered metadata")).toBeNull();
    await user.click(await screen.findByRole("button", { name: "Request audit export" }));
    expect(await screen.findByText(/It is not ready yet/)).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Download export" })).toBeNull();
  });

  it("shows the run as not found without revealing detail", async () => {
    renderRuntime(<RunsPage />, { path: `/runs/${RUN_ID}`, route: "/runs/:id", backend: { routes: { [`GET /v1/runs/${RUN_ID}`]: () => envelope("RESOURCE_NOT_FOUND", 404) } } });
    expect(await screen.findByText("Not found.")).toBeInTheDocument();
  });
});
