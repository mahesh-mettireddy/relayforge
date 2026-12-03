import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeAll, describe, expect, it } from "vitest";
import { ACTION_ID, envelope, json, makeAction, makeCommand, makeRun, page, renderRuntime, RUN_ID } from "../../testing/runtimeFixtures";
import { installEventsServer, makeEvent, sseMessage } from "../../testing/sseFixtures";
import MissionPage from "./index";

beforeAll(() => {
  // React Flow measures nodes with ResizeObserver, which jsdom lacks.
  class RO {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  globalThis.ResizeObserver = RO as unknown as typeof ResizeObserver;
  globalThis.DOMMatrixReadOnly ??= class {
    m22 = 1;
    constructor() {}
  } as unknown as typeof DOMMatrixReadOnly;
});

let server: ReturnType<typeof installEventsServer> | undefined;
afterEach(() => server?.restore());

const route = { path: `/runs/${RUN_ID}/mission`, route: "/runs/:id/mission" };

interface Setup {
  run?: ReturnType<typeof makeRun>;
  actions?: ReturnType<typeof makeAction>[];
  commands?: () => ReturnType<typeof makeCommand>[];
  permissions?: string[];
  extra?: Record<string, (req: Request) => Response | Promise<Response>>;
}

function setup(s: Setup = {}) {
  let run = s.run ?? makeRun();
  const view = renderRuntimeWithEvents({
    permissions: s.permissions ?? ["run:read", "run:steer", "run:cancel"],
    routes: {
      [`GET /v1/runs/${RUN_ID}`]: () => json(run),
      [`GET /v1/runs/${RUN_ID}/actions`]: () => json(page(s.actions ?? [makeAction()])),
      [`GET /v1/runs/${RUN_ID}/commands`]: () => json(page(s.commands?.() ?? [])),
      [`GET /v1/runs/${RUN_ID}/artifacts`]: () => json(page([])),
      ...s.extra,
    },
  });
  return { ...view, setRun: (r: typeof run) => (run = r) };
}

function renderRuntimeWithEvents(backend: { permissions: string[]; routes: Record<string, (req: Request) => Response | Promise<Response>> }) {
  // The backend is created inside renderRuntime, so install the events server lazily around its fetch.
  const view = renderRuntime(<MissionPage />, { ...route, backend });
  return view;
}

/** Installs the SSE server in front of a backend fetch. Must run before the page requests the stream. */
function withServer(fn: () => ReturnType<typeof setup>) {
  const original = globalThis.fetch;
  server = installEventsServer((i, init) => original(i, init));
  return fn();
}

describe("Mission Control states", () => {
  it("shows loading, then the page", async () => {
    setup();
    expect(screen.getByText("Loading Run")).toBeInTheDocument();
    expect(await screen.findByTestId("mission-header")).toBeInTheDocument();
  });

  it("shows denied, not found, error and unavailable states", async () => {
    const d = renderRuntime(<MissionPage />, { ...route, backend: { routes: { [`GET /v1/runs/${RUN_ID}`]: () => envelope("FORBIDDEN", 403) } } });
    expect(await screen.findByText("You do not have permission to view or change this.")).toBeInTheDocument();
    d.unmount();
    const n = renderRuntime(<MissionPage />, { ...route, backend: { routes: { [`GET /v1/runs/${RUN_ID}`]: () => envelope("RESOURCE_NOT_FOUND", 404) } } });
    expect(await screen.findByText("Not found.")).toBeInTheDocument();
    n.unmount();
    const e = renderRuntime(<MissionPage />, { ...route, backend: { routes: { [`GET /v1/runs/${RUN_ID}`]: () => envelope("INTERNAL", 500) } } });
    expect(await screen.findByText("Something went wrong")).toBeInTheDocument();
    e.unmount();
    renderRuntime(<MissionPage />, route);
    expect(await screen.findByTestId("unavailable")).toBeInTheDocument();
  });

  it("lists real runs without a run id, and shows an empty state", async () => {
    renderRuntime(<MissionPage />, { path: "/mission", route: "/mission", backend: { routes: { "GET /v1/runs": () => json(page([])) } } });
    expect(await screen.findByText("There are no runs in this workspace yet.")).toBeInTheDocument();
  });

  it("shows Unavailable for privacy and policy cards instead of invented values", async () => {
    setup();
    await screen.findByTestId("mission-header");
    expect(within(screen.getByRole("region", { name: "Privacy" })).getByText(/Unavailable/)).toBeInTheDocument();
    expect(within(screen.getByRole("region", { name: "Policy" })).getByText(/Unavailable/)).toBeInTheDocument();
  });
});

describe("Mission Control graph and list", () => {
  it("renders the same nodes in list and graph, selects by keyboard, reflects the node in the URL and opens the inspector", async () => {
    const user = userEvent.setup();
    const approval = makeAction({ status: "AWAITING_APPROVAL" });
    setup({ actions: [approval] });
    await screen.findByTestId("mission-header");
    await user.click(await screen.findByRole("button", { name: "List" }));
    const list = await screen.findByRole("list", { name: "Execution steps" });
    for (const kind of ["plan", "context", "policy", "tool", "approval"]) expect(list.querySelector(`[data-node-kind="${kind}"]`)).not.toBeNull();
    const approvalBtn = within(list.querySelector('[data-node-kind="approval"]') as HTMLElement).getByRole("button");
    approvalBtn.focus();
    await user.keyboard("{Enter}");
    const inspector = await screen.findByTestId("inspector");
    expect(within(inspector).getByRole("button", { name: "Open review drawer" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Graph" }));
    expect(await screen.findByRole("group", { name: /Execution graph/ })).toBeInTheDocument();
    expect(document.querySelector('[data-node-kind="approval"]')).not.toBeNull();
    await user.click(within(inspector).getByRole("button", { name: "Close" }));
    expect(screen.queryByTestId("inspector")).toBeNull();
  });

  it("a proposed action does not look completed", async () => {
    const user = userEvent.setup();
    setup({ actions: [makeAction({ status: "PROPOSED" })] });
    await user.click(await screen.findByRole("button", { name: "List" }));
    const list = await screen.findByRole("list", { name: "Execution steps" });
    expect(list.querySelector('[data-status="proposed"]')).not.toBeNull();
    expect(list.querySelector('[data-status="verified"]')).toBeNull();
  });
});

describe("Mission Control steering", () => {
  it("is role aware: disabled controls say why", async () => {
    setup({ permissions: ["run:read"] });
    await screen.findByTestId("mission-header");
    expect(screen.getByRole("button", { name: "Pause" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Cancel run" })).toBeDisabled();
    expect(screen.getByTestId("steering-reasons")).toHaveTextContent("Pause: needs the run:steer permission");
  });

  it("removes controls for a terminal run", async () => {
    setup({ run: makeRun({ status: "COMPLETED" }) });
    expect(await screen.findByText(/Steering controls are removed/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Pause" })).toBeNull();
  });

  it("separates acknowledgement from application: a pause stays pending, the status stays unchanged until the server says so", async () => {
    const user = userEvent.setup();
    let commands = [] as ReturnType<typeof makeCommand>[];
    let run = makeRun();
    let posted: { body: unknown; key: string | null } | undefined;
    const view = withServer(() =>
      setup({
        commands: () => commands,
        extra: {
          [`POST /v1/runs/${RUN_ID}/commands`]: async (req) => {
            posted = { body: await req.json(), key: req.headers.get("idempotency-key") };
            commands = [makeCommand()];
            return json(makeCommand(), 202);
          },
          [`GET /v1/runs/${RUN_ID}`]: () => json(run),
        },
      }),
    );
    await screen.findByTestId("mission-header");
    await waitFor(() => expect(server!.connections.length).toBe(1));
    await user.click(screen.getByRole("button", { name: "Pause" }));
    const list = await screen.findByRole("list", { name: "Commands" });
    expect(within(list).getByText(/Acknowledged and stored, not delivered or applied yet/)).toBeInTheDocument();
    expect(within(screen.getByTestId("mission-header")).queryByText("Paused")).toBeNull();
    expect(posted?.body).toEqual({ type: "PAUSE", expected_control_revision: 4, payload: {} });
    expect(posted?.key).toBeTruthy();
    expect(screen.getByRole("button", { name: "Pause" })).toBeDisabled();

    // The server applies it and says so through the stream.
    commands = [makeCommand({ state: "APPLIED", delivery: "DELIVERED", resolved_at: "2025-01-01T10:07:00Z" })];
    run = makeRun({ status: "PAUSED", revision: 5, last_event_sequence: 6 });
    act(() => server!.connections[0]!.push(sseMessage(makeEvent(6, "command.applied"))));
    await waitFor(() => expect(within(screen.getByRole("list", { name: "Commands" })).getByText("Applied")).toBeInTheDocument());
    await waitFor(() => expect(within(screen.getByTestId("mission-header")).getByText("PAUSED")).toBeInTheDocument());
    view.unmount();
  });

  it("requires a confirmation and states that revoke applies to this run only", async () => {
    const user = userEvent.setup();
    setup({ permissions: ["run:read", "run:revoke_capability"] });
    await user.click(await screen.findByRole("button", { name: "Revoke capability" }));
    expect(await screen.findByText(/applies to this run only/i)).toBeInTheDocument();
  });

  it("shows a conflict message and refreshes when the run changed", async () => {
    const user = userEvent.setup();
    setup({ extra: { [`POST /v1/runs/${RUN_ID}/cancel`]: () => json({ code: "REVISION_CONFLICT", message: "x", request_id: "req-9", retryable: false }, 409) } });
    await user.click(await screen.findByRole("button", { name: "Cancel run" }));
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Request cancel" }));
    expect(await within(dialog).findByText(/The run changed since you loaded it/)).toBeInTheDocument();
  });
});

describe("Mission Control live stream", () => {
  it("applies an event once when it is delivered twice, and ignores events for other runs", async () => {
    withServer(() => setup());
    await screen.findByTestId("mission-header");
    await waitFor(() => expect(server!.connections.length).toBe(1));
    expect(server!.connections[0]!.headers.get("Last-Event-ID")).toBe("5");
    const ev = makeEvent(6, "run.status_changed");
    act(() => {
      server!.connections[0]!.push(sseMessage(ev));
      server!.connections[0]!.push(sseMessage(ev));
      server!.connections[0]!.push(sseMessage({ ...makeEvent(7, "run.status_changed"), run_id: "other-run" }));
    });
    const user = userEvent.setup();
    await user.click(await screen.findByRole("tab", { name: "Timeline" }));
    await waitFor(() => expect(screen.getAllByText("run.status_changed")).toHaveLength(1));
    expect(screen.getByText("#6")).toBeInTheDocument();
    expect(screen.queryByText("#7")).toBeNull();
  });

  it("never renders event data payloads", async () => {
    withServer(() => setup());
    await screen.findByTestId("mission-header");
    await waitFor(() => expect(server!.connections.length).toBe(1));
    act(() => server!.connections[0]!.push(sseMessage(makeEvent(6, "action.status_changed", { data: { password: "hunter2-secret", args: { ssn: "123-45-6789" } } as never }))));
    await waitFor(() => expect(screen.getByText("#6")).toBeInTheDocument());
    expect(document.body.innerHTML).not.toContain("hunter2");
    expect(document.body.innerHTML).not.toContain("123-45-6789");
  });

  it("shows a stale warning with the last event time on disconnect, then reconnects with Last-Event-ID", async () => {
    withServer(() => setup());
    await screen.findByTestId("mission-header");
    await waitFor(() => expect(server!.connections.length).toBe(1));
    act(() => server!.connections[0]!.push(sseMessage(makeEvent(6, "plan.revised"))));
    await waitFor(() => expect(screen.getByTestId("mission-header")).toHaveTextContent("2025-01-01 10:06:06 UTC"));
    act(() => server!.connections[0]!.end());
    const warn = await screen.findByTestId("stale-warning");
    expect(warn).toHaveTextContent("2025-01-01T10:06:06Z");
    await waitFor(() => expect(server!.connections.length).toBe(2), { timeout: 4000 });
    expect(server!.connections[1]!.headers.get("Last-Event-ID")).toBe("6");
    await waitFor(() => expect(screen.getByTestId("stream-state")).toHaveTextContent("Connected"));
    expect(screen.queryByTestId("stale-warning")).toBeNull();
  });

  it("shows a visible message when the snapshot read is refused with 403", async () => {
    let reads = 0;
    withServer(() => setup({ extra: { [`GET /v1/runs/${RUN_ID}`]: () => (++reads === 1 ? json(makeRun()) : envelope("FORBIDDEN", 403)) } }));
    await screen.findByTestId("mission-header");
    expect(await screen.findByTestId("stream-forbidden")).toHaveTextContent("403");
    expect(screen.getByTestId("stream-state")).toHaveTextContent("Closed");
  });

  it("resynchronises from a new snapshot when the server asks for it", async () => {
    withServer(() => setup());
    await screen.findByTestId("mission-header");
    await waitFor(() => expect(server!.connections.length).toBe(1));
    act(() => server!.connections[0]!.push("event: stream.snapshot_required\ndata: {}\n\n"));
    expect(await screen.findByText(/resynchronised from a new snapshot/, undefined, { timeout: 4000 })).toBeInTheDocument();
  });
});

describe("Mission Control approval review", () => {
  const approval = {
    id: "88888888-8888-4888-8888-888888888888",
    action_id: ACTION_ID,
    run_id: RUN_ID,
    status: "PENDING",
    effective_status: "PENDING",
    stale_reason: null,
    action_hash: "a".repeat(64),
    hash_version: 1,
    review: { operation: "crm.update_contact", destination: "crm.example.test", risk_class: "MEDIUM", material_arguments: { email: "j***@example.test", nested: { a: 1 } }, desired_outcome: "Contact updated", justification: "Customer asked", evidence: [] },
    bound_resources: [],
    dependency_vector_hash: "b".repeat(64),
    maker: { id: "someone-else", display_name: "Maker", kind: "HUMAN" },
    expires_at: "2025-01-02T10:00:00Z",
    revision: 7,
    created_at: "2025-01-01T10:00:00Z",
    decisions: [],
  };
  const routes = {
    "GET /v1/approvals": () => json(page([approval])),
    [`GET /v1/approvals/${approval.id}`]: () => json(approval),
  };

  async function open(user: ReturnType<typeof userEvent.setup>) {
    await user.click(await screen.findByRole("button", { name: "List" }));
    const list = await screen.findByRole("list", { name: "Execution steps" });
    await user.click(within(list.querySelector('[data-node-kind="approval"]') as HTMLElement).getByRole("button"));
    await user.click(await screen.findByRole("button", { name: "Open review drawer" }));
    return screen.findByRole("dialog");
  }

  it("shows exact review fields and enables decisions only for an authorized independent reviewer", async () => {
    const user = userEvent.setup();
    setup({ actions: [makeAction({ status: "AWAITING_APPROVAL" })], permissions: ["run:read", "approval:decide"], extra: routes });
    const dialog = await open(user);
    expect(await within(dialog).findByText("crm.example.test")).toBeInTheDocument();
    expect(within(dialog).getByText("j***@example.test")).toBeInTheDocument();
    expect(within(dialog).getByText("Not shown (structured value)")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Approve" })).toBeEnabled();
  });

  it("disables decisions with the maker/checker reason for the requester", async () => {
    const user = userEvent.setup();
    setup({
      actions: [makeAction({ status: "AWAITING_APPROVAL" })],
      permissions: ["run:read", "approval:decide"],
      extra: { ...routes, [`GET /v1/approvals/${approval.id}`]: () => json({ ...approval, maker: { id: "p-1", display_name: "Me", kind: "HUMAN" } }) },
    });
    const dialog = await open(user);
    expect(await within(dialog).findByTestId("approval-why")).toHaveTextContent("maker/checker");
    expect(within(dialog).getByRole("button", { name: "Approve" })).toBeDisabled();
  });

  it("does not claim approval until the status is read back", async () => {
    const user = userEvent.setup();
    setup({
      actions: [makeAction({ status: "AWAITING_APPROVAL" })],
      permissions: ["run:read", "approval:decide"],
      extra: { ...routes, [`POST /v1/approvals/${approval.id}/decision`]: () => json({ ...approval, status: "APPROVED" }) },
    });
    const dialog = await open(user);
    await user.click(await within(dialog).findByRole("button", { name: "Approve" }));
    const confirm = await screen.findAllByRole("dialog");
    const c = confirm[confirm.length - 1]!;
    await user.type(within(c).getByLabelText("Reason"), "looks right");
    await user.click(within(c).getByRole("button", { name: "Approve" }));
    expect(await screen.findByText(/It is still pending, so nothing is approved yet/)).toBeInTheDocument();
  });
});
