// DEV AND TEST ONLY. Helpers and synthetic data for the configuration and governance page tests.
import { render } from "@testing-library/react";
import type { ReactElement } from "react";
import { MemoryRouter, Route, Routes } from "react-router";
import { createFakeBackend, TestSession, type FakeBackendOptions } from "./session";

export const json = (body: unknown, status = 200, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json", ...headers } });

export const errorEnvelope = (code: string, status: number) => json({ code, message: "internal detail that must not be shown", request_id: "req-test-1", retryable: false }, status);

export const page = (items: unknown[], next: string | null = null) => ({ items, next_cursor: next });

export function renderPage(ui: ReactElement, opts: { path?: string; route?: string; extraRoutes?: string[]; backend?: FakeBackendOptions } = {}) {
  const backend = createFakeBackend({ permissions: ["identity:read"], ...opts.backend });
  const route = opts.route ?? "*";
  const result = render(
    <MemoryRouter initialEntries={[opts.path ?? "/"]}>
      <TestSession backend={backend}>
        <Routes>
          <Route path={route} element={ui} />
          {(opts.extraRoutes ?? []).map((r) => (
            <Route key={r} path={r} element={ui} />
          ))}
        </Routes>
      </TestSession>
    </MemoryRouter>,
  );
  return { ...result, backend };
}

export const makeApproval = (over: Record<string, unknown> = {}) => ({
  id: "ap-1",
  action_id: "act-1",
  run_id: "run-1",
  status: "PENDING",
  effective_status: "PENDING",
  stale_reason: null,
  action_hash: "a".repeat(64),
  hash_version: 1,
  review: {
    operation: "crm.update_record",
    destination: "crm.example.test",
    risk_class: "HIGH",
    material_arguments: { record_id: "r-9", field: "tier", value: "gold", api_token: "should-not-render" },
    desired_outcome: "Record tier is gold",
    justification: "Customer qualified",
    evidence: [{ artifact_id: "art-1", locator: "page 2", revision: 3 }],
  },
  bound_resources: [{ entity_id: "ent-1", revision_no: 4 }],
  dependency_vector_hash: "b".repeat(64),
  maker: { id: "p-maker", display_name: "Mara Maker", kind: "HUMAN" },
  expires_at: "2030-01-01T00:00:00Z",
  revision: 7,
  created_at: "2029-12-31T00:00:00Z",
  decisions: [],
  ...over,
});
