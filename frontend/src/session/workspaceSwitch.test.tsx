import { useQuery } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { scopedKey } from "../api/queryKeys";
import { createFakeBackend, newTestQueryClient, TestSession } from "../testing/session";
import { useSession } from "./SessionProvider";

const KEY = scopedKey({ tenantId: "ws-a", principalId: "p-1" }, "runs");

function setup(wrap: (inner: typeof fetch) => typeof fetch) {
  const queryClient = newTestQueryClient();
  const base = createFakeBackend();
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
  it("keeps all state and reports it when the server does not switch (cookie session)", async () => {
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
  });
});
