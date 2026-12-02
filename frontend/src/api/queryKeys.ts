import type { paths } from "./generated/schema";

/**
 * UI-49: every query key carries tenant, principal and scope. A key never holds a token or a sensitive value.
 */
export interface Scope {
  tenantId: string;
  principalId: string;
}

export function scopedKey(scope: Scope, ...rest: readonly unknown[]): readonly unknown[] {
  if (!scope.tenantId || !scope.principalId) throw new Error("query key requires tenant and principal");
  return ["tenant", scope.tenantId, "principal", scope.principalId, ...rest];
}

/** Paths in the generated public contract that have a GET operation. A path not in the contract is a type error. */
export type GetPath = { [P in keyof paths]: paths[P] extends { get: object } ? P : never }[keyof paths];

/** Key for any GET endpoint in the contract. `params` holds path and query values only (never secrets). */
export function endpointKey<P extends GetPath>(scope: Scope, path: P, params?: Readonly<Record<string, unknown>>) {
  return scopedKey(scope, "GET", path, ...(params ? [params] : []));
}

/** Named helpers for contract endpoints the shell pages will read (API ids from contracts/openapi.json). */
export const queryKeys = {
  me: (s: Scope) => endpointKey(s, "/v1/me"), // API-004
  workspaces: (s: Scope) => endpointKey(s, "/v1/workspaces"), // API-005
  runs: (s: Scope, query?: Record<string, unknown>) => endpointKey(s, "/v1/runs", query), // API-041
  run: (s: Scope, id: string) => endpointKey(s, "/v1/runs/{id}", { id }), // API-042
  runCommands: (s: Scope, id: string) => endpointKey(s, "/v1/runs/{id}/commands", { id }), // API-049
  runActions: (s: Scope, id: string) => endpointKey(s, "/v1/runs/{id}/actions", { id }), // API-046
  runContext: (s: Scope, id: string) => endpointKey(s, "/v1/runs/{id}/context", { id }), // API-047
  approvals: (s: Scope, query?: Record<string, unknown>) => endpointKey(s, "/v1/approvals", query), // API-050
  approval: (s: Scope, id: string) => endpointKey(s, "/v1/approvals/{id}", { id }), // API-051
  connectors: (s: Scope, query?: Record<string, unknown>) => endpointKey(s, "/v1/connectors", query), // API-010
  contracts: (s: Scope, query?: Record<string, unknown>) => endpointKey(s, "/v1/contracts", query), // API-020
  policies: (s: Scope, query?: Record<string, unknown>) => endpointKey(s, "/v1/policies", query), // API-034
  evalRuns: (s: Scope, query?: Record<string, unknown>) => endpointKey(s, "/v1/eval-runs", query), // API-063
  operations: (s: Scope, query?: Record<string, unknown>) => endpointKey(s, "/v1/operations", query), // API-093
} as const;
