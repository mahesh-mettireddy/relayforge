import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";
import { ThemeProvider } from "../../theme/theme";
import { createFakeBackend, TestSession } from "../../testing/session";
import SettingsPage from ".";

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const err = (status: number, code = "STATE_CONFLICT") => json({ code, message: "internal detail", request_id: "req-5", retryable: false }, status);

function renderSettings(permissions: string[], routes: NonNullable<Parameters<typeof createFakeBackend>[0]>["routes"] = {}) {
  const backend = createFakeBackend({ permissions, routes });
  render(
    <MemoryRouter>
      <ThemeProvider>
        <TestSession backend={backend}>
          <SettingsPage />
        </TestSession>
      </ThemeProvider>
    </MemoryRouter>,
  );
  return backend;
}
const openTab = async (name: string) => userEvent.click(await screen.findByRole("tab", { name }));
const member = (over: Record<string, unknown> = {}) => ({ id: "m-1", principal_id: "p-9", role_key: "operator", status: "ACTIVE", revision: 3, ...over });

describe("Settings role gating and profile", () => {
  it("shows identity and only the profile tab without admin permissions", async () => {
    renderSettings(["identity:read"]);
    expect(await screen.findByText("Test User")).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Profile and preferences" })).toBeInTheDocument();
    for (const t of ["Members", "Retention and quotas", "Audit export"]) expect(screen.queryByRole("tab", { name: t })).toBeNull();
    expect(screen.getByRole("list", { name: "Permissions" })).toHaveTextContent("identity:read");
  });

  it("shows admin tabs only with the matching permissions and persists only the theme", async () => {
    renderSettings(["identity:read", "membership:read", "workspace:read", "audit:export"]);
    for (const t of ["Members", "Retention and quotas", "Audit export"]) expect(await screen.findByRole("tab", { name: t })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("radio", { name: "Dark" }));
    expect(window.localStorage.getItem("rf.theme")).toBe("dark");
    expect(Object.keys(window.localStorage)).toEqual(["rf.theme"]);
  });
});

describe("Members", () => {
  it("revokes only after confirmation, with If-Match and a reason", async () => {
    let patched: Request | undefined;
    let body: unknown;
    renderSettings(["identity:read", "membership:read", "membership:write"], {
      "GET /v1/memberships": () => json({ items: [member()], next_cursor: null }),
      "PATCH /v1/memberships/m-1": async (req) => {
        patched = req.clone();
        body = await req.json();
        return json(member({ status: "REVOKED" }));
      },
    });
    await openTab("Members");
    await userEvent.click(await screen.findByRole("button", { name: /^Revoke p-9/ }));
    const dialog = await screen.findByRole("dialog", { name: "Revoke member" });
    expect(patched).toBeUndefined();
    // Cancel makes no call.
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(patched).toBeUndefined();
    await userEvent.click(await screen.findByRole("button", { name: /^Revoke p-9/ }));
    const d2 = await screen.findByRole("dialog", { name: "Revoke member" });
    expect(within(d2).getByRole("button", { name: "Revoke member" })).toBeDisabled();
    await userEvent.type(within(d2).getByLabelText("Reason (required)"), "left the team");
    await userEvent.click(within(d2).getByRole("button", { name: "Revoke member" }));
    await waitFor(() => expect(patched).toBeDefined());
    expect(patched!.headers.get("if-match")).toBe('"3"');
    expect(patched!.headers.get("idempotency-key")).toBeTruthy();
    expect(body).toEqual({ status: "REVOKED", reason: "left the team" });
  });

  it("disables revoke without membership:write, and when the revision is unknown", async () => {
    renderSettings(["identity:read", "membership:read"], {
      "GET /v1/memberships": () => json({ items: [member()], next_cursor: null }),
    });
    await openTab("Members");
    expect(await screen.findByRole("button", { name: /Disabled: Needs the membership:write permission/ })).toBeDisabled();
    expect(screen.getByText(/Adding members needs the membership:write permission/)).toBeInTheDocument();
  });

  it("disables revoke when the revision is unknown", async () => {
    renderSettings(["identity:read", "membership:read", "membership:write"], {
      "GET /v1/memberships": () => json({ items: [member({ revision: undefined })], next_cursor: null }),
    });
    await openTab("Members");
    expect(await screen.findByRole("button", { name: /Revision is UNKNOWN/ })).toBeDisabled();
  });

  it("shows a conflict message on 412 without claiming success", async () => {
    renderSettings(["identity:read", "membership:read", "membership:write"], {
      "GET /v1/memberships": () => json({ items: [member()], next_cursor: null }),
      "PATCH /v1/memberships/m-1": () => err(412, "PRECONDITION_FAILED"),
    });
    await openTab("Members");
    await userEvent.click(await screen.findByRole("button", { name: /^Revoke p-9/ }));
    const d = await screen.findByRole("dialog");
    await userEvent.type(within(d).getByLabelText("Reason (required)"), "x");
    await userEvent.click(within(d).getByRole("button", { name: "Revoke member" }));
    expect(await within(d).findByRole("alert")).toHaveTextContent(/changed since the list was loaded/);
    expect(screen.queryByText("Member revoked.")).toBeNull();
    expect(d).not.toHaveTextContent("internal detail");
  });

  it("renders empty, unavailable and denied states", async () => {
    renderSettings(["identity:read", "membership:read"], { "GET /v1/memberships": () => json({ items: [], next_cursor: null }) });
    await openTab("Members");
    expect(await screen.findByText("No members")).toBeInTheDocument();
  });

  it("renders unavailable when memberships are not served", async () => {
    renderSettings(["identity:read", "membership:read"]);
    await openTab("Members");
    expect(await screen.findByTestId("unavailable")).toHaveTextContent("GET /v1/memberships");
  });

  it("renders denied on 403", async () => {
    renderSettings(["identity:read", "membership:read"], { "GET /v1/memberships": () => err(403, "FORBIDDEN") });
    await openTab("Members");
    expect(await screen.findByText("You do not have permission to view or change this.")).toBeInTheDocument();
  });

  it("renders an error with the request id on 500", async () => {
    renderSettings(["identity:read", "membership:read"], { "GET /v1/memberships": () => err(500, "INTERNAL") });
    await openTab("Members");
    expect(await screen.findByText("req-5")).toBeInTheDocument();
  });
});

