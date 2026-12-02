// DEV AND TEST ONLY. Synthetic runtime data for the Overview, Mission Control, Run Explorer and Context Inspector tests.
import { render } from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter, Route, Routes } from "react-router";
import type { components } from "../api/generated/schema";
import { createFakeBackend, type FakeBackendOptions, newTestQueryClient, TestSession } from "./session";

type Run = components["schemas"]["Run"];
type ActionView = components["schemas"]["ActionView"];
type Command = components["schemas"]["Command"];

export const RUN_ID = "11111111-1111-4111-8111-111111111111";
export const ACTION_ID = "22222222-2222-4222-8222-222222222222";

export const json = (body: unknown, status = 200, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json", ...headers } });

export const envelope = (code: string, status: number) => json({ code, message: "internal text", request_id: "req-test-1", retryable: false }, status);

export function makeRun(over: Partial<Run> = {}): Run {
  return {
    id: RUN_ID,
    contract_revision_id: "33333333-3333-4333-8333-333333333333",
    mode: "live",
    status: "EXECUTING",
    status_reason: null,
    pause_requested: false,
    pause_reason: null,
    goal: "Reconcile the invoices",
    goal_revision: 1,
    current_plan_revision: 1,
    active_step_id: null,
    pending_command_count: 0,
    unresolved_effect_count: 0,
    applied_command_seq: 0,
    last_event_sequence: 5,
    revision: 4,
    budgets: [],
    created_at: "2025-01-01T10:00:00Z",
    updated_at: "2025-01-01T10:05:00Z",
    terminal_at: null,
    projected_at: "2025-01-01T10:05:01Z",
    links: {
      self: { href: `/v1/runs/${RUN_ID}` },
      events: { href: `/v1/runs/${RUN_ID}/events` },
      actions: { href: `/v1/runs/${RUN_ID}/actions` },
      context: { href: `/v1/runs/${RUN_ID}/context` },
      artifacts: { href: `/v1/runs/${RUN_ID}/artifacts` },
      commands: { href: `/v1/runs/${RUN_ID}/commands` },
    },
    ...over,
  } as Run;
}

export function makeAction(over: Partial<ActionView> = {}): ActionView {
  return {
    id: ACTION_ID,
    run_id: RUN_ID,
    step_id: "44444444-4444-4444-8444-444444444444",
    capability: { id: "55555555-5555-4555-8555-555555555555", key: "crm.update_contact", version: 2 },
    effect_class: "WRITE",
    status: "PROPOSED",
    status_reason: null,
    resolution_basis: null,
    risk_class: "MEDIUM",
    desired_outcome: "Contact updated",
    destination: "crm.example.test",
    canonical_hash: "a".repeat(64),
    resource_versions: [],
    attempts: [],
    receipt: null,
    revision: 3,
    created_at: "2025-01-01T10:01:00Z",
    updated_at: "2025-01-01T10:02:00Z",
    ...over,
  };
}

export function makeCommand(over: Partial<Command> = {}): Command {
  return {
    command_id: "66666666-6666-4666-8666-666666666666",
    command_seq: 1,
    type: "PAUSE",
    state: "PERSISTED",
    reject_reason_code: null,
    created_at: "2025-01-01T10:06:00Z",
    delivered_at: null,
    resolved_at: null,
    delivery: "PENDING",
    links: { run: { href: `/v1/runs/${RUN_ID}` } },
    ...over,
  };
}

export const page = <T,>(items: T[], next_cursor: string | null = null) => ({ items, next_cursor });

/** Renders a page inside a session, a query client and a router at the given location. */
export function renderRuntime(
  ui: ReactNode,
  opts: { path?: string; route?: string; backend?: FakeBackendOptions } = {},
) {
  const backend = createFakeBackend({ permissions: ["run:read"], ...opts.backend });
  const queryClient = newTestQueryClient();
  const view = render(
    <TestSession backend={backend} queryClient={queryClient}>
      <MemoryRouter initialEntries={[opts.path ?? "/"]}>
        <Routes>
          <Route path={opts.route ?? "*"} element={ui} />
        </Routes>
      </MemoryRouter>
    </TestSession>,
  );
  return { ...view, backend, queryClient };
}
