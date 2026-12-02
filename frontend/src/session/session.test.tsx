import { useQuery } from "@tanstack/react-query";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { CSRF_COOKIE, createApiClient, readCsrfToken } from "../api/client";
import { scopedKey } from "../api/queryKeys";
import { createFakeBackend, newTestQueryClient, TestSession } from "../testing/session";
import { makeCan } from "./permissions";
import { useSession } from "./SessionProvider";

function Probe() {
  const s = useSession();
  return (
    <div>
      <p data-testid="status">{s.status}</p>
      <p data-testid="tenant">{s.scope?.tenantId ?? "none"}</p>
      <p data-testid="can-run">{String(s.can("run:read"))}</p>
      <p data-testid="can-approve">{String(s.can("approval:decide"))}</p>
      <button onClick={() => s.switchWorkspace("ws-b")}>switch</button>
    </div>
  );
}

describe("session", () => {
  it("loads identity from /v1/me and /v1/workspaces and derives the scope", async () => {
    render(
      <TestSession>
        <Probe />
      </TestSession>,
    );
    expect(screen.getByTestId("status")).toHaveTextContent("loading");
    await waitFor(() => expect(screen.getByTestId("status")).toHaveTextContent("authenticated"));
    expect(screen.getByTestId("tenant")).toHaveTextContent("ws-a");
    expect(screen.getByTestId("can-run")).toHaveTextContent("true");
    expect(screen.getByTestId("can-approve")).toHaveTextContent("false");
  });

  it("reports unauthenticated on 401 and shows no identity", async () => {
    render(
      <TestSession backend={createFakeBackend({ meStatus: 401 })}>
        <Probe />
      </TestSession>,
    );
    await waitFor(() => expect(screen.getByTestId("status")).toHaveTextContent("unauthenticated"));
    expect(screen.getByTestId("tenant")).toHaveTextContent("none");
  });

  it("stores no token or identity in localStorage or sessionStorage", async () => {
    render(
      <TestSession>
        <Probe />
      </TestSession>,
    );
    await waitFor(() => expect(screen.getByTestId("status")).toHaveTextContent("authenticated"));
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);
  });

  it("workspace switch aborts in-flight requests, purges the cache and clears registered state", async () => {
    const user = userEvent.setup();
    const queryClient = newTestQueryClient();
    let aborted = false;
    const backend = createFakeBackend({
      routes: {
        "GET /v1/slow": (req) =>
          new Promise<Response>((_resolve, reject) => {
            req.signal.addEventListener("abort", () => {
              aborted = true;
              reject(new DOMException("aborted", "AbortError"));
            });
          }),
      },
    });
    const cleared = vi.fn();
    function Consumer() {
      const s = useSession();
      // An in-flight request through the session client, as a page would issue it.
      useQuery({
        queryKey: s.scope ? scopedKey(s.scope, "slow") : ["x"],
        queryFn: ({ signal }) => (s.client.GET as (...a: unknown[]) => Promise<unknown>)("/v1/slow", { signal }),
        enabled: s.status === "authenticated",
      });
      if (s.status === "authenticated") s.sessionScope.registerClear(cleared);
      return <Probe />;
    }
    render(
      <TestSession backend={backend} queryClient={queryClient}>
        <Consumer />
      </TestSession>,
    );
    await waitFor(() => expect(screen.getByTestId("status")).toHaveTextContent("authenticated"));
    queryClient.setQueryData(scopedKey({ tenantId: "ws-a", principalId: "p-1" }, "runs"), ["secret-run"]);
    await waitFor(() => expect(backend.calls.some((c) => c.url.endsWith("/v1/slow"))).toBe(true));

    await user.click(screen.getByText("switch"));

    expect(aborted).toBe(true);
    expect(cleared).toHaveBeenCalled();
    expect(queryClient.getQueryData(scopedKey({ tenantId: "ws-a", principalId: "p-1" }, "runs"))).toBeUndefined();
    await waitFor(() => expect(screen.getByTestId("tenant")).toHaveTextContent("ws-b"));
    // The new identity was requested with the workspace header.
    expect(backend.calls.filter((c) => c.url.endsWith("/v1/me")).at(-1)?.headers.get("x-workspace")).toBe("ws-b");
  });

  it("purges state when identity changes on re-read", async () => {
    const queryClient = newTestQueryClient();
    let principal = "p-1";
    const backend = createFakeBackend({ routes: {} });
    const inner = backend.fetchImpl;
    const fetchImpl = ((i: RequestInfo | URL, init?: RequestInit) => {
      const req = i instanceof Request ? i : new Request(i, init);
      if (new URL(req.url).pathname === "/v1/me") {
        return Promise.resolve(
          new Response(
            JSON.stringify({ principal: { id: principal, display_name: null, kind: "HUMAN" }, workspace_id: "ws-a", roles: [], permissions: [] }),
            { status: 200, headers: { "content-type": "application/json" } },
          ),
        );
      }
      return inner(i, init);
    }) as typeof fetch;
    function Refresher() {
      const s = useSession();
      return <button onClick={s.refresh}>refresh</button>;
    }
    render(
      <TestSession backend={{ ...backend, fetchImpl }} queryClient={queryClient}>
        <Probe />
        <Refresher />
      </TestSession>,
    );
    await waitFor(() => expect(screen.getByTestId("status")).toHaveTextContent("authenticated"));
    const key = scopedKey({ tenantId: "ws-a", principalId: "p-1" }, "runs");
    queryClient.setQueryData(key, ["x"]);
    principal = "p-2";
    await act(async () => {
      await userEvent.click(screen.getByText("refresh"));
    });
    await waitFor(() => expect(queryClient.getQueryData(key)).toBeUndefined());
  });

  it("adds the CSRF header and workspace header to mutations, CSRF only on unsafe methods", async () => {
    const seen: Request[] = [];
    const fetchImpl = ((i: RequestInfo | URL, init?: RequestInit) => {
      seen.push(i instanceof Request ? i : new Request(i, init));
      return Promise.resolve(new Response(null, { status: 204 }));
    }) as typeof fetch;
    const client = createApiClient("http://localhost", fetchImpl, { getCsrfToken: () => "tok123", getWorkspace: () => "ws-a" });
    await client.GET("/v1/me");
    await (client.POST as (...a: unknown[]) => Promise<unknown>)("/v1/runs", { body: {} });
    expect(seen[0]?.headers.get("x-csrf-token")).toBeNull();
    expect(seen[0]?.headers.get("x-workspace")).toBe("ws-a");
    expect(seen[1]?.headers.get("x-csrf-token")).toBe("tok123");
  });

  it("aborts a request when the session signal aborts", async () => {
    const ctrl = new AbortController();
    const fetchImpl = ((_i: RequestInfo | URL, init?: RequestInit) =>
      new Promise<Response>((_res, rej) => {
        const fail = () => rej(new DOMException("aborted", "AbortError"));
        if (init?.signal?.aborted) fail();
        else init?.signal?.addEventListener("abort", fail);
      })) as typeof fetch;
    const client = createApiClient("http://localhost", fetchImpl, { getSignal: () => ctrl.signal });
    const p = client.GET("/v1/me");
    await new Promise((r) => setTimeout(r, 10));
    ctrl.abort();
    await expect(p).rejects.toThrow();
  });
});

describe("helpers", () => {
  it("readCsrfToken parses the cookie string", () => {
    expect(readCsrfToken(`a=1; ${CSRF_COOKIE}=abc%3D; b=2`)).toBe("abc=");
    expect(readCsrfToken("a=1")).toBeUndefined();
  });
  it("can() denies unknown permissions", () => {
    expect(makeCan(["a:read"])("a:read")).toBe(true);
    expect(makeCan(["a:read"])("a:write")).toBe(false);
    expect(makeCan(undefined)("a:read")).toBe(false);
  });
});
