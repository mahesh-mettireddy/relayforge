import type { DisplayError } from "./client";
import { toDisplayErrorFromResponse } from "./client";
import { SecureContextRequiredError } from "./idempotency";

/** Thrown by the data hooks. Carries only what the UI may show (UI-38). */
export class ApiError extends Error {
  readonly display: DisplayError;
  constructor(display: DisplayError) {
    super(`API request failed (${display.status ?? "network"})`);
    this.name = "ApiError";
    this.display = display;
  }
}

/**
 * True when the endpoint is not served by this backend: 501, 503, or a 404 that is not an ErrorEnvelope
 * (a router-level miss). A 404 with an envelope is a real "resource not found" and is not unavailable.
 */
export function isUnavailable(d: DisplayError | undefined): boolean {
  if (!d) return false;
  if (d.status === 501 || d.status === 503) return true;
  return d.status === 404 && d.code === undefined;
}

/** A request the client refused to send because its input is invalid. Nothing reached the network. */
export class ClientValidationError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "ClientValidationError";
  }
}

export function toApiError(e: unknown): ApiError {
  if (e instanceof ApiError) return e;
  if (e instanceof ClientValidationError) return new ApiError({ status: null, kind: "client" });
  if (e instanceof SecureContextRequiredError) return new ApiError({ status: null, kind: "client", secureContextRequired: true });
  // A network failure or an abort: no status.
  return new ApiError({ status: null, kind: "network" });
}

/** Converts an openapi-fetch result to data or a thrown ApiError. */
export function unwrap<D>(result: { data?: D; error?: unknown; response: Response }): D {
  if (result.error !== undefined || !result.response.ok) throw new ApiError(toDisplayErrorFromResponse(result.response, result.error));
  return result.data as D;
}

/** Shown by every mutation surface when the request was refused before sending because SHA-256 is unavailable. */
export const SECURE_CONTEXT_TEXT = "The request was not sent: this page needs a secure context (HTTPS or localhost) to protect repeated submissions. Nothing was sent.";

/** The actionable text for a secure-context refusal, or undefined for any other error. */
export function secureContextText(d: DisplayError | undefined): string | undefined {
  return d?.secureContextRequired ? SECURE_CONTEXT_TEXT : undefined;
}
