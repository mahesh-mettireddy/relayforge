import createClient from "openapi-fetch";
import { CSRF_HEADER, readCsrfToken, SAFE_METHODS } from "./csrf";
import type { components, paths } from "./generated/schema";

export type ErrorEnvelope = components["schemas"]["ErrorEnvelope"];
export type ErrorCode = ErrorEnvelope["code"];

/**
 * Typed API client. Types come from src/api/generated/schema.ts, produced by `npm run gen:api` from
 * the OpenAPI document (UI-22). The document is contracts/openapi.json (public contract, TASK-05). The internal
 * gateway contract is never used by the frontend. Do not add hand-written DTOs or endpoint paths here.
 *
 * Auth is carried by the browser session (cookies) set by the host. The client never reads, stores or
 * logs a token (UI-07, UI-58).
 */
export function createApiClient(baseUrl: string = "", fetchImpl?: typeof fetch, readCsrf: () => string | null = readCsrfToken) {
  const client = createClient<paths>({
    baseUrl,
    credentials: "same-origin",
    ...(fetchImpl ? { fetch: (req: Request) => fetchImpl(req) } : {}),
  });
  // Cookie-authenticated mutations must echo the CSRF cookie in X-CSRF-Token (identity, SEC-04). Reads never carry it.
  client.use({
    onRequest({ request }) {
      if (!SAFE_METHODS.has(request.method.toUpperCase())) {
        const token = readCsrf();
        if (token) request.headers.set(CSRF_HEADER, token);
      }
      return request;
    },
  });
  return client;
}

export type ApiClient = ReturnType<typeof createApiClient>;

/** What the UI is allowed to show about a failed request (UI-38). */
export interface DisplayError {
  status: number | null;
  kind: "unauthenticated" | "forbidden" | "not_found" | "conflict" | "rate_limited" | "unavailable" | "server" | "network" | "client";
  /** ErrorEnvelope.code, present only when the body is a well-formed ErrorEnvelope. */
  code?: ErrorCode;
  /** ErrorEnvelope.retryable. */
  retryable?: boolean;
  /** ErrorEnvelope.request_id or the X-Request-ID response header (the header wins). */
  requestId?: string;
  retryAfterSeconds?: number;
}

/** True for a body shaped like the contract's ErrorEnvelope (required: code, message, request_id, retryable). */
export function isErrorEnvelope(body: unknown): body is ErrorEnvelope {
  if (!body || typeof body !== "object") return false;
  const b = body as Record<string, unknown>;
  return (
    typeof b.code === "string" &&
    typeof b.message === "string" &&
    typeof b.request_id === "string" &&
    typeof b.retryable === "boolean"
  );
}

/**
 * Maps an HTTP response to a display error. Only the envelope's code, retryable flag and request_id are
 * kept. The message, details and field_errors are never surfaced here (they may carry internal text).
 */
export function toDisplayError(status: number | null, body?: unknown, headers?: Headers): DisplayError {
  const envelope = isErrorEnvelope(body) ? body : undefined;
  const requestId = headers?.get("x-request-id") || envelope?.request_id || undefined;
  const retryAfter = headers?.get("retry-after");
  const retryAfterSeconds = retryAfter && /^\d+$/.test(retryAfter) ? Number(retryAfter) : undefined;
  const base = {
    ...(envelope ? { code: envelope.code, retryable: envelope.retryable } : {}),
    ...(requestId ? { requestId } : {}),
    ...(retryAfterSeconds !== undefined ? { retryAfterSeconds } : {}),
  };
  if (status === null) return { status, kind: "network", ...base };
  if (status === 401) return { status, kind: "unauthenticated", ...base };
  if (status === 403) return { status, kind: "forbidden", ...base };
  if (status === 404) return { status, kind: "not_found", ...base };
  if (status === 409 || status === 412 || status === 428) return { status, kind: "conflict", ...base };
  if (status === 429) return { status, kind: "rate_limited", ...base };
  if (status === 503) return { status, kind: "unavailable", ...base };
  if (status >= 500) return { status, kind: "server", ...base };
  return { status, kind: "client", ...base };
}

/** Convenience for openapi-fetch results: `toDisplayErrorFromResponse(result.response, result.error)`. */
export function toDisplayErrorFromResponse(response: Response, body?: unknown): DisplayError {
  return toDisplayError(response.status, body, response.headers);
}
