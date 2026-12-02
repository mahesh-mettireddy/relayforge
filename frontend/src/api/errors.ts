import { type DisplayError, toDisplayError, toDisplayErrorFromResponse } from "./client";

/** Thrown by query functions. Carries only what the UI may display (UI-38). */
export class ApiRequestError extends Error {
  readonly display: DisplayError;
  constructor(display: DisplayError) {
    super(`request failed (${display.status ?? "network"})`);
    this.name = "ApiRequestError";
    this.display = display;
  }
}

export const isApiRequestError = (e: unknown): e is ApiRequestError => e instanceof ApiRequestError;

/** Never retry a definite client answer (401, 403, 404, 4xx). Retry network and 5xx a bounded number of times. */
export function shouldRetry(failureCount: number, error: unknown): boolean {
  if (isApiRequestError(error) && error.display.status !== null && error.display.status < 500) return false;
  return failureCount < 2;
}

interface Result<T> {
  data?: T | undefined;
  error?: unknown;
  response: Response;
}

/**
 * Runs an openapi-fetch call and returns its typed data. A failed call, a transport failure or a body that is
 * not the contract's JSON (for example an HTML page from a proxy) becomes an ApiRequestError.
 */
export async function unwrap<T>(call: () => Promise<Result<T>>): Promise<T> {
  let result: Result<T>;
  try {
    result = await call();
  } catch {
    throw new ApiRequestError(toDisplayError(null));
  }
  if (result.error !== undefined || result.data === undefined) {
    throw new ApiRequestError(
      result.response.ok ? toDisplayError(null) : toDisplayErrorFromResponse(result.response, result.error),
    );
  }
  return result.data;
}
