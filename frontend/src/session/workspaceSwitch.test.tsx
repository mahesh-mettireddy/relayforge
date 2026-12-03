import { useQuery } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { scopedKey } from "../api/queryKeys";
import { createFakeBackend, type FakeBackendOptions, newTestQueryClient, TestSession } from "../testing/session";
import { useSession } from "./SessionProvider";

const KEY = scopedKey({ tenantId: "ws-a", principalId: "p-1" }, "runs");

let posted = 0;
const sentKeys: (string | null)[] = [];

function setup(wrap: (inner: typeof fetch) => typeof fetch, options: FakeBackendOptions = {}) {
  const queryClient = newTestQueryClient();
  posted = 0;
  sentKeys.length = 0;
  // A write that always fails with 503, so its intent key stays pending and a retry would reuse it.
  const base = createFakeBackend({
    ...options,
    routes: { "POST /v1/connectors/c1/validate": (r) => (sentKeys.push(r.headers.get("Idempotency-Key")), new Response("{}", { status: 503 })) },
  });
  const backend = { ...base, fetchImpl: wrap(base.fetchImpl) };
  const cleared = vi.fn();
  const closed = vi.fn();
  let aborted = false;
  function Probe() {
    const s = useSession();
    useQuery({
      queryKey: s.scope ? scopedKey(s.scope, "slow") : ["x"],
      queryFn: ({ signal }) =>
        new Promise((_res, rej) => signal.addEventListener("abort", () => ((aborted = true), rej(new Error("aborted"))))),
      enabled: s.status === "authenticated",
    });
    if (s.status === "authenticated") {
      s.sessionScope.registerClear(cleared);
      s.sessionScope.registerStream(closed);
    }
    return (
      <div>
        <p data-testid="tenant">{s.scope?.tenantId ?? "none"}</p>
        <p data-testid="switch">{s.switchState}</p>
        <button onClick={() => void s.switchWorkspace("ws-b")}>switch</button>
        <button onClick={() => s.sessionScope.reset()}>reset</button>
        <button
          onClick={() =>
            void s.client
              .POST("/v1/connectors/{id}/validate", { params: { path: { id: "c1" }, header: { "Idempotency-Key": `proposed-${++posted}` } }, body: { revision_id: "r1" } })
              .catch(() => undefined)
          }
        >
          post
        </button>
      </div>
    );
  }
  render(
    <TestSession backend={backend} queryClient={queryClient}>
      <Probe />
    </TestSession>,
  );
  return { queryClient, cleared, closed, isAborted: () => aborted, backend };
}

const probeOf = (r: Request) => r.headers.get("x-workspace") === "beta";

