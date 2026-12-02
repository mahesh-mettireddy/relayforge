import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { useSession } from "../session/SessionProvider";
import { createFakeBackend, TestSession } from "../testing/session";
import { createConnectionStore } from "./connectionStore";
import { useRunStream } from "./useRunStream";

describe("connection store", () => {
  it("is unknown with no streams and reports the worst state", () => {
    const s = createConnectionStore();
    expect(s.getSnapshot().state).toBe("unknown");
    s.report("a", { state: "connected", lastEventAt: "t1" });
    expect(s.getSnapshot()).toEqual({ state: "connected", lastEventAt: "t1" });
    s.report("b", { state: "stale" });
    expect(s.getSnapshot().state).toBe("stale");
    s.remove("b");
    expect(s.getSnapshot().state).toBe("connected");
    s.reset();
    expect(s.getSnapshot().state).toBe("unknown");
  });
});

describe("useRunStream", () => {
  it("closes its stream when the workspace is switched", async () => {
    let aborted = false;
    const backend = createFakeBackend({
      routes: {
        "GET /v1/runs/r1/events": (req) =>
          new Response(
            new ReadableStream({
              start(c) {
                req.signal.addEventListener("abort", () => {
                  aborted = true;
                  try {
                    c.close();
                  } catch {
                    /* already closed */
                  }
                });
              },
            }),
            { status: 200 },
          ),
      },
    });
    const snapshot = vi.fn(() => Promise.resolve({ lastEventSequence: 0 }));
    function Page() {
      const s = useSession();
      useRunStream({
        runId: s.status === "authenticated" ? "r1" : undefined,
        eventsUrl: "http://localhost/v1/runs/r1/events",
        fetchSnapshot: snapshot,
        onSnapshot: () => {},
        onEvent: () => {},
      });
      return <button onClick={() => s.switchWorkspace("ws-b")}>switch</button>;
    }
    // The stream uses global fetch, so route it to the fake backend for this test.
    const original = globalThis.fetch;
    globalThis.fetch = backend.fetchImpl;
    try {
      render(
        <TestSession backend={backend}>
          <Page />
        </TestSession>,
      );
      await waitFor(() => expect(backend.calls.some((c) => c.url.endsWith("/events"))).toBe(true));
      screen.getByText("switch").click();
      await waitFor(() => expect(aborted).toBe(true));
    } finally {
      globalThis.fetch = original;
    }
  });
});
