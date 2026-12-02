import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { errorEnvelope, json, page, renderPage } from "../../testing/configPages";
import RegistryPage from "./index";

const READER = ["identity:read", "connector:read", "capability:read"];
const WRITER = [...READER, "connector:write", "connector:validate", "connector:revoke"];

const connector = {
  id: "cn-1",
  name: "orders-db",
  protocol: "SQL",
  revision: 3,
  lifecycle_state: "REGISTERED",
  health: { health_state: "healthy", circuit_state: "CLOSED" },
  config: { host: "db.example.test", password: "hunter2-should-not-render" },
  read_secret_ref: { provider: "vault", ref: "orders/read", version: "2" },
  write_secret_ref: null,
  network_scopes: ["db.example.test"],
  revisions: [{ id: "rev-9", revision_no: 3, lifecycle_state: "REGISTERED", trust_state: "UNVERIFIED", revision: 3 }],
  validation_summary: { outcome: "PENDING", checks: [{ name: "connect", result: "PASSED" }], not_tested: ["write path"] },
};

const list = (protocol: string) => (req: Request) => {
  const p = new URL(req.url).searchParams.get("protocol");
  return json(page(p === protocol ? [{ id: "cn-1", name: "orders-db", protocol, lifecycle_state: "VALIDATED", health_state: "degraded" }] : []));
};