describe("workspace switch confirms with the backend first", () => {
  it("keeps all state and reports it when the server does not apply X-Workspace (bearer client)", async () => {
    const user = userEvent.setup();
    // The server ignores X-Workspace and keeps resolving ws-a.
    const t = setup((inner) => ((i: RequestInfo | URL, init?: RequestInit) => {
      const req = i instanceof Request ? i : new Request(i, init);
      if (new URL(req.url).pathname === "/v1/me" && probeOf(req)) req.headers.delete("x-workspace");
      return inner(new Request(req, { headers: req.headers }));
    }) as typeof fetch);
    await waitFor(() => expect(screen.getByTestId("tenant")).toHaveTextContent("ws-a"));
    t.queryClient.setQueryData(KEY, ["keep"]);
    await user.click(screen.getByText("switch"));
    await waitFor(() => expect(screen.getByTestId("switch")).toHaveTextContent("not_applied"));
    expect(screen.getByTestId("tenant")).toHaveTextContent("ws-a");
    expect(t.isAborted()).toBe(false);
    expect(t.cleared).not.toHaveBeenCalled();
    expect(t.closed).not.toHaveBeenCalled();
    expect(t.queryClient.getQueryData(KEY)).toEqual(["keep"]);
    // The pending intent key survives, so a retry of the same write still reuses it.
    await user.click(screen.getByText("post"));
    await waitFor(() => expect(sentKeys).toHaveLength(1));
    await user.click(screen.getByText("post"));
    await waitFor(() => expect(sentKeys).toHaveLength(2));
    expect(sentKeys[1]).toBe(sentKeys[0]);
    // And the session still addresses the old workspace.
    expect(t.backend.calls.filter((c) => c.method === "POST").every((c) => c.headers.get("x-workspace") === null)).toBe(true);
  });

  it("keeps all state when the confirmation request fails", async () => {
    const user = userEvent.setup();
    const t = setup((inner) => ((i: RequestInfo | URL, init?: RequestInit) => {
      const req = i instanceof Request ? i : new Request(i, init);
      if (new URL(req.url).pathname === "/v1/me" && probeOf(req)) return Promise.resolve(new Response("{}", { status: 503 }));
      return inner(i, init);
    }) as typeof fetch);
    await waitFor(() => expect(screen.getByTestId("tenant")).toHaveTextContent("ws-a"));
    t.queryClient.setQueryData(KEY, ["keep"]);
    await user.click(screen.getByText("switch"));
    await waitFor(() => expect(screen.getByTestId("switch")).toHaveTextContent("failed"));
    expect(screen.getByTestId("tenant")).toHaveTextContent("ws-a");
    expect(t.isAborted()).toBe(false);
    expect(t.cleared).not.toHaveBeenCalled();
    expect(t.queryClient.getQueryData(KEY)).toEqual(["keep"]);
    expect(screen.getByTestId("switch")).toHaveTextContent("failed");
  });

  it("aborts, closes streams and clears caches only after the server confirms", async () => {
    const user = userEvent.setup();
    let release: () => void = () => {};
    const gate = new Promise<void>((r) => (release = r));
    const t = setup((inner) => (async (i: RequestInfo | URL, init?: RequestInit) => {
      const req = i instanceof Request ? i : new Request(i, init);
      if (new URL(req.url).pathname === "/v1/me" && probeOf(req) && !t.isAborted()) await gate;
      return inner(i, init);
    }) as typeof fetch);
    await waitFor(() => expect(screen.getByTestId("tenant")).toHaveTextContent("ws-a"));
    t.queryClient.setQueryData(KEY, ["old"]);
    await user.click(screen.getByText("switch"));
    // The backend has not answered yet, so nothing has been torn down.
    await waitFor(() => expect(screen.getByTestId("switch")).toHaveTextContent("pending"));
    expect(t.isAborted()).toBe(false);
    expect(t.closed).not.toHaveBeenCalled();
    expect(t.queryClient.getQueryData(KEY)).toEqual(["old"]);
    release();
    await waitFor(() => expect(screen.getByTestId("tenant")).toHaveTextContent("ws-b"));
    expect(t.isAborted()).toBe(true);
    expect(t.closed).toHaveBeenCalled();
    expect(t.cleared).toHaveBeenCalled();
    expect(t.queryClient.getQueryData(KEY)).toBeUndefined();
    // No cache entry of the old workspace remains, and nothing from the aborted request was written.
    expect(t.queryClient.getQueryCache().findAll().filter((q) => JSON.stringify(q.queryKey).includes("ws-a"))).toEqual([]);
  });

  it("clears pending intent keys when the session scope resets (logout or identity change)", async () => {
    const user = userEvent.setup();
    setup((inner) => inner);
    await waitFor(() => expect(screen.getByTestId("tenant")).toHaveTextContent("ws-a"));
    await user.click(screen.getByText("post"));
    await waitFor(() => expect(sentKeys).toHaveLength(1));
    await user.click(screen.getByText("reset"));
    await user.click(screen.getByText("post"));
    await waitFor(() => expect(sentKeys).toHaveLength(2));
    expect(sentKeys[1]).not.toBe(sentKeys[0]);
  });

  it("clears pending intent keys on a confirmed switch, so the retry is a new intent and targets the new workspace", async () => {
    const user = userEvent.setup();
    const t = setup((inner) => inner);
    await waitFor(() => expect(screen.getByTestId("tenant")).toHaveTextContent("ws-a"));
    await user.click(screen.getByText("post"));
    await waitFor(() => expect(sentKeys).toHaveLength(1));
    await user.click(screen.getByText("switch"));
    await waitFor(() => expect(screen.getByTestId("tenant")).toHaveTextContent("ws-b"));
    const before = t.backend.calls.length;
    await user.click(screen.getByText("post"));
    await waitFor(() => expect(sentKeys).toHaveLength(2));
    expect(sentKeys[1]).not.toBe(sentKeys[0]);
    const post = t.backend.calls.slice(before).find((c) => c.method === "POST")!;
    expect(post.headers.get("x-workspace")).toBe("beta");
  });
});

