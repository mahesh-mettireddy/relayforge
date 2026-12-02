import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { useApiQuery } from "../api/hooks";
import { scopedKey } from "../api/queryKeys";
import { createFakeBackend, newTestQueryClient, TestSession } from "../testing/session";
import { useSession } from "./SessionProvider";

const SECRET_A = "WORKSPACE-A-ONLY-VALUE";
const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
const cacheHolds = (qc: ReturnType<typeof newTestQueryClient>, needle: string) =>
  qc.getQueryCache().getAll().some((q) => JSON.stringify(q.state.data ?? null).includes(needle));

/** Serves /v1/runs per workspace. Workspace A's response can be held back and released after the switch. */
function setup(opts: { principalId?: () => string; meStatus?: () => number | undefined } = {}) {
  const queryClient = newTestQueryClient();
  let release: () => void = () => {};
  const held = new Promise<void>((r) => (release = r));
  const backend = createFakeBackend({
    routes: {
      "GET /v1/runs": async (req) => {
        if (req.headers.get("x-workspace") === "beta") return json({ items: [{ id: "run-b" }], next_cursor: null });
        // Deliberately ignores req.signal: a transport that still delivers after the session was aborted.
        await held;
        return json({ items: [{ id: SECRET_A }], next_cursor: null });
      },
    },
  });
  const inner = backend.fetchImpl;
  const fetchImpl = ((i: RequestInfo | URL, init?: RequestInit) => {
    const req = i instanceof Request ? i : new Request(i, init);
    const path = new URL(req.url).pathname;
    const status = opts.meStatus?.();
    if (path === "/v1/me" && status) return Promise.resolve(new Response(JSON.stringify({ code: "AUTH_REQUIRED", message: "x", request_id: "r", retryable: false }), { status, headers: { "content-type": "application/json" } }));
    if (path === "/v1/me" && opts.principalId && !req.headers.get("x-workspace")) {
      return Promise.resolve(json({ principal: { id: opts.principalId(), display_name: null, kind: "HUMAN" }, workspace_id: "ws-a", roles: [], permissions: ["run:read"] }));
    }
    return inner(i, init);
  }) as typeof fetch;

  function Probe() {
    const s = useSession();
    const q = useApiQuery({ key: ["GET", "/v1/runs"], fetcher: (c, signal) => c.GET("/v1/runs", { signal }) });
    const ids = (q.data?.items as { id: string }[] | undefined)?.map((r) => r.id).join(",") ?? "";
    return (
      <div>
        <p data-testid="status">{s.status}</p>
        <p data-testid="tenant">{s.scope?.tenantId ?? "none"}</p>
        <p data-testid="runs">{ids}</p>
        <button onClick={() => void s.switchWorkspace("ws-b")}>switch</button>
        <button onClick={s.refresh}>refresh</button>
      </div>
    );
  }
  render(
    <TestSession backend={{ ...backend, fetchImpl }} queryClient={queryClient}>
      <Probe />
    </TestSession>,
  );
  return { queryClient, release, backend };
}

describe("workspace and session cache isolation", () => {
  it("every query key carries the workspace id and the principal id", () => {
    const key = scopedKey({ tenantId: "ws-a", principalId: "p-1" }, "GET", "/v1/runs");
    expect(key.slice(0, 4)).toEqual(["tenant", "ws-a", "principal", "p-1"]);
    expect(scopedKey({ tenantId: "ws-b", principalId: "p-1" }, "GET", "/v1/runs")).not.toEqual(key);
    expect(() => scopedKey({ tenantId: "", principalId: "p-1" })).toThrow();
  });

  it("a response for workspace A that resolves after the switch to B never renders or enters the cache", async () => {
    const t = setup();
    await waitFor(() => expect(screen.getByTestId("tenant")).toHaveTextContent("ws-a"));
    await userEvent.click(screen.getByText("switch"));
    await waitFor(() => expect(screen.getByTestId("tenant")).toHaveTextContent("ws-b"));
    await waitFor(() => expect(screen.getByTestId("runs")).toHaveTextContent("run-b"));
    await act(async () => {
      t.release();
      await new Promise((r) => setTimeout(r, 20));
    });
    expect(screen.getByTestId("runs")).toHaveTextContent(/^run-b$/);
    expect(document.body.textContent).not.toContain(SECRET_A);
    expect(cacheHolds(t.queryClient, SECRET_A)).toBe(false);
    expect(t.queryClient.getQueryCache().getAll().filter((q) => JSON.stringify(q.queryKey).includes("ws-a"))).toEqual([]);
  });

  it("session expiry (401 on identity re-read) clears the cache and shows no data", async () => {
    const me: { status?: number } = {};
    const t = setup({ meStatus: () => me.status });
    t.release();
    await waitFor(() => expect(screen.getByTestId("runs")).toHaveTextContent(SECRET_A));
    expect(cacheHolds(t.queryClient, SECRET_A)).toBe(true);
    me.status = 401;
    await userEvent.click(screen.getByText("refresh"));
    await waitFor(() => expect(screen.getByTestId("status")).toHaveTextContent("unauthenticated"));
    expect(screen.getByTestId("runs")).toHaveTextContent(/^$/);
    expect(cacheHolds(t.queryClient, SECRET_A)).toBe(false);
    expect(t.queryClient.getQueryCache().getAll().filter((q) => JSON.stringify(q.queryKey).includes("ws-a"))).toEqual([]);
  });

  it("a principal change under the same workspace clears the cache", async () => {
    let principal = "p-1";
    const t = setup({ principalId: () => principal });
    t.release();
    await waitFor(() => expect(screen.getByTestId("runs")).toHaveTextContent(SECRET_A));
    principal = "p-2";
    await userEvent.click(screen.getByText("refresh"));
    await waitFor(() => expect(t.queryClient.getQueryCache().getAll().filter((q) => JSON.stringify(q.queryKey).includes('"p-1"'))).toEqual([]));
  });
});
