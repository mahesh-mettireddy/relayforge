// DEV AND TEST ONLY. Fake backend and provider wrapper for unit tests (see fixtures.ts for the boundary rules).
import { QueryClient } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { SessionProvider } from "../session/SessionProvider";

export const TEST_WORKSPACES = [
  { id: "ws-a", slug: "alpha", display_name: "Alpha" },
  { id: "ws-b", slug: "beta", display_name: "Beta" },
];

export interface FakeBackendOptions {
  workspaceId?: string;
  principalId?: string;
  permissions?: string[];
  workspaces?: typeof TEST_WORKSPACES;
  /** Extra routes by "METHOD /path". Return a Response. */
  routes?: Record<string, (req: Request) => Response | Promise<Response>>;
  /** Make /v1/me fail with this status. */
  meStatus?: number;
}

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

/** A fetch that serves /v1/me and /v1/workspaces. A request with X-Workspace of a known workspace slug switches the identity. */
export function createFakeBackend(opts: FakeBackendOptions = {}) {
  const calls: Request[] = [];
  const workspaces = opts.workspaces ?? TEST_WORKSPACES;
  const fetchImpl = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = input instanceof Request ? input : new Request(input, init);
    calls.push(req);
    const url = new URL(req.url, "http://localhost");
    if (url.pathname === "/v1/me") {
      if (opts.meStatus) return json({ code: "AUTH_REQUIRED", message: "x", request_id: "r-1", retryable: false }, opts.meStatus);
      const requested = req.headers.get("x-workspace");
      const ws = workspaces.find((w) => w.slug === requested)?.id ?? opts.workspaceId ?? workspaces[0]!.id;
      return json({
        principal: { id: opts.principalId ?? "p-1", display_name: "Test User", kind: "HUMAN" },
        workspace_id: ws,
        roles: ["operator"],
        permissions: opts.permissions ?? ["identity:read", "run:read"],
      });
    }
    if (url.pathname === "/v1/workspaces") return json({ items: workspaces, next_cursor: null });
    const handler = opts.routes?.[`${req.method} ${url.pathname}`];
    if (handler) return handler(req);
    return new Response("Not Found", { status: 404 });
  }) as typeof fetch;
  return { fetchImpl, calls };
}

export function newTestQueryClient() {
  return new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity }, mutations: { retry: false } } });
}

export function TestSession({
  children,
  backend = createFakeBackend(),
  queryClient = newTestQueryClient(),
}: {
  children: ReactNode;
  backend?: ReturnType<typeof createFakeBackend>;
  queryClient?: QueryClient;
}) {
  return (
    <SessionProvider queryClient={queryClient} baseUrl="http://localhost" fetchImpl={backend.fetchImpl}>
      {children}
    </SessionProvider>
  );
}