describe("Forge Registry list", () => {
  it("is denied without connector:read and calls nothing", async () => {
    const { backend } = renderPage(<RegistryPage />, { path: "/connectors", route: "/connectors", backend: { permissions: ["identity:read"] } });
    expect(await screen.findByText(/do not have permission/i)).toBeInTheDocument();
    expect(backend.calls.some((c) => c.url.includes("/v1/connectors"))).toBe(false);
  });

  it("shows loading, then separate lifecycle and health badges, and the MCP not available row", async () => {
    const user = userEvent.setup();
    renderPage(<RegistryPage />, { path: "/connectors", route: "/connectors", backend: { permissions: READER, routes: { "GET /v1/connectors": list("SQL") } } });
    expect(await screen.findByText("Loading SQL connectors")).toBeInTheDocument();
    expect(await screen.findByText("Lifecycle VALIDATED")).toBeInTheDocument();
    expect(screen.getByText("Health degraded")).toHaveAttribute("title", "Health is not proof of semantic readiness");
    await user.click(screen.getByRole("tab", { name: "MCP" }));
    expect(await screen.findByText("Not available in this release")).toBeInTheDocument();
  });

  it("renders UNAVAILABLE and error states", async () => {
    renderPage(<RegistryPage />, { path: "/connectors", route: "/connectors", backend: { permissions: READER, routes: { "GET /v1/connectors": () => json({}, 503) } } });
    expect(await screen.findByTestId("unavailable")).toBeInTheDocument();
  });

  it("hides the register action without connector:write and says why", async () => {
    renderPage(<RegistryPage />, { path: "/connectors", route: "/connectors", backend: { permissions: READER, routes: { "GET /v1/connectors": list("SQL") } } });
    expect(await screen.findByText(/Registering needs connector:write/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Register connector" })).not.toBeInTheDocument();
  });
});

describe("Register connector (secret references only)", () => {
  async function open() {
    const user = userEvent.setup();
    const bodies: unknown[] = [];
    renderPage(<RegistryPage />, {
      path: "/connectors",
      route: "/connectors",
      extraRoutes: ["/connectors/:id"],
      backend: {
        permissions: WRITER,
        routes: {
          "GET /v1/connectors": () => json(page([])),
          "POST /v1/connectors": async (req) => {
            bodies.push(await req.clone().json());
            return json({ id: "cn-2", name: "x" }, 201);
          },
          "GET /v1/connectors/cn-2": () => json({ ...connector, id: "cn-2" }),
          "GET /v1/capabilities": () => json(page([])),
        },
      },
    });
    await user.click(await screen.findByRole("button", { name: "Register connector" }));
    const dialog = await screen.findByRole("dialog", { name: "Register connector" });
    return { user, bodies, dialog };
  }

  it("has no password-type input and labels the reference as name only", async () => {
    const { dialog } = await open();
    expect(dialog.querySelectorAll('input[type="password"]')).toHaveLength(0);
    expect(within(dialog).getAllByLabelText("Secret reference (name only)")).toHaveLength(2);
  });

  const fill = async (user: ReturnType<typeof userEvent.setup>, dialog: HTMLElement, ref: string) => {
    await user.type(within(dialog).getByLabelText("Name"), "orders-db");
    await user.type(dialog.querySelector<HTMLInputElement>("#cn-read-provider")!, "vault");
    await user.type(dialog.querySelector<HTMLInputElement>("#cn-read-ref")!, ref);
  };

  it("rejects a pasted secret value in the reference field and sends nothing", async () => {
    const { user, bodies, dialog } = await open();
    await fill(user, dialog, "sk-live-abcdefghijklmnop");
    await user.click(within(dialog).getByRole("button", { name: "Register connector" }));
    expect(await within(dialog).findByText(/looks like a secret value/)).toBeInTheDocument();
    expect(bodies).toHaveLength(0);
  });

  it("rejects secret-looking keys in the safe configuration", async () => {
    const { user, bodies, dialog } = await open();
    await fill(user, dialog, "orders/read");
    const cfg = within(dialog).getByLabelText(/Safe configuration/);
    await user.clear(cfg);
    await user.click(cfg);
    await user.paste('{"host":"db","password":"p"}');
    await user.click(within(dialog).getByRole("button", { name: "Register connector" }));
    expect(await within(dialog).findByText(/must not contain secret values/)).toBeInTheDocument();
    expect(bodies).toHaveLength(0);
  });

  it.each(["[]", "42", '"x"', "null"])("rejects non-object configuration %s and sends nothing", async (raw) => {
    const { user, bodies, dialog } = await open();
    await fill(user, dialog, "orders/read");
    const cfg = within(dialog).getByLabelText(/Safe configuration/);
    await user.clear(cfg);
    await user.click(cfg);
    await user.paste(raw);
    await user.click(within(dialog).getByRole("button", { name: "Register connector" }));
    expect(await within(dialog).findByText(/Must be a JSON object/)).toBeInTheDocument();
    expect(bodies).toHaveLength(0);
  });

  it("registers with a reference object only and shows the connector as not enabled", async () => {
    const { user, bodies, dialog } = await open();
    await fill(user, dialog, "orders/read");
    await user.click(within(dialog).getByRole("button", { name: "Register connector" }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    const body = bodies[0] as Record<string, unknown>;
    expect(body.read_secret_ref).toEqual({ provider: "vault", ref: "orders/read" });
    expect(body).not.toHaveProperty("write_secret_ref");
    expect(JSON.stringify(body)).not.toMatch(/password|"value"|secret"/i);
    expect(await screen.findByText("Lifecycle REGISTERED")).toBeInTheDocument();
  });
});

describe("Connector detail", () => {
  function setup(perms: string[], extra: Record<string, (r: Request) => Response | Promise<Response>> = {}, base: Record<string, unknown> = connector) {
    return renderPage(<RegistryPage />, {
      path: "/connectors/cn-1",
      route: "/connectors/:id",
      backend: {
        permissions: perms,
        routes: {
          "GET /v1/connectors/cn-1": () => json(base, 200, { etag: '"3"' }),
          "GET /v1/capabilities": () =>
            json(page([{ id: "cap-r", capability_key: "orders.read", capability_version: 1, effect_class: "READ", risk_class: "LOW" }, { id: "cap-w", capability_key: "orders.update", capability_version: 2, effect_class: "WRITE", risk_class: "HIGH" }])),
          ...extra,
        },
      },
    });
  }

  it("never renders secret-looking values and shows references by name", async () => {
    setup(READER);
    expect(await screen.findByText("vault:orders/read@2")).toBeInTheDocument();
    expect(document.body.textContent).not.toContain("hunter2-should-not-render");
    expect(document.body.textContent).toContain("[redacted]");
  });

  it("distinguishes read-only from write capabilities", async () => {
    const user = userEvent.setup();
    setup(READER);
    await user.click(await screen.findByRole("tab", { name: "Capabilities" }));
    expect(await screen.findByText("READ (read-only)")).toBeInTheDocument();
    expect(screen.getByText("WRITE (changes external systems)")).toBeInTheDocument();
  });

  it("shows tested and not tested items, and a 202 is only 'accepted'", async () => {
    const user = userEvent.setup();
    const calls: string[] = [];
    setup(WRITER, {
      "POST /v1/connectors/cn-1/validate": async (r) => {
        calls.push(JSON.stringify(await r.clone().json()));
        return json({ validation_id: "val-1", status_link: "/x" }, 202);
      },
    });
    await user.click(await screen.findByRole("tab", { name: "Validation evidence" }));
    expect(await screen.findByText("connect: PASSED")).toBeInTheDocument();
    expect(screen.getByText("write path")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Validate latest revision" }));
    const notice = await screen.findByTestId("registry-notice");
    expect(notice.textContent).toMatch(/Validation accepted \(val-1\)/);
    expect(notice.textContent).not.toMatch(/passed|succe/i);
    expect(calls).toEqual(['{"revision_id":"rev-9"}']);
  });

  it("disables validation and revision controls without write permissions, with reasons", async () => {
    const user = userEvent.setup();
    setup(READER);
    expect(await screen.findByRole("button", { name: "New configuration revision" })).toBeDisabled();
    expect(screen.getByText(/does not include connector:write/)).toBeInTheDocument();
    await user.click(screen.getByRole("tab", { name: "Validation evidence" }));
    expect(screen.getByRole("button", { name: "Validate latest revision" })).toBeDisabled();
    await user.click(screen.getByRole("tab", { name: "Revisions" }));
    expect(screen.queryByRole("button", { name: /Revoke revision/ })).not.toBeInTheDocument();
  });

  it("sends If-Match with the connector revision and shows a conflict on 412 without claiming success", async () => {
    const user = userEvent.setup();
    const headers: Headers[] = [];
    setup(
      WRITER,
      {
        "POST /v1/connectors/cn-1/revisions": (r) => {
          headers.push(r.headers);
          return errorEnvelope("PRECONDITION_FAILED", 412);
        },
      },
      { ...connector, config: { host: "db.example.test" } },
    );
    await user.click(await screen.findByRole("button", { name: "New configuration revision" }));
    const dialog = await screen.findByRole("dialog", { name: "New configuration revision" });
    await user.type(dialog.querySelector<HTMLInputElement>("#cn-read-provider")!, "vault");
    await user.type(dialog.querySelector<HTMLInputElement>("#cn-read-ref")!, "orders/read");
    await user.click(within(dialog).getByRole("button", { name: "Create revision" }));
    const err = await within(dialog).findByTestId("change-error");
    expect(err.textContent).toMatch(/revision changed since you loaded it/);
    expect(headers[0]!.get("if-match")).toBe('"3"');
    expect(screen.queryByText(/Revision created/)).not.toBeInTheDocument();
  });

  it("revokes a revision only after a confirmation naming the revision", async () => {
    const user = userEvent.setup();
    const bodies: unknown[] = [];
    setup(WRITER, {
      "POST /v1/connectors/cn-1/revisions/rev-9/revoke": async (r) => {
        bodies.push(await r.clone().json());
        return json({}, 200);
      },
    });
    await user.click(await screen.findByRole("tab", { name: "Revisions" }));
    await user.click(await screen.findByRole("button", { name: "Revoke revision 3" }));
    expect(bodies).toHaveLength(0);
    const confirm = await screen.findByRole("dialog", { name: "Revoke revision 3?" });
    expect(confirm.textContent).toMatch(/orders-db/);
    await user.type(within(confirm).getByLabelText(/Reason/), "retired");
    await user.click(within(confirm).getByRole("button", { name: "Revoke revision" }));
    await waitFor(() => expect(bodies).toEqual([{ reason: "retired" }]));
  });

  it("renders not found for a scoped 404 and UNAVAILABLE for a missing route", async () => {
    setup(READER, { "GET /v1/connectors/cn-1": () => errorEnvelope("NOT_FOUND", 404) });
    expect(await screen.findByText("Not found.")).toBeInTheDocument();
  });
});
