import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { queryKeys } from "../api/queryKeys";
import { ES_CONNECTING } from "../features/runStream";
import { envelope, json, makeEvent, makeRun, ME_BODY, routedFetch, RUN_ID } from "../testing/fixtures";
import { renderApp } from "../testing/render";

const me = { "GET /v1/me": () => json(ME_BODY) };
afterEach(() => {
  Reflect.deleteProperty(globalThis, "EventSource");
});

describe("Run Explorer list", () => {
  it("renders runs from GET /v1/runs and paginates with the opaque cursor", async () => {
    const seen: (string | null)[] = [];
    const { fetch } = routedFetch({
      ...me,
      "GET /v1/runs": (req) => {
        const cursor = new URL(req.url).searchParams.get("cursor");
        seen.push(cursor);
        return cursor
          ? json({ items: [makeRun({ id: "44444444-4444-4444-8444-444444444444", status: "FAILED", goal: "Second page" })], next_cursor: null })
          : json({ items: [makeRun({ goal: "First page" })], next_cursor: "cur-1" });
      },
    });
    renderApp("/runs", fetch);
    const table = await screen.findByTestId("runs-table");
    expect(within(table).getByText("First page")).toBeInTheDocument();
    expect(within(table).getByText("EXECUTING")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Load more" }));
    expect(await within(table).findByText("Second page")).toBeInTheDocument();
    expect(within(table).getByText("FAILED")).toBeInTheDocument();
    expect(seen).toEqual([null, "cur-1"]);
    expect(screen.getByText(/2 runs loaded, end of list/)).toBeInTheDocument();
  });

  it("passes the status filter to the API", async () => {
    const statuses: (string | null)[] = [];
    const { fetch } = routedFetch({
      ...me,
      "GET /v1/runs": (req) => {
        statuses.push(new URL(req.url).searchParams.get("status"));
        return json({ items: [], next_cursor: null });
      },
    });
    renderApp("/runs", fetch);
    await screen.findByText("No runs");
    await userEvent.selectOptions(screen.getByLabelText("Status"), "PAUSED");
    expect(await screen.findByText("No run matches these filters.")).toBeInTheDocument();
    expect(statuses).toEqual([null, "PAUSED"]);
  });

  it("shows the empty state as empty, not as zero metrics", async () => {
    const { fetch } = routedFetch({ ...me, "GET /v1/runs": () => json({ items: [], next_cursor: null }) });
    renderApp("/runs", fetch);
    expect(await screen.findByText("This workspace has no runs yet.")).toBeInTheDocument();
  });

  it("shows a permission state for 403 without revealing anything else", async () => {
    const { fetch } = routedFetch({ ...me, "GET /v1/runs": () => envelope("FORBIDDEN", 403) });
    renderApp("/runs", fetch);
    expect(await screen.findByText("You do not have permission to view or change this.")).toBeInTheDocument();
    expect(document.body.textContent).not.toContain("internal detail");
  });

  it("shows the request ID on a server error", async () => {
    const { fetch } = routedFetch({ ...me, "GET /v1/runs": () => json({ code: "INTERNAL_ERROR", message: "x", request_id: "req-9", retryable: true }, 500) });
    renderApp("/runs", fetch);
    expect(await screen.findByText("req-9")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
  });
});

describe("Run detail", () => {
  it("renders the snapshot, budgets and commands", async () => {
    const { fetch } = routedFetch({
      ...me,
      [`GET /v1/runs/${RUN_ID}`]: () => json(makeRun({ goal: "Detail goal", pause_requested: true, pause_reason: "ops" })),
      [`GET /v1/runs/${RUN_ID}/commands`]: () =>
        json({ items: [{ command_id: "55555555-5555-4555-8555-555555555555", command_seq: 1, type: "PAUSE", state: "DELIVERED", reject_reason_code: null, created_at: "2030-01-01T00:00:00Z", delivered_at: null, resolved_at: null, delivery: "DELIVERED", links: { run: { href: "/x" } } }], next_cursor: null }),
    });
    renderApp(`/runs/${RUN_ID}`, fetch);
    const fields = await screen.findByTestId("run-fields");
    expect(within(fields).getByText("Detail goal")).toBeInTheDocument();
    expect(within(fields).getByText("Yes: ops")).toBeInTheDocument();
    expect(within(fields).getByText("Not finished")).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "1000" })).toBeInTheDocument();
    expect(await screen.findByRole("cell", { name: "PAUSE" })).toBeInTheDocument();
  });

  it("shows not found for a 404 and does not call the API for a malformed id", async () => {
    const { fetch, calls } = routedFetch({ ...me, [`GET /v1/runs/${RUN_ID}`]: () => envelope("NOT_FOUND", 404) });
    const first = renderApp(`/runs/${RUN_ID}`, fetch);
    expect(await screen.findByText("Not found.")).toBeInTheDocument();
    first.unmount();
    const runCalls = () => calls.filter((c) => c.url.includes("/v1/runs")).length;
    const before = runCalls();
    renderApp("/runs/not-a-uuid", fetch);
    expect(await screen.findByText("Not found.")).toBeInTheDocument();
    expect(runCalls()).toBe(before);
  });
});