const switchCalls = (calls: Request[]) => calls.filter((c) => c.method === "POST" && new URL(c.url).pathname === "/v1/session/workspace");

describe("workspace switch of a cookie session uses POST /v1/session/workspace (api_006)", () => {
  it("replaces the server session, then clears everything of the old workspace and scopes by cookie only", async () => {
    const user = userEvent.setup();
    // jsdom drops __Host- cookies on http, so the readable CSRF cookie is provided through the getter.
    const cookie = vi.spyOn(document, "cookie", "get").mockReturnValue("__Host-rf_csrf=csrf-1");
    const t = setup((inner) => inner, { auth: "cookie" });
    await waitFor(() => expect(screen.getByTestId("tenant")).toHaveTextContent("ws-a"));
    t.queryClient.setQueryData(KEY, ["old"]);
    await user.click(screen.getByText("switch"));
    await waitFor(() => expect(screen.getByTestId("tenant")).toHaveTextContent("ws-b"));
    const [post] = switchCalls(t.backend.calls);
    expect(switchCalls(t.backend.calls)).toHaveLength(1);
    expect(await post!.clone().json()).toEqual({ workspace_id: "ws-b" });
    expect(post!.headers.get("x-csrf-token")).toBe("csrf-1");
    expect(t.isAborted()).toBe(true);
    expect(t.closed).toHaveBeenCalled();
    expect(t.cleared).toHaveBeenCalled();
    expect(t.queryClient.getQueryData(KEY)).toBeUndefined();
    expect(screen.getByTestId("switch")).toHaveTextContent("idle");
    // The new cookie carries the workspace; no request after the switch sends X-Workspace.
    const before = t.backend.calls.length;
    await user.click(screen.getByText("post"));
    await waitFor(() => expect(sentKeys).toHaveLength(1));
    expect(t.backend.calls.slice(before).every((c) => c.headers.get("x-workspace") === null)).toBe(true);
    cookie.mockRestore();
  });

  it("keeps all state when the server refuses a workspace outside the memberships", async () => {
    const user = userEvent.setup();
    const t = setup((inner) => inner, { auth: "cookie", memberOf: ["ws-a"] });
    await waitFor(() => expect(screen.getByTestId("tenant")).toHaveTextContent("ws-a"));
    t.queryClient.setQueryData(KEY, ["keep"]);
    await user.click(screen.getByText("switch"));
    await waitFor(() => expect(screen.getByTestId("switch")).toHaveTextContent("not_applied"));
    expect(screen.getByTestId("tenant")).toHaveTextContent("ws-a");
    expect(t.isAborted()).toBe(false);
    expect(t.cleared).not.toHaveBeenCalled();
    expect(t.queryClient.getQueryData(KEY)).toEqual(["keep"]);
    // A refused cookie switch never falls back to X-Workspace.
    expect(t.backend.calls.some((c) => c.headers.get("x-workspace") !== null)).toBe(false);
  });

  it("keeps all state when the switch request fails", async () => {
    const user = userEvent.setup();
    const t = setup((inner) => ((i: RequestInfo | URL, init?: RequestInit) => {
      const req = i instanceof Request ? i : new Request(i, init);
      if (new URL(req.url).pathname === "/v1/session/workspace") return Promise.resolve(new Response("{}", { status: 503 }));
      return inner(i, init);
    }) as typeof fetch, { auth: "cookie" });
    await waitFor(() => expect(screen.getByTestId("tenant")).toHaveTextContent("ws-a"));
    t.queryClient.setQueryData(KEY, ["keep"]);
    await user.click(screen.getByText("switch"));
    await waitFor(() => expect(screen.getByTestId("switch")).toHaveTextContent("failed"));
    expect(screen.getByTestId("tenant")).toHaveTextContent("ws-a");
    expect(t.cleared).not.toHaveBeenCalled();
    expect(t.queryClient.getQueryData(KEY)).toEqual(["keep"]);
  });
});
