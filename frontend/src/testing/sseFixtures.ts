// DEV AND TEST ONLY. A controllable SSE endpoint for Mission Control tests.
import type { components } from "../api/generated/schema";
import { RUN_ID } from "./runtimeFixtures";

type RunEvent = components["schemas"]["RunEvent"];

export function makeEvent(sequence: number, type: RunEvent["type"], extra: Partial<RunEvent> = {}): RunEvent {
  return {
    event_id: `00000000-0000-4000-8000-${String(sequence).padStart(12, "0")}`,
    run_id: RUN_ID,
    sequence,
    type,
    occurred_at: `2025-01-01T10:06:${String(sequence % 60).padStart(2, "0")}Z`,
    control_revision: 4,
    ...extra,
  };
}

export const sseMessage = (e: RunEvent) => `id: ${e.sequence}\nevent: ${e.type}\ndata: ${JSON.stringify(e)}\n\n`;

export interface Connection {
  headers: Headers;
  push: (text: string) => void;
  end: () => void;
}

/** Replaces global fetch for the events URL. Each connection is recorded so a test can feed, end and inspect it. */
export function installEventsServer(backendFetch: typeof fetch) {
  const connections: Connection[] = [];
  const original = globalThis.fetch;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = input instanceof Request ? input.url : String(input);
    if (new URL(url, "http://localhost").pathname.endsWith("/events")) {
      const enc = new TextEncoder();
      let ctrl!: ReadableStreamDefaultController<Uint8Array>;
      const body = new ReadableStream<Uint8Array>({
        start(c) {
          ctrl = c;
        },
      });
      const conn: Connection = {
        headers: new Headers(init?.headers),
        push: (t) => ctrl.enqueue(enc.encode(t)),
        end: () => {
          try {
            ctrl.close();
          } catch {
            /* already closed */
          }
        },
      };
      init?.signal?.addEventListener("abort", () => conn.end());
      connections.push(conn);
      return new Response(body, { status: 200, headers: { "content-type": "text/event-stream" } });
    }
    return backendFetch(input, init);
  }) as typeof fetch;
  return {
    connections,
    restore: () => {
      globalThis.fetch = original;
    },
  };
}