describe("Overview", () => {
  it("uses only real data: readiness, run counts with window and sample size, not-connected cards", async () => {
    const { fetch } = routedFetch({
      ...me,
      "GET /health/ready": () => json({ status: "ready" }),
      "GET /v1/runs": () => json({ items: [makeRun(), makeRun({ id: "44444444-4444-4444-8444-444444444444", status: "COMPLETED" })], next_cursor: null }),
    });
    renderApp("/", fetch);
    expect(await screen.findByTestId("readiness")).toHaveTextContent("Ready");
    const active = await screen.findByTestId("active-runs");
    expect(active).toHaveTextContent("1");
    expect(active).toHaveTextContent("n=2");
    expect(screen.getAllByTestId("not-connected-card")).toHaveLength(2);
  });

  it("shows readiness as unknown when the check fails, not as ready", async () => {
    const { fetch } = routedFetch({ ...me, "GET /health/ready": () => envelope("SERVICE_UNAVAILABLE", 503), "GET /v1/runs": () => json({ items: [], next_cursor: null }) });
    renderApp("/", fetch);
    expect(await screen.findByText(/Unknown: the readiness check did not return ready/)).toBeInTheDocument();
  });
});

describe("menus without an implemented endpoint", () => {
  it("shows the backend's real error when the endpoint is checked", async () => {
    const { fetch } = routedFetch({ ...me, "GET /v1/approvals": () => json({ code: "NOT_IMPLEMENTED", message: "x", request_id: "req-501", retryable: false }, 501) });
    renderApp("/approvals", fetch);
    const button = await screen.findByRole("button", { name: "Check endpoint" });
    expect(screen.getByTestId("endpoint-result")).toBeEmptyDOMElement();
    await userEvent.click(button);
    expect(await screen.findByText(/The backend answered 501 NOT_IMPLEMENTED/)).toBeInTheDocument();
    expect(screen.getByText("req-501")).toBeInTheDocument();
    expect(screen.getByTestId("not-connected")).toBeInTheDocument();
  });

  it("makes no request until the user asks", async () => {
    const { fetch, calls } = routedFetch({ ...me });
    renderApp("/connectors", fetch);
    await screen.findByTestId("not-connected");
    expect(calls.filter((c) => c.url.includes("/v1/connectors"))).toHaveLength(0);
  });
});

class FakeEventSource {
  static last: FakeEventSource | null = null;
  readyState = ES_CONNECTING;
  onopen: ((e: Event) => void) | null = null;
  onerror: ((e: Event) => void) | null = null;
  listeners = new Map<string, ((e: MessageEvent<string>) => void)[]>();
  constructor(readonly url: string) {
    FakeEventSource.last = this;
  }
  addEventListener(t: string, l: (e: MessageEvent<string>) => void) {
    this.listeners.set(t, [...(this.listeners.get(t) ?? []), l]);
  }
  close() {}
  emit(t: string, data: unknown) {
    for (const l of this.listeners.get(t) ?? []) l(new MessageEvent(t, { data: JSON.stringify(data) }));
  }
}

describe("Mission Control stream", () => {
  it("opens the stream after the snapshot sequence and lists streamed events once", async () => {
    Object.defineProperty(globalThis, "EventSource", { value: FakeEventSource, configurable: true, writable: true });
    const { fetch } = routedFetch({ ...me, [`GET /v1/runs/${RUN_ID}`]: () => json(makeRun({ last_event_sequence: 7 })) });
    renderApp(`/runs/${RUN_ID}/mission`, fetch);
    expect(await screen.findByText("No new events")).toBeInTheDocument();
    const es = FakeEventSource.last!;
    expect(es.url).toBe(`/v1/runs/${RUN_ID}/events?after=7`);
    es.onopen?.(new Event("open"));
    es.emit("run.status_changed", makeEvent(8));
    es.emit("run.status_changed", makeEvent(8));
    const list = await screen.findByTestId("event-list");
    expect(within(list).getAllByRole("listitem")).toHaveLength(1);
    expect(list).toHaveTextContent("#8");
    expect(document.querySelector('[data-connection="connected"]')).not.toBeNull();
  });

  it("scopes the cached run to tenant and principal", () => {
    const key = queryKeys.run({ tenantId: "t", principalId: "p" }, RUN_ID);
    expect(key).toEqual(["tenant", "t", "principal", "p", "GET", "/v1/runs/{id}", { id: RUN_ID }]);
  });
});
