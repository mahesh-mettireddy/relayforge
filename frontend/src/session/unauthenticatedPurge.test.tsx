import { useMutation, useQuery } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { unwrap } from "../api/errors";
import { createFakeBackend, newTestQueryClient, TestSession } from "../testing/session";
import { useSession } from "./SessionProvider";

const SECRET = "CACHED-BEFORE-EXPIRY";
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const expired = () => json({ code: "AUTH_REQUIRED", message: "x", request_id: "r", retryable: false }, 401);
const cacheHolds = (qc: ReturnType<typeof newTestQueryClient>, needle: string) =>
  qc.getQueryCache().getAll().some((q) => JSON.stringify(q.state.data ?? null).includes(needle));

/** Uses TanStack's useQuery and useMutation directly, not useApiQuery or useApiMutation, so only the central handler can react. */
function setup(expireOn: "query" | "mutation") {
  const queryClient = newTestQueryClient();
  const backend = createFakeBackend({
    routes: {
      "GET /v1/runs": () => json({ items: [{ id: SECRET }], next_cursor: null }),
      "GET /v1/approvals": () => expired(),
    },
  });
  function Probe() {
    const s = useSession();
    const ok = useQuery({ queryKey: ["tenant", "ws-a", "principal", "p-1", "runs"], queryFn: async ({ signal }) => unwrap(await s.client.GET("/v1/runs", { signal })), enabled: s.status === "authenticated" });
    const bad = useQuery({ queryKey: ["tenant", "ws-a", "principal", "p-1", "approvals"], queryFn: async ({ signal }) => unwrap(await s.client.GET("/v1/approvals", { signal })), enabled: s.status === "authenticated" && ok.isSuccess && expireOn === "query", retry: false });
    const m = useMutation({ mutationFn: async () => unwrap(await s.client.GET("/v1/approvals")) });
    return (
      <div>
        <p data-testid="status">{s.status}</p>
        <p data-testid="runs">{JSON.stringify(ok.data ?? null)}</p>
        <p data-testid="bad">{bad.status}</p>
        <button onClick={() => m.mutate()}>write</button>
      </div>
    );
  }
  render(
    <TestSession backend={backend} queryClient={queryClient}>
      <Probe />
    </TestSession>,
  );
  return queryClient;
}

describe("a 401 from any query or mutation purges the session", () => {
  it("raw useQuery failing with 401 purges the cache and shows the sign-in state", async () => {
    const qc = setup("query");
    await waitFor(() => expect(screen.getByTestId("status")).toHaveTextContent("unauthenticated"));
    expect(cacheHolds(qc, SECRET)).toBe(false);
    // Mounted observers may re-create empty pending entries, but none holds data.
    expect(qc.getQueryCache().getAll().filter((q) => q.state.data !== undefined)).toEqual([]);
  });

  it("raw useMutation failing with 401 purges the cache and shows the sign-in state", async () => {
    const qc = setup("mutation");
    await waitFor(() => expect(screen.getByTestId("runs")).toHaveTextContent(SECRET));
    expect(cacheHolds(qc, SECRET)).toBe(true);
    await userEvent.click(screen.getByText("write"));
    await waitFor(() => expect(screen.getByTestId("status")).toHaveTextContent("unauthenticated"));
    expect(cacheHolds(qc, SECRET)).toBe(false);
  });
});
