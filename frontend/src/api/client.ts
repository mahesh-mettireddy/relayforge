import createClient from "openapi-fetch";
import { createIntentKeys, fingerprintIntent, type IntentKeys } from "./idempotency";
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
export const CSRF_COOKIE = "__Host-rf_csrf";
export const CSRF_HEADER = "X-CSRF-Token";
export const WORKSPACE_HEADER = "X-Workspace";
const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS"]);

/** Reads the readable CSRF cookie set by the backend. The value is echoed per request and never stored. */
export function readCsrfToken(cookie: string = typeof document === "undefined" ? "" : document.cookie): string | undefined {
  for (const part of cookie.split(";")) {
    const [name, ...rest] = part.trim().split("=");
    if (name === CSRF_COOKIE) {
      try {
        return decodeURIComponent(rest.join("=")) || undefined;
      } catch {
        // A malformed value is treated as absent. No header is sent rather than a corrupted one.
        return undefined;
      }
    }
  }
  return undefined;
}

export interface ApiClientOptions {
  /** Workspace to request (X-Workspace). Read per request so a switch takes effect immediately. */
  getWorkspace?: () => string | undefined;
  /** Session abort signal. Aborting it cancels every request in flight (UI-49). */
  getSignal?: () => AbortSignal | undefined;
  /** Source of the CSRF token. Defaults to the readable CSRF cookie. */
  getCsrfToken?: () => string | undefined;
  /** Intent key store. The session owns it so logout and workspace change can clear it. */
  intents?: IntentKeys;
}

/** Aborts when either signal aborts. Avoids AbortSignal.any so it works with any signal implementation. */
function linkSignals(a: AbortSignal | null | undefined, b: AbortSignal | undefined): { signal: AbortSignal | undefined; cleanup: () => void } {
  if (!a && !b) return { signal: undefined, cleanup: () => {} };
  if (!a || !b) return { signal: a ?? b, cleanup: () => {} };
  const ctrl = new AbortController();
  const abort = () => ctrl.abort();
  if (a.aborted || b.aborted) ctrl.abort();
  a.addEventListener("abort", abort, { once: true });
  b.addEventListener("abort", abort, { once: true });
  return {
    signal: ctrl.signal,
    cleanup: () => {
      a.removeEventListener("abort", abort);
      b.removeEventListener("abort", abort);
    },
  };
}

export function createApiClient(baseUrl: string = "", fetchImpl?: typeof fetch, options: ApiClientOptions = {}) {
  const base: (req: Request, init?: RequestInit) => Promise<Response> = fetchImpl ?? ((req, init) => fetch(req, init));
  const client = createClient<paths>({
    baseUrl,
    credentials: "same-origin",
    fetch: async (req: Request) => {
      const { signal, cleanup } = linkSignals(req.signal, options.getSignal?.());
      try {
        return await base(req, signal ? { signal } : undefined);
      } finally {
        cleanup();
      }
    },
  });
  const intents = options.intents ?? createIntentKeys();
  const scopes = new WeakMap<Request, string>();
  client.use({
    async onRequest({ request }) {
      const proposed = request.headers.get("Idempotency-Key");
      if (proposed) {
        const body = await request.clone().text();
        const scope = await fingerprintIntent([options.getWorkspace?.() ?? "", request.method, request.url, request.headers.get("If-Match") ?? "", body]);
        scopes.set(request, scope);
        request.headers.set("Idempotency-Key", intents.keyFor(scope, proposed));
      }
      const workspace = options.getWorkspace?.();
      if (workspace) request.headers.set(WORKSPACE_HEADER, workspace);
      if (!SAFE_METHODS.has(request.method.toUpperCase())) {
        const token = (options.getCsrfToken ?? readCsrfToken)();
        if (token) request.headers.set(CSRF_HEADER, token);
      }
      return request;
    },
    onResponse({ request, response }) {
      const scope = scopes.get(request);
      if (scope) intents.settle(scope, response.status);
    },
  });
  return client;
}

export type ApiClient = ReturnType<typeof createApiClient>;

/** What the UI is allowed to show about a failed request (UI-38). */
export interface DisplayError {
  status: number | null;
  kind: "unauthenticated" | "forbidden" | "not_found" | "conflict" | "rate_limited" | "unavailable" | "server" | "network" | "client";
  /** True when the request was not sent because SHA-256 is unavailable (not a secure context). */
  secureContextRequired?: true;
  /** ErrorEnvelope.code, present only when the body is a well-formed ErrorEnvelope. */
  code?: ErrorCode;
  /** ErrorEnvelope.retryable. */
  retryable?: boolean;
  /** ErrorEnvelope.request_id or the X-Request-ID response header (the header wins). */
  requestId?: string;
  retryAfterSeconds?: number;
  /** Per-field validation failures (UI-91). Field path and machine code only; the server message text is never carried. */
  fieldErrors?: FieldErrorCode[];
}

export interface FieldErrorCode {
  field: string;
  code: string;
}

const FIELD_RE = /^[A-Za-z0-9_.[\]-]{1,128}$/;
const FIELD_CODE_RE = /^[A-Za-z0-9_.-]{1,64}$/;
const MAX_FIELD_ERRORS = 50;

/** Extracts safe (field, code) pairs from an ErrorEnvelope body. Entries that are malformed or have unusual characters are dropped. */
export function toFieldErrors(body: unknown): FieldErrorCode[] {
  if (!body || typeof body !== "object") return [];
  const raw = (body as Record<string, unknown>).field_errors;
  if (!Array.isArray(raw)) return [];
  const out: FieldErrorCode[] = [];
  for (const item of raw) {
    if (out.length >= MAX_FIELD_ERRORS) break;
    if (!item || typeof item !== "object") continue;
    const { field, code } = item as Record<string, unknown>;
    if (typeof field === "string" && typeof code === "string" && FIELD_RE.test(field) && FIELD_CODE_RE.test(code)) out.push({ field, code });
  }
  return out;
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
 * kept, plus field_errors reduced to field and code. The message, details and field error messages are never surfaced (they may carry internal text).
 */
export function toDisplayError(status: number | null, body?: unknown, headers?: Headers): DisplayError {
  const envelope = isErrorEnvelope(body) ? body : undefined;
  const requestId = headers?.get("x-request-id") || envelope?.request_id || undefined;
  const retryAfter = headers?.get("retry-after");
  const retryAfterSeconds = retryAfter && /^\d+$/.test(retryAfter) ? Number(retryAfter) : undefined;
  const fieldErrors = envelope ? toFieldErrors(body) : [];
  const base = {
    ...(fieldErrors.length > 0 ? { fieldErrors } : {}),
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
