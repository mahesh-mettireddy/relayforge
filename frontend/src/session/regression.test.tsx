import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createApiClient, readCsrfToken } from "../api/client";
import { useApiMutation, useApiQuery } from "../api/hooks";
import { createFakeBackend, newTestQueryClient, TestSession } from "../testing/session";
import { useRunStream } from "../sse/useRunStream";
import { useSession } from "./SessionProvider";

// Regression tests for behavior carried over from PR #27 (see docs/evidence/product-experience/pr27-regression-diff.md).

afterEach(() => vi.restoreAllMocks());

const envelope = (code: string, status: number) =>
  new Response(JSON.stringify({ code, message: "m", request_id: "r-7", retryable: false }), { status, headers: { "content-type": "application/json" } });

function Status() {
  const s = useSession();
  return <p data-testid="status">{s.status}</p>;
}

function Runs() {
  const q = useApiQuery({ key: ["GET", "/v1/runs"], fetcher: (c, signal) => c.GET("/v1/runs", { signal }) });
  return <p data-testid="runs">{q.displayError ? q.displayError.kind : q.isPending ? "pending" : "ok"}</p>;
}

describe("CSRF cookie parsing", () => {
  it("reads the __Host- cookie among others and ignores look-alikes", () => {
    expect(readCsrfToken("a=1; __Host-rf_csrf=abc%20d; b=2")).toBe("abc d");
    expect(readCsrfToken("x__Host-rf_csrf=bad; rf_csrf=bad")).toBeUndefined();
    expect(readCsrfToken("")).toBeUndefined();
  });

  it("treats a malformed or empty value as absent instead of throwing", () => {
    expect(readCsrfToken("__Host-rf_csrf=%E0%A4%A")).toBeUndefined();
    expect(readCsrfToken("__Host-rf_csrf=")).toBeUndefined();
  });

  it("sends no CSRF header on a mutation when the cookie is absent, and never on reads", async () => {
    const seen: Request[] = [];
    const fetchImpl = ((i: RequestInfo | URL, init?: RequestInit) => {
      seen.push(i instanceof Request ? i : new Request(i, init));
      return Promise.resolve(new Response(null, { status: 204 }));
    }) as typeof fetch;
    const client = createApiClient("http://localhost", fetchImpl, { getCsrfToken: () => undefined });
    await (client.POST as (...a: unknown[]) => Promise<unknown>)("/v1/runs", { body: {} });
    expect(seen[0]?.headers.has("x-csrf-token")).toBe(false);
    const withToken = createApiClient("http://localhost", fetchImpl, { getCsrfToken: () => "t" });
    await withToken.GET("/v1/me");
    expect(seen[1]?.headers.has("x-csrf-token")).toBe(false);
  });
});

describe("session expiry and authorization errors", () => {
  it("a 401 on a read returns the session to unauthenticated", async () => {
    const backend = createFakeBackend({ routes: { "GET /v1/runs": () => envelope("AUTH_REQUIRED", 401) } });
    render(
      <TestSession backend={backend}>
        <Status />
        <Runs />
      </TestSession>,
    );
    await waitFor(() => expect(screen.getByTestId("status")).toHaveTextContent("unauthenticated"));
  });

  it("a 401 on a mutation returns the session to unauthenticated", async () => {
    const backend = createFakeBackend({ routes: { "POST /v1/runs": () => envelope("AUTH_REQUIRED", 401) } });
    function M() {
      const s = useSession();
      const m = useApiMutation<unknown, void>({ mutator: (c) => (c.POST as (...a: unknown[]) => Promise<never>)("/v1/runs", { body: {} }) });
      return (
        <button disabled={s.status !== "authenticated"} onClick={() => m.mutate()}>
          go
        </button>
      );
    }
    render(
      <TestSession backend={backend}>
        <Status />
        <M />
      </TestSession>,
    );
    const btn = await screen.findByText("go");
    await waitFor(() => expect(btn).toBeEnabled());
    await userEvent.click(btn);
    await waitFor(() => expect(screen.getByTestId("status")).toHaveTextContent("unauthenticated"));
  });

  it("a 403 on a read is shown as forbidden and keeps the session", async () => {
    const backend = createFakeBackend({ routes: { "GET /v1/runs": () => envelope("FORBIDDEN", 403) } });
    render(
      <TestSession backend={backend}>
        <Status />
        <Runs />
      </TestSession>,
    );
    expect(await screen.findByText("forbidden")).toBeInTheDocument();
    expect(screen.getByTestId("status")).toHaveTextContent("authenticated");
  });

  it("a 503 on /v1/me is unavailable, not a sign-in prompt", async () => {
    render(
      <TestSession backend={createFakeBackend({ meStatus: 503 })}>
        <Status />
      </TestSession>,
    );
    await waitFor(() => expect(screen.getByTestId("status")).toHaveTextContent("unavailable"));
  });

  it("an HTML 200 from a proxy for /v1/me is never treated as a session", async () => {
    const fetchImpl = (async () => new Response("<html>login</html>", { status: 200, headers: { "content-type": "text/html" } })) as typeof fetch;
    render(
      <TestSession backend={{ fetchImpl, calls: [] }}>
        <Status />
      </TestSession>,
    );
    await waitFor(() => expect(screen.getByTestId("status")).not.toHaveTextContent("loading"));
    expect(screen.getByTestId("status")).not.toHaveTextContent(/^authenticated$/);
  });
});

describe("sign out clears state", () => {
  it("drops cached reads and closes open streams, then shows signed out", async () => {
    let aborted = false;
    const backend = createFakeBackend({
      routes: {
        "POST /auth/logout": () => new Response(null, { status: 204 }),
        "GET /v1/runs": () => new Response(JSON.stringify({ items: [], next_cursor: null }), { status: 200, headers: { "content-type": "application/json" } }),
        "GET /v1/runs/r1/events": (req) =>
          new Response(
            new ReadableStream({
              start(c) {
                req.signal.addEventListener("abort", () => {
                  aborted = true;
                  try {
                    c.close();
                  } catch {
                    /* closed */
                  }
                });
              },
            }),
            { status: 200 },
          ),
      },
    });
    const queryClient = newTestQueryClient();
    function Page() {
      const s = useSession();
      useApiQuery({ key: ["GET", "/v1/runs"], fetcher: (c, signal) => c.GET("/v1/runs", { signal }) });
      useRunStream({
        runId: s.status === "authenticated" ? "r1" : undefined,
        eventsUrl: "http://localhost/v1/runs/r1/events",
        fetchSnapshot: () => Promise.resolve({ lastEventSequence: 0 }),
        onSnapshot: () => {},
        onEvent: () => {},
      });
      return <button onClick={() => void s.signOut()}>out</button>;
    }
    const original = globalThis.fetch;
    globalThis.fetch = backend.fetchImpl;
    try {
      render(
        <TestSession backend={backend} queryClient={queryClient}>
          <Status />
          <Page />
        </TestSession>,
      );
      await waitFor(() => expect(backend.calls.some((c) => c.url.endsWith("/events"))).toBe(true));
      await waitFor(() => expect(queryClient.getQueryCache().getAll().some((q) => q.state.data !== undefined)).toBe(true));
      await userEvent.click(screen.getByText("out"));
      await waitFor(() => expect(screen.getByTestId("status")).toHaveTextContent("unauthenticated"));
      await waitFor(() => expect(aborted).toBe(true));
      expect(queryClient.getQueryCache().getAll().filter((q) => q.state.data !== undefined)).toHaveLength(0);
    } finally {
      globalThis.fetch = original;
    }
  });
});
