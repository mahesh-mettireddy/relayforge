import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { createFakeBackend, newTestQueryClient, TestSession } from "../testing/session";
import { useSession } from "../session/SessionProvider";
import { isUnavailable } from "./errors";
import { useApiMutation, useApiQuery } from "./hooks";
import { scopedKey } from "./queryKeys";

const envelope = (code: string, status: number) =>
  new Response(JSON.stringify({ code, message: "m", request_id: "r-9", retryable: false }), { status, headers: { "content-type": "application/json" } });

function Runs() {
  const q = useApiQuery({ key: ["GET", "/v1/runs"], fetcher: (c, signal) => c.GET("/v1/runs", { signal }) });
  if (q.unavailable) return <p>UNAVAILABLE</p>;
  if (q.displayError) return <p>error {q.displayError.kind} {q.displayError.requestId}</p>;
  if (q.isPending) return <p>pending</p>;
  return <p>ok</p>;
}

describe("useApiQuery", () => {
  it("stores data under a tenant and principal scoped key", async () => {
    const qc = newTestQueryClient();
    const backend = createFakeBackend({ routes: { "GET /v1/runs": () => new Response(JSON.stringify({ items: [], next_cursor: null }), { status: 200, headers: { "content-type": "application/json" } }) } });
    render(
      <TestSession backend={backend} queryClient={qc}>
        <Runs />
      </TestSession>,
    );
    await screen.findByText("ok");
    expect(qc.getQueryData(scopedKey({ tenantId: "ws-a", principalId: "p-1" }, "GET", "/v1/runs"))).toBeDefined();
    for (const q of qc.getQueryCache().getAll().filter((x) => x.state.data !== undefined)) expect(q.queryKey.slice(0, 4)).toEqual(["tenant", "ws-a", "principal", "p-1"]);
  });

  it("treats a router-level 404 as unavailable", async () => {
    render(
      <TestSession>
        <Runs />
      </TestSession>,
    );
    expect(await screen.findByText("UNAVAILABLE")).toBeInTheDocument();
  });

  it.each([501, 503])("treats %i as unavailable", async (status) => {
    const backend = createFakeBackend({ routes: { "GET /v1/runs": () => envelope("UNAVAILABLE", status) } });
    render(
      <TestSession backend={backend}>
        <Runs />
      </TestSession>,
    );
    expect(await screen.findByText("UNAVAILABLE")).toBeInTheDocument();
  });

  it("maps an enveloped 404 to not_found with the request id and not unavailable", async () => {
    const backend = createFakeBackend({ routes: { "GET /v1/runs": () => envelope("NOT_FOUND", 404) } });
    render(
      <TestSession backend={backend}>
        <Runs />
      </TestSession>,
    );
    expect(await screen.findByText("error not_found r-9")).toBeInTheDocument();
  });

  it("does not query before the session is authenticated", async () => {
    const backend = createFakeBackend({ meStatus: 401 });
    render(
      <TestSession backend={backend}>
        <Runs />
      </TestSession>,
    );
    await waitFor(() => expect(backend.calls.length).toBeGreaterThan(0));
    expect(backend.calls.every((c) => new URL(c.url).pathname === "/v1/me")).toBe(true);
  });
});

describe("useApiMutation", () => {
  it("surfaces a mapped error", async () => {
    const backend = createFakeBackend({ routes: { "POST /v1/runs": () => envelope("CSRF_FAILED", 403) } });
    function M() {
      const s = useSession();
      const m = useApiMutation<unknown, void>({ mutator: (c) => (c.POST as (...a: unknown[]) => Promise<never>)("/v1/runs", { body: {} }) });
      return (
        <>
          <button disabled={s.status !== "authenticated"} onClick={() => m.mutate()}>go</button>
          <p>{m.error ? `${m.error.display.kind}:${m.error.display.code}` : "idle"}</p>
        </>
      );
    }
    render(
      <TestSession backend={backend}>
        <M />
      </TestSession>,
    );
    const btn = await screen.findByText("go");
    await waitFor(() => expect(btn).toBeEnabled());
    btn.click();
    expect(await screen.findByText("forbidden:CSRF_FAILED")).toBeInTheDocument();
  });
});

describe("isUnavailable", () => {
  it("is false for undefined and for other statuses", () => {
    expect(isUnavailable(undefined)).toBe(false);
    expect(isUnavailable({ status: 500, kind: "server" })).toBe(false);
    expect(isUnavailable({ status: 404, kind: "not_found" })).toBe(true);
    expect(isUnavailable({ status: 404, kind: "not_found", code: "NOT_FOUND" })).toBe(false);
  });
});
