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
  releaseProfile?: "standard" | "l1-shadow";
  /**
   * How the caller authenticates, as the real API distinguishes it.
   * "bearer" (default): no server session; POST /v1/session/workspace answers 400 and X-Workspace selects.
   * "cookie": a server session; POST /v1/session/workspace replaces it for a member workspace (403 otherwise) and
   * X-Workspace is ignored, so the session's workspace is the only scope.
   */
  auth?: "bearer" | "cookie";
  /** Cookie mode: workspace IDs the caller is a member of. Defaults to every workspace. */
  memberOf?: string[];
}

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const envelope = (code: string, status: number) => json({ code, message: "x", request_id: "r-1", retryable: false }, status);

/** A fetch that serves /v1/me, /v1/workspaces and /v1/session/workspace with the server's workspace rules. */
export function createFakeBackend(opts: FakeBackendOptions = {}) {
  const calls: Request[] = [];
  const workspaces = opts.workspaces ?? TEST_WORKSPACES;
  const cookie = opts.auth === "cookie";
  let sessionWorkspace = opts.workspaceId ?? workspaces[0]!.id;
  const me = (ws: string) =>
    json({
      principal: { id: opts.principalId ?? "p-1", display_name: "Test User", kind: "HUMAN" },
      workspace_id: ws,
      roles: ["operator"],
      permissions: opts.permissions ?? ["identity:read", "run:read"],
      release_profile: opts.releaseProfile,
    });
  const fetchImpl = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = input instanceof Request ? input : new Request(input, init);
    calls.push(req);
    const url = new URL(req.url, "http://localhost");
    if (url.pathname === "/v1/me") {
      if (opts.meStatus) return envelope("AUTH_REQUIRED", opts.meStatus);
      if (cookie) return me(sessionWorkspace);
      const requested = req.headers.get("x-workspace");
      return me(workspaces.find((w) => w.slug === requested)?.id ?? sessionWorkspace);
    }
    if (url.pathname === "/v1/workspaces") return json({ items: workspaces, next_cursor: null });
    const handler = opts.routes?.[`${req.method} ${url.pathname}`];
    if (handler) return handler(req);
    if (req.method === "POST" && url.pathname === "/v1/session/workspace") {
      if (!cookie) return envelope("BAD_REQUEST", 400);
      const target = ((await req.clone().json()) as { workspace_id?: string }).workspace_id;
      const members = opts.memberOf ?? workspaces.map((w) => w.id);
      if (!target || !members.includes(target)) return envelope("WORKSPACE_NOT_PERMITTED", 403);
      sessionWorkspace = target;
      return me(sessionWorkspace);
    }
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
