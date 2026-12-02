// DEV AND TEST ONLY. Synthetic values for unit tests. Production code must never import this
// module: ESLint (no-restricted-imports), src/testing/boundary.test.ts and scripts/check-dist.mjs enforce it.
import type { components } from "../api/generated/schema";

export const FIXTURE_MARKER = "RF_TEST_FIXTURE_DO_NOT_SHIP";

export const syntheticScope = { tenantId: "tenant-synthetic", principalId: "principal-synthetic" } as const;

export const syntheticProblemBody = {
  code: "RATE_LIMITED",
  message: "internal detail that must not be shown",
  request_id: "req-synthetic-0001",
  retryable: true,
} as const;

type Run = components["schemas"]["Run"];
type RunEvent = components["schemas"]["RunEvent"];

export const RUN_ID = "11111111-1111-4111-8111-111111111111";

/** A contract-typed Run with synthetic values. A contract change that breaks this shape fails the type check. */
export function makeRun(over: Partial<Run> = {}): Run {
  return {
    id: RUN_ID,
    contract_revision_id: "22222222-2222-4222-8222-222222222222",
    mode: "shadow",
    status: "EXECUTING",
    status_reason: null,
    pause_requested: false,
    pause_reason: null,
    goal: "Synthetic goal",
    goal_revision: 1,
    current_plan_revision: 1,
    active_step_id: null,
    pending_command_count: 0,
    unresolved_effect_count: 0,
    applied_command_seq: 0,
    last_event_sequence: 3,
    revision: 1,
    budgets: [{ kind: "TOKENS", limit: "1000", reserved: "0", consumed: "10", unknown_usage_charged: "0", currency: null }],
    created_at: "2030-01-01T00:00:00Z",
    updated_at: "2030-01-01T00:01:00Z",
    terminal_at: null,
    projected_at: "2030-01-01T00:01:01Z",
    links: {} as Run["links"],
    ...over,
  };
}

export function makeEvent(sequence: number, over: Partial<RunEvent> = {}): RunEvent {
  return {
    event_id: `00000000-0000-4000-8000-${String(sequence).padStart(12, "0")}`,
    run_id: RUN_ID,
    sequence,
    type: "run.status_changed",
    occurred_at: `2030-01-01T00:00:${String(sequence).padStart(2, "0")}Z`,
    control_revision: 0,
    ...over,
  };
}

export const ME_BODY = { principal: { id: "principal-synthetic" }, workspace_id: "tenant-synthetic", roles: ["operator"], permissions: ["run:read"] };

export const json = (body: unknown, status = 200, headers: Record<string, string> = {}): Response =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json", ...headers } });

export const envelope = (code: string, status: number) =>
  json({ code, message: "internal detail that must not be shown", request_id: "req-synthetic-0002", retryable: false }, status);

/** A fetch that answers by "METHOD /path" (query ignored). Unknown routes fail the test loudly. */
export function routedFetch(routes: Record<string, (req: Request) => Response | Promise<Response>>) {
  const calls: Request[] = [];
  const impl = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = input instanceof Request ? input : new Request(new URL(String(input), "http://localhost"), init);
    calls.push(req);
    const key = `${req.method} ${new URL(req.url).pathname}`;
    const h = routes[key];
    if (!h) throw new Error(`unrouted request ${key}`);
    return h(req);
  }) as typeof fetch;
  return { fetch: impl, calls };
}
