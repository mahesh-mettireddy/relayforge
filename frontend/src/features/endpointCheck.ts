import type { ApiClient } from "../api/client";
import { type DisplayError, toDisplayError, toDisplayErrorFromResponse } from "../api/client";
import type { MenuId } from "../routes/menus";

export type CheckResult =
  | { kind: "answered"; status: number; items: number | null }
  | { kind: "error"; error: DisplayError };

type Probe = (api: ApiClient) => Promise<{ data?: object | undefined; error?: unknown; response: Response }>;

/**
 * Read endpoints the API may not implement yet. Each is a typed GET from the contract, with no parameters.
 * The check shows the real answer (a 404 or 501 is shown as such). It never turns a failure into sample data.
 */
export const PROBES: Partial<Record<MenuId, { endpoint: string; call: Probe }>> = {
  studio: { endpoint: "GET /v1/contracts", call: (a) => a.GET("/v1/contracts") },
  registry: { endpoint: "GET /v1/connectors", call: (a) => a.GET("/v1/connectors") },
  agents: { endpoint: "GET /v1/model-profiles", call: (a) => a.GET("/v1/model-profiles") },
  governance: { endpoint: "GET /v1/policies", call: (a) => a.GET("/v1/policies") },
  approvals: { endpoint: "GET /v1/approvals", call: (a) => a.GET("/v1/approvals") },
  evaluations: { endpoint: "GET /v1/eval-runs", call: (a) => a.GET("/v1/eval-runs") },
  operations: { endpoint: "GET /v1/operations", call: (a) => a.GET("/v1/operations") },
};

export async function runCheck(api: ApiClient, call: Probe): Promise<CheckResult> {
  try {
    const r = await call(api);
    if (r.response.ok && r.data !== undefined) return { kind: "answered", status: r.response.status, items: "items" in r.data && Array.isArray(r.data.items) ? r.data.items.length : null };
    return { kind: "error", error: toDisplayErrorFromResponse(r.response, r.error) };
  } catch {
    return { kind: "error", error: toDisplayError(null) };
  }
}