describe("Retention and quotas", () => {
  const settings = { revision: 8, quotas: { max_concurrent_runs: 4, max_runs_per_hour: null, max_artifact_bytes_each: null, max_artifact_bytes_total: null }, retention_days: { evidence: 365 }, run_budget_ceilings: { COST: "10.50" } };

  it("shows unset quotas as not set rather than zero and saves with an explicit revision after confirmation", async () => {
    let patch: Request | undefined;
    let body: unknown;
    renderSettings(["identity:read", "workspace:read", "workspace:write"], {
      "GET /v1/workspace-settings": () => json(settings),
      "PATCH /v1/workspace-settings": async (req) => {
        patch = req.clone();
        body = await req.json();
        return json({ ...settings, revision: 9 });
      },
    });
    await openTab("Retention and quotas");
    const perHour = await screen.findByLabelText("Maximum runs per hour");
    expect(perHour).toHaveValue("");
    expect(perHour).toHaveAttribute("placeholder", "NOT SET");
    expect(screen.getByLabelText("Maximum concurrent runs")).toHaveValue("4");
    expect(screen.getByText(/Revision:/)).toHaveTextContent("8");
    const review = screen.getByRole("button", { name: "Review changes" });
    expect(review).toBeDisabled();
    await userEvent.type(perHour, "60");
    await userEvent.click(review);
    expect(patch).toBeUndefined();
    const dialog = await screen.findByRole("dialog", { name: "Save workspace settings" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(patch).toBeDefined());
    expect(patch!.headers.get("if-match")).toBe('"8"');
    expect(body).toEqual({ quotas: { max_runs_per_hour: 60 } });
  });

  it("keeps budget ceilings as decimal strings and rejects non-decimal input", async () => {
    let body: unknown;
    renderSettings(["identity:read", "workspace:read", "workspace:write"], {
      "GET /v1/workspace-settings": () => json(settings),
      "PATCH /v1/workspace-settings": async (req) => {
        body = await req.json();
        return json({ ...settings, revision: 9 });
      },
    });
    await openTab("Retention and quotas");
    const cost = await screen.findByLabelText("COST");
    expect(cost).toHaveValue("10.50");
    await userEvent.clear(cost);
    await userEvent.type(cost, "1e3");
    expect(screen.getByRole("alert")).toHaveTextContent(/decimal numbers/);
    expect(screen.getByRole("button", { name: "Review changes" })).toBeDisabled();
    await userEvent.clear(cost);
    await userEvent.type(cost, "12.250");
    await userEvent.click(screen.getByRole("button", { name: "Review changes" }));
    await userEvent.click(within(await screen.findByRole("dialog", { name: "Save workspace settings" })).getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(body).toEqual({ run_budget_ceilings: { COST: "12.250" } }));
  });

  it("warns that shortening retention is destructive", async () => {
    renderSettings(["identity:read", "workspace:read", "workspace:write"], { "GET /v1/workspace-settings": () => json(settings) });
    await openTab("Retention and quotas");
    const input = await screen.findByLabelText("evidence");
    await userEvent.clear(input);
    await userEvent.type(input, "30");
    await userEvent.click(screen.getByRole("button", { name: "Review changes" }));
    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent(/cannot be restored/);
  });

  it("shows a revision conflict on 412 and does not claim the save", async () => {
    renderSettings(["identity:read", "workspace:read", "workspace:write"], {
      "GET /v1/workspace-settings": () => json(settings),
      "PATCH /v1/workspace-settings": () => err(412, "PRECONDITION_FAILED"),
    });
    await openTab("Retention and quotas");
    await userEvent.type(await screen.findByLabelText("Maximum runs per hour"), "5");
    await userEvent.click(screen.getByRole("button", { name: "Review changes" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(within(dialog).getByRole("button", { name: "Save settings" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(/Nothing was saved/);
  });

  it("is read only without workspace:write and when the revision is unknown", async () => {
    renderSettings(["identity:read", "workspace:read"], { "GET /v1/workspace-settings": () => json({ ...settings, revision: undefined }) });
    await openTab("Retention and quotas");
    expect(await screen.findByLabelText("Maximum concurrent runs")).toBeDisabled();
    expect(screen.getByText(/needs the workspace:write permission/)).toBeInTheDocument();
    expect(screen.getByText(/Revision:/)).toHaveTextContent("UNKNOWN");
  });

  it("renders unavailable", async () => {
    renderSettings(["identity:read", "workspace:read"]);
    await openTab("Retention and quotas");
    expect(await screen.findByTestId("unavailable")).toHaveTextContent("GET /v1/workspace-settings");
  });
});

describe("Audit export", () => {
  const fillWindow = async () => {
    await userEvent.type(await screen.findByLabelText(/^From/), "2025-01-01T00:00");
    await userEvent.type(screen.getByLabelText(/^To/), "2025-01-02T00:00");
  };

  it("requires a time window and sends nothing without it", async () => {
    let posts = 0;
    renderSettings(["identity:read", "audit:export"], { "POST /v1/audit/exports": () => (posts++, json({ id: "ex-1", state: "REQUESTED" }, 202)) });
    await openTab("Audit export");
    await userEvent.click(await screen.findByRole("button", { name: "Request export" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/Choose a From time/);
    expect(posts).toBe(0);
  });

  it("reports acceptance as not complete and sends the idempotency key", async () => {
    let post: Request | undefined;
    renderSettings(["identity:read", "audit:export"], {
      "POST /v1/audit/exports": (req) => {
        post = req.clone();
        return json({ id: "ex-1", state: "REQUESTED", status_link: "/v1/audit/exports/ex-1" }, 202);
      },
    });
    await openTab("Audit export");
    await fillWindow();
    await userEvent.click(await screen.findByRole("button", { name: "Request export" }));
    expect(await screen.findByText(/It is not complete until the state is READY/)).toBeInTheDocument();
    expect(screen.getByText("ex-1")).toBeInTheDocument();
    expect(screen.getByText("REQUESTED")).toBeInTheDocument();
    expect(post!.headers.get("idempotency-key")).toBeTruthy();
    expect(Object.keys(((await post!.json()) as { filter: object }).filter).sort()).toEqual(["from", "to"]);
  });

  it("shows unavailable when the endpoint is not served", async () => {
    renderSettings(["identity:read", "audit:export"]);
    await openTab("Audit export");
    await fillWindow();
    await userEvent.click(await screen.findByRole("button", { name: "Request export" }));
    expect(await screen.findByTestId("unavailable")).toHaveTextContent("POST /v1/audit/exports");
  });

  it("shows a denial message on 403", async () => {
    renderSettings(["identity:read", "audit:export"], { "POST /v1/audit/exports": () => err(403, "FORBIDDEN") });
    await openTab("Audit export");
    await fillWindow();
    await userEvent.click(await screen.findByRole("button", { name: "Request export" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/do not have permission/);
  });
});
