import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { useApi } from "../api/context";
import { unwrap } from "../api/errors";
import type { components } from "../api/generated/schema";
import { queryKeys } from "../api/queryKeys";
import { useScope } from "../auth/session";

export type Run = components["schemas"]["Run"];
export type RunStatus = components["schemas"]["RunStatus"];
export type RunCommand = components["schemas"]["Command"];
export type RunEvent = components["schemas"]["RunEvent"];

/** Exhaustive over the contract's RunStatus: adding a status to the contract is a type error here. */
const STATUS_ORDER: Record<RunStatus, true> = {
  CREATED: true, QUEUED: true, PLANNING: true, VALIDATING: true, AWAITING_APPROVAL: true, EXECUTING: true,
  VERIFYING: true, RETRY_WAIT: true, PAUSING: true, PAUSED: true, CANCEL_REQUESTED: true, NEEDS_RECONCILIATION: true,
  COMPLETED: true, FAILED: true, DENIED: true, CANCELLED: true, EXPIRED: true,
};
export const RUN_STATUSES = Object.keys(STATUS_ORDER) as RunStatus[];
const TERMINAL: ReadonlySet<RunStatus> = new Set(["COMPLETED", "FAILED", "DENIED", "CANCELLED", "EXPIRED"]);
export const isTerminal = (s: RunStatus): boolean => TERMINAL.has(s);

export const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export interface RunFilters {
  status?: RunStatus | undefined;
  q?: string | undefined;
  limit?: number | undefined;
}

/** API-041. Cursor pagination; the cursor is opaque and passed back unchanged. */
export function useRuns(filters: RunFilters) {
  const api = useApi();
  const scope = useScope();
  const params = { ...(filters.status ? { status: filters.status } : {}), ...(filters.q ? { q: filters.q } : {}), limit: filters.limit ?? 50 };
  return useInfiniteQuery({
    queryKey: queryKeys.runs(scope, params),
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam }) => unwrap(() => api.GET("/v1/runs", { params: { query: { ...params, ...(pageParam ? { cursor: pageParam } : {}) } } })),
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  });
}

/** API-042. */
export function useRun(id: string) {
  const api = useApi();
  const scope = useScope();
  return useQuery({
    queryKey: queryKeys.run(scope, id),
    queryFn: () => unwrap(() => api.GET("/v1/runs/{id}", { params: { path: { id } } })),
  });
}

/** API-049. */
export function useRunCommands(id: string) {
  const api = useApi();
  const scope = useScope();
  return useQuery({
    queryKey: queryKeys.runCommands(scope, id),
    queryFn: () => unwrap(() => api.GET("/v1/runs/{id}/commands", { params: { path: { id } } })),
  });
}

/** API-002. Unauthenticated readiness probe. A 503 is a real "not ready" answer and surfaces as an error. */
export function useReadiness() {
  const api = useApi();
  return useQuery({
    queryKey: ["health", "ready"],
    queryFn: async () => (await unwrap(() => api.GET("/health/ready"))).status,
  });
}
