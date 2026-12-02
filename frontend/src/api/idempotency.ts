/** RFC 4122 v4 id from the platform CSPRNG. Fails closed when no secure source exists. */
export function newIdempotencyKey(): string {
  const c = globalThis.crypto;
  if (typeof c?.randomUUID === "function") return c.randomUUID();
  if (typeof c?.getRandomValues !== "function")
    throw new Error("No secure random source is available for Idempotency-Key");
  const b = c.getRandomValues(new Uint8Array(16));
  b[6] = (b[6]! & 0x0f) | 0x40;
  b[8] = (b[8]! & 0x3f) | 0x80;
  const h = Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}

/** True when the server answered definitively, so the same key must not be reused for a different attempt. */
export const isDefinitiveResponse = (status: number): boolean =>
  status < 500 && status !== 408 && status !== 429;

/**
 * Intent keys. A user intent is identified by method, URL, If-Match and body. A retry of the same intent
 * after a network error, timeout or 5xx reuses the first key so the server replays instead of repeating.
 * The key is dropped after a definitive response, so a later attempt is a new intent.
 */
export function createIntentKeys() {
  const pending = new Map<string, string>();
  return {
    /** Returns the key to send for this request, creating one for a new intent. */
    keyFor(scope: string, proposed: string): string {
      const existing = pending.get(scope);
      if (existing) return existing;
      pending.set(scope, proposed);
      return proposed;
    },
    settle(scope: string, status: number): void {
      if (isDefinitiveResponse(status)) pending.delete(scope);
    },
    get size() {
      return pending.size;
    },
  };
}
