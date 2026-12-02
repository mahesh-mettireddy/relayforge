import createClient from "openapi-fetch";
import type { paths } from "./generated/schema";

/**
 * Typed API client. Types come from src/api/generated/schema.ts, produced by `npm run gen:api` from
 * the OpenAPI document (UI-22). Until TASK-05 is integrated the document has no endpoints, so no call
 * can be made. Do not add hand-written DTOs or endpoint paths here.
 *
 * Auth is carried by the browser session (cookies) set by the host. The client never reads, stores or
 * logs a token (UI-07, UI-58).
 */
export function createApiClient(baseUrl: string = "", fetchImpl?: typeof fetch) {
  return createClient<paths>({
    baseUrl,
    credentials: "same-origin",
    ...(fetchImpl ? { fetch: (req: Request) => fetchImpl(req) } : {}),
  });
}

export type ApiClient = ReturnType<typeof createApiClient>;

/** What the UI is allowed to show about a failed request (UI-38). */
export interface DisplayError {
  status: number | null;
  kind: "unauthenticated" | "forbidden" | "not_found" | "conflict" | "rate_limited" | "unavailable" | "server" | "network" | "client";
  requestId?: string;
  retryAfterSeconds?: number;
}

/** Maps an HTTP response to a display error. Bodies are never surfaced, only a `request_id` field. */
export function toDisplayError(status: number | null, body?: unknown, headers?: Headers): DisplayError {
  const requestId = extractRequestId(body, headers);
  const retryAfter = headers?.get("retry-after");
  const retryAfterSeconds = retryAfter && /^\d+$/.test(retryAfter) ? Number(retryAfter) : undefined;
  const base = {
    ...(requestId ? { requestId } : {}),
    ...(retryAfterSeconds !== undefined ? { retryAfterSeconds } : {}),
  };
  if (status === null) return { status, kind: "network", ...base };
  if (status === 401) return { status, kind: "unauthenticated", ...base };
  if (status === 403) return { status, kind: "forbidden", ...base };
  if (status === 404) return { status, kind: "not_found", ...base };
  if (status === 409 || status === 412) return { status, kind: "conflict", ...base };
  if (status === 429) return { status, kind: "rate_limited", ...base };
  if (status === 503) return { status, kind: "unavailable", ...base };
  if (status >= 500) return { status, kind: "server", ...base };
  return { status, kind: "client", ...base };
}

function extractRequestId(body: unknown, headers?: Headers): string | undefined {
  const fromHeader = headers?.get("x-request-id");
  if (fromHeader) return fromHeader;
  if (body && typeof body === "object" && "request_id" in body) {
    const v = (body as { request_id: unknown }).request_id;
    if (typeof v === "string") return v;
  }
  return undefined;
}
